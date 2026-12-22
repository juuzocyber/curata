"""Private, read-only recommendation history from successfully activated homepage snapshots."""
from collections import defaultdict
from functools import lru_cache
import json
import time

from . import title_feedback
from .draft import InputError

DAY = 86400
WINDOW = 30 * DAY
MAX_RELEASES = 600
MAX_ROWS = 2200
MAX_PICKS = 30000

# A release exists before a write succeeds. The completed batch is the authoritative
# record of activation. A sync or rollback points to an existing release.
_RELEASES = """
    SELECT r.id, r.created, r.revision, b.previous_snapshot
      FROM home_batches b JOIN home_releases r ON r.id = b.next_snapshot AND r.profile = b.profile
     WHERE b.profile = ? AND b.status = 'published' AND b.mode IN ('publish','rotate','tick')
       AND r.created BETWEEN ? AND ?
     ORDER BY b.id DESC LIMIT ?
"""

# Only load public catalog fields. Avoid the private planner history, proofs, raw
# notices and tracker data. Compare against the actual previous page, even after rollback.
_ROWS = """
    WITH prior AS (
        SELECT g.id, g.key, json_extract(g.details,'$.generation') generation
          FROM home_release_groups rg JOIN home_groups g ON rg.group_id = g.id
          JOIN home_releases r ON r.id = rg.release AND r.profile = g.profile
         WHERE rg.release = ? AND g.profile = ?
    )
    SELECT g.key group_key, json_extract(g.details,'$.name') group_name,
           c.key, c.kind, c.name, c.metas,
           CASE WHEN p.generation = json_extract(g.details,'$.generation')
                    AND old.name = c.name AND old.mode = c.mode THEN old.metas END prior_metas
      FROM home_release_groups rg JOIN home_groups g ON rg.group_id = g.id
      JOIN home_catalogs c ON c.group_id = g.id
      LEFT JOIN prior p ON p.key = g.key
      LEFT JOIN home_catalogs old ON old.group_id = p.id AND old.key = c.key AND old.kind = c.kind
     WHERE rg.release = ? AND g.profile = ? AND (p.id IS NULL OR p.id != g.id)
       AND c.mode NOT IN ('manual','pinned')
     ORDER BY rg.position, c.position
"""


def _publications(store, profile, now):
    """Read a consistent, bounded sample, keeping whole releases together."""
    pages = []
    limited = False
    row_count = pick_count = 0
    with store.db() as db:
        db.execute("BEGIN")
        owner = db.execute("SELECT active FROM home_profiles WHERE profile=?", (profile,)).fetchone()
        if not owner or owner["active"] is None:
            return False, [], False
        releases = db.execute(_RELEASES, (profile, now - 2 * WINDOW, now, MAX_RELEASES + 1)).fetchall()
        for release in releases[:MAX_RELEASES]:
            rows = []
            args = (release["previous_snapshot"], profile, release["id"], profile)
            for row in db.execute(_ROWS, args):
                items = json.loads(row["metas"])
                if row["prior_metas"] and [m["id"] for m in items] == [
                        m["id"] for m in json.loads(row["prior_metas"])]:
                    continue  # settings-only republication
                pick_count += len(items)
                row_count += 1
                if pick_count > MAX_PICKS or row_count > MAX_ROWS:
                    limited = True
                    break
                rows.append((row["group_key"], row["group_name"], row["key"], row["kind"],
                             row["name"], items))
            if limited:
                break
            if rows:
                pages.append((release["created"], release["revision"], rows))
    return True, pages, limited or len(releases) > MAX_RELEASES


def _settings(state, profile, revision):
    # Never apply today's draft to an older snapshot. A missing revision means
    # the shelf size and filter information are unknown.
    try:
        draft = state.draft_at(profile, revision)
    except InputError:
        return {}
    return {(g["id"], row["id"], row["type"]): g["settings"] | row["overrides"]
            for g in draft["groups"] for row in g["rows"]}


def _filters(options, kind):
    """Show constraints from this revision, without claiming a cause or exposing free text."""
    fields = (("genres", "exclude_genres", "Genres"), ("keywords", "Keywords"),
              ("language", "Language"), ("country", "Country"),
              ("availability", "providers", "Streaming availability"))
    labels = [rule[-1] for rule in fields if any(options.get(k) for k in rule[:-1])]
    for low, high, label, unit in (("rating", "rating_max", "TMDB rating", ""),
                                   ("year_from", "year_to", "Release year", ""),
                                   ("runtime_min", "runtime_max", "Running time", " min")):
        start, end = options.get(low), options.get(high)
        if start is not None and end is not None:
            labels.append(f"{label} {start}–{end}{unit}")
        elif start is not None:
            labels.append(f"{label} of at least {start}{unit}")
        elif end is not None:
            labels.append(f"{label} of at most {end}{unit}")
    if options.get("exclude_watched"):
        labels.append("Exclude watched titles")
    if options.get("exclude_started_series" if kind == "series" else "exclude_in_progress_movies"):
        labels.append("Exclude titles in progress")
    return labels


def describe(app, profile, *, now=None):
    now = int(time.time() if now is None else now)
    published, pages, limited = _publications(app.homepage, profile, now)
    _, feedback = title_feedback.read(app.state, profile)
    votes = defaultdict(list)
    hidden = set()
    for vote in feedback:
        kind, tmdb = vote["key"].split("/")
        for identity in (vote["imdb"], "tmdb:" + tmdb):
            if vote["action"] == "hide":
                hidden.add((kind, identity))
            else:
                votes[kind, identity, vote["shelf"]].append(vote["action"])

    @lru_cache(maxsize=4)
    def settings(revision):
        return _settings(app.state, profile, revision)

    last_title, last_heading = {}, {}
    updates = []
    for created, revision, rows in reversed(pages):
        # Only prior publications can cause a return. Two shelves in one update
        # must not change each other's labels based on their position.
        titles, headings = {}, set()
        page = []
        for group, group_name, shelf, kind, heading, items in rows:
            subject = (kind, " ".join(heading.casefold().split()))
            headings.add(subject)
            for item in items:
                titles.setdefault((kind, item["id"]), (created, heading))
            if created < now - WINDOW:
                continue
            options = settings(revision).get((group, shelf, kind), {})
            target = options.get("target")
            short = bool(target and len(items) < target)
            visible, returns, opening_returns = [], 0, 0
            for rank, item in enumerate(items):
                key = item["id"]
                previous = last_title.get((kind, key))
                again = previous is not None and previous[0] >= created - WINDOW
                returns += int(again)
                opening_returns += int(again and rank < 5)
                if (kind, key) in hidden:
                    continue
                flags = votes.get((kind, key, ""), []) + votes.get((kind, key, shelf), [])
                visible.append({"title": item["name"], "year": item.get("releaseInfo", ""),
                                "returning": again, "feedback": flags,
                                "previous": {"at": previous[0], "heading": previous[1]} if again else None})
            page.append({"at": created, "group": group, "groupName": group_name, "shelf": shelf,
                         "kind": kind, "heading": heading, "target": target, "short": short,
                         "filters": _filters(options, kind) if short else [],
                         "repeated": last_heading.get(subject, -2 * WINDOW) >= created - WINDOW,
                         "count": len(items), "returns": returns,
                         "openingReturns": opening_returns, "items": visible})
        last_title.update(titles)
        last_heading.update(dict.fromkeys(headings, created))
        if page:
            updates.append(page)
    return {"published": published, "asOf": now, "limited": limited, "feedbackCount": len(feedback),
            "rows": [row for page in reversed(updates) for row in page]}
