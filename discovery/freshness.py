"""Soft, local preferences among already verified Standard alternatives.

A visit is one generated shelf in the chosen history. It is neither a play
nor a vote. The private history keeps the full recent results for the normal
editor and one bounded list of older impressions per rotating shelf.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from hashlib import blake2s
from math import isfinite

from .model import RowStatus
from .shelf_names import idea


WINDOW = 90 * 86400
MAX_VISITS = 180
MAX_TITLES = 2400
FIELD = "prior_exposures"


def _heading(title):
    return blake2s(idea(title).encode(), digest_size=8).hexdigest()


def _visits(rows, now, before):
    """Read the newest continuation and overlay actual rows, once per generation."""
    latest = max((r for r in rows if FIELD in r.provenance), key=lambda r: r.generation, default=None)
    by_generation = {}
    archive = latest.provenance[FIELD] if latest else ()
    for entry in archive if isinstance(archive, (list, tuple)) else ():
        if not isinstance(entry, (list, tuple)) or len(entry) != 4:
            continue
        gen, when, heading, ids = entry
        if (type(gen) is int and 0 <= gen < latest.generation and type(when) is int
                and now - WINDOW <= when <= now and isinstance(heading, str) and len(heading) == 16
                and isinstance(ids, list) and all(isinstance(i, str) and len(i) <= 32 for i in ids)):
            by_generation[gen] = entry
    for row in rows:
        if (before is not None and row.generation >= before) or (
                not row.items or row.status is RowStatus.LAST_GOOD or not isfinite(row.generated_at)
                or not now - WINDOW <= row.generated_at <= now):
            continue
        label = row.provenance.get("display_title") or row.title
        by_generation[row.generation] = [row.generation, int(row.generated_at), _heading(label),
                                         [i.stremio_id for i in row.items]]
    visits, count = [], 0
    for gen in sorted(by_generation, reverse=True)[:MAX_VISITS]:
        entry = by_generation[gen]
        count += len(entry[3])
        if count > MAX_TITLES:
            break
        visits.append(entry)
    return visits


def retained(rows):
    """Keep a single continuation even if a protected ranking interrupted the rotation."""
    rows = list(rows)
    def key(r):
        return r.profile, r.group, r.row_key, r.media_type

    last = {}
    for row in rows:
        if FIELD in row.provenance and (key(row) not in last or row.generation >= last[key(row)].generation):
            last[key(row)] = row
    for i, row in enumerate(rows):
        if FIELD in row.provenance and row is not last[key(row)]:
            rows[i] = replace(row, provenance={k: v for k, v in row.provenance.items() if k != FIELD})
    return rows


def _interests(signals, kind):
    """Require two distinct positive recent works. One series gets one vote."""
    support = defaultdict(dict)
    blocked = signals.avoided_genres(kind) | {18}
    for recent in signals.recent:
        key = recent.key
        rating = signals.ratings.get(key)
        if (key.media_type != kind or key in signals.excluded or recent.weight <= 0
                or (rating is not None and rating < .7) or signals.title_evidence.get(key, 1) <= .18
                or (key not in signals.watched and key not in (signals.completed or ())
                    and (rating or 0) < .7)):
            continue
        for g in set(signals.genres_of(key)) - blocked:
            weight = min(1., recent.weight) * (1 + max(0., (rating or 0) - .7))
            support[g][key] = max(support[g].get(key, 0), weight)
    return {g: min(1., sum(members.values()) / 2.5)
            for g, members in support.items() if len(members) >= 2}


@dataclass
class Outlook:
    visits: dict
    seen: Counter
    headings: Counter
    recent: dict

    @classmethod
    def build(cls, profile, group, generation, now, kind, history, signals):
        rows = defaultdict(list)
        for r in history:
            if (r.profile == profile and r.media_type == kind
                    and (r.group != group or r.generation <= generation)):
                rows[r.group, r.row_key].append(r)
        visits, seen, headings = {}, Counter(), Counter()
        for (parent, key), batch in rows.items():
            entries = _visits(batch, now, generation if parent == group else None)
            if entries and parent == group:
                visits[key] = entries
            for _, when, heading, ids in entries:
                days = (now - when) / 86400
                headings[heading] += 1 / (1 + days / 12)
                for pos, sid in enumerate(ids):
                    seen[sid] += (1.25 if pos < 5 else 1.) / (1 + days / 25)
        return cls(visits, seen, headings, _interests(signals, kind))

    def remember(self, row):
        entries = self.visits.get(row.row_key)
        if not entries or row.status is RowStatus.LAST_GOOD:
            return row
        return replace(row, provenance={**row.provenance, FIELD: entries})

    def cost(self, sid):
        n = self.seen[sid]
        return min(.77, .57 * n ** .55)

    def interest(self, work):
        return max((self.recent.get(g, 0.) for g in work.item.genre_ids), default=0.)

    def priority(self, work):
        return .14 * self.interest(work) - self.cost(work.identity.imdb_id)

    def order(self, ranked, ids):
        """Defer familiar items in the native fallback, inside the verified pool only."""
        if not self.seen:
            return ranked
        adjusted = []
        for result in ranked:
            sid = ids.get(result.candidate.key)
            # Only demote. A repeat penalty must never lift a weak title
            # past an evidence threshold or change its underlying quality.
            cost = .14 * self.cost(sid) if sid else 0.
            adjusted.append(replace(result, score=result.score - cost) if cost else result)
        return sorted(adjusted, key=lambda result: -result.score)

    def familiar(self, title):
        return min(1., self.headings[_heading(title)])

    def revisit(self, row, label, target):
        """Save the extra inventory comparison for returning ideas and short shelves."""
        if not self.headings or not row.items or row.status is RowStatus.LAST_GOOD:
            return False
        return bool(len(row.items) < target or self.familiar(label) or self.familiar(row.title))

    @staticmethod
    def distinct(current, alternative):
        """Keep a full, specific collection ahead of a generic era or rating cut."""
        if len(alternative.items) < len(current.items):
            return False
        if len(alternative.items) > len(current.items):
            return True
        if current.recipe_id in {"theme", "concept", "genre_blend"}:
            evidence = alternative.provenance.get("dynamic_shelf", {}).get("requires", ())
            if (len({t for t in evidence if t.startswith("genre:")}) < 2
                    and not any(t.startswith(("subject:", "focus:", "setting:", "seed:")) for t in evidence)):
                return False
        # A renamed or reordered list alone is never a fresh collection.
        incumbents = {i.stremio_id for i in current.items}
        return 2 * sum(i.stremio_id not in incumbents for i in alternative.items) >= len(current.items)

    def collection(self, title, works, pool, opts, *, story=False):
        """Compare real membership. A new label alone cannot make a shelf fresh."""
        if not works or any(w is None for w in works):
            return 0.
        costs = [self.cost(w.identity.imdb_id) for w in works]
        cost = .5 * sum(costs) / len(costs) + .65 * sum(costs[:5]) / min(len(costs), 5)
        repeat = self.familiar(title)
        # Explore less prominent tastes only with multiple independent anchors
        # and support throughout the proposed row. Never invent a premise.
        reach = opts["balance"] / 100
        bridge = 0.
        if reach and not repeat and self.headings and len(pool.anchors) >= 4:
            common = Counter(g for w in works for g in set(w.item.genre_ids) - {18})
            for g, n in common.items():
                if n * 4 < len(works) * 3:
                    continue
                witnesses = sum(g in genres for genres, _ in pool.anchors.values())
                if 2 <= witnesses <= len(pool.anchors) / 2:
                    bridge = .16 * reach
                    break
        interest = sum(self.interest(w) for w in works) / len(works)
        # Preserve premise-led choices when the heading is familiar but
        # most of its actual titles are fresh. A repeat cast still pays.
        credit = .12 * max(0., 1 - 2 * cost) if story and self.headings else 0.
        return (.18 * interest + bridge + credit - cost
                - repeat * (.10 + .17 * opts["variation"] / 100 + .32 * cost))
