"""Local composition of reviewed editorial picks and verified themed supplements."""

from collections import Counter
from dataclasses import dataclass, replace
import re
from typing import Iterable, Mapping

from ..model import MediaKey, MediaType, RowItem
from .editorial_metadata import MetadataTheme


@dataclass(frozen=True, slots=True)
class ThemeEvidence:
    """A local, reviewed definition of the editorial promise.

    Each clause supplies equivalent phrases for one necessary part of the premise.
    Require all clauses within one small span of licensed story text.
    """

    clauses: tuple[tuple[str, ...], ...]
    span_sentences: int = 2

    def matches(self, story: str) -> bool:
        if not self.clauses or any(not clause for clause in self.clauses) or self.span_sentences not in (1, 2):
            return False
        sentences = re.split(r"(?<=[.!?])\s+", story)
        for index in range(len(sentences)):
            window = " ".join(sentences[index:index + self.span_sentences])
            words = " " + " ".join(re.findall(r"\w+", window.casefold())) + " "
            if all(any(" " + phrase.casefold() + " " in words for phrase in clause) for clause in self.clauses):
                return True
        return False


@dataclass(frozen=True, slots=True)
class EditorialCore:
    """Only a trusted local review may create the collection used by Studio."""

    title: str
    connection: str
    medium: MediaType
    picks: tuple[MediaKey, ...]
    theme: ThemeEvidence | None
    support: frozenset[MediaKey] = frozenset()
    metadata: MetadataTheme | None = None
    narrative: bool = True


COLLECTION_MINIMUM = 2


@dataclass(frozen=True, slots=True)
class Composition:
    items: tuple[RowItem, ...]
    ai_count: int
    standard_count: int
    status: str

    def attribution(self):
        return {"ai_selected": self.ai_count, "standard_supplements": self.standard_count,
                "status": self.status}


def compose_shelf(
    core: EditorialCore | None,
    verified: dict[MediaKey, RowItem],
    standard_order: Iterable[MediaKey],
    *,
    target: int,
    minimum: int = 0,
    supplement: bool = True,
    excluded: Iterable[MediaKey] = (),
    occupied_ids: Iterable[str] = (),
    occupied_titles: Iterable[str] = (),
    franchises: Mapping[MediaKey, str] | None = None,
    occupied_franchises: Iterable[str] = (),
    recent_ids: Iterable[str] = (),
    head_repeat_budget: int = 0,
    repeat_budget: int = 0,
    decisions: dict | None = None,
) -> Composition:
    """Each input card is locally verified against its constraints and editorial promise.

    Standard ordering is already decided by the local ranker. Generative output
    contributes only the reviewed leading picks and never controls the tail.
    """
    if core is None:
        return Composition((), 0, 0, "no_verified_core")
    if not 0 <= minimum <= target <= 50 or target < 1:
        return Composition((), 0, 0, "minimum_unreachable")

    blocked = set(excluded)
    occupied = set(occupied_ids)
    titles = {re.sub(r"\W+", "", title.casefold()) for title in occupied_titles if title}
    family = Counter(occupied_franchises)
    franchises = franchises or {}
    recent = set(recent_ids)
    selected = []
    repeats = 0
    head_repeats = 0

    def add(keys, role):
        nonlocal repeats, head_repeats
        found = 0
        for key in keys:
            if len(selected) >= target:
                break
            row = verified.get(key)
            if (row is None or row.key != key or row.key.media_type is not core.medium or key in blocked
                    or not row.imdb_id or not re.fullmatch(r"tt[0-9]{5,12}", row.imdb_id) or row.stremio_id != row.imdb_id):
                if decisions is not None:
                    decisions.setdefault(str(key), "excluded_or_unverified")
                continue
            if row.imdb_id in occupied:
                if decisions is not None:
                    decisions[str(key)] = "duplicate_identity"
                continue
            name = re.sub(r"\W+", "", row.title.casefold())
            group = franchises.get(key)
            if not name or name in titles or (group and family[group] >= 2):
                if decisions is not None:
                    decisions[str(key)] = "duplicate_title_or_franchise_limit"
                continue
            is_repeat = row.imdb_id in recent
            in_head = len(selected) < 5
            if is_repeat and (repeats >= repeat_budget or (in_head and head_repeats >= head_repeat_budget)):
                if decisions is not None:
                    decisions[str(key)] = "freshness_limit"
                continue
            occupied.add(row.imdb_id)
            titles.add(name)
            if group:
                family[group] += 1
            blocked.add(row.key)
            repeats += is_repeat
            head_repeats += is_repeat and in_head
            found += 1
            selected.append(replace(row, rank=len(selected) + 1, sources=(*row.sources, role)))
            if decisions is not None:
                decisions[str(key)] = role
        return found

    ai_count = add(core.picks, "editorial_ai")
    if not ai_count:
        return Composition((), 0, 0, "no_verified_core")
    standard_count = add(standard_order, "editorial_standard") if supplement else 0
    if len(selected) < max(minimum, COLLECTION_MINIMUM):
        # A theme describes what several titles share. One surviving title cannot show that connection, so the
        # shelf falls back instead of publishing a renamed single-title collection.
        return Composition((), 0, 0, "minimum_unmet" if len(selected) < minimum else "collection_too_small")
    return Composition(tuple(selected), ai_count, standard_count, "complete" if len(selected) == target else "short")


def candidate_neighborhood(catalog, core, keys, *, floor=True):
    """Keep candidates reasonably close to the verified core before checking their stories.

    ``floor=False`` scores already verified titles without the locality cut (ordering only)."""
    from ..local_retrieval import unit

    anchors = [catalog.evidence.item(str(key)) for key in core.picks]
    vectors = [entry[0] for entry in anchors if entry]
    if not vectors:
        return {}
    center = unit(sum(vectors))
    # Calibrate locality on the reviewed core. Story support is a separate gate.
    floor = max(0.50, min(float(v @ center) for v in vectors) - 0.12) if floor else -1.0
    candidates = {}
    picked = set(core.picks)
    for key in keys:
        evidence = catalog.evidence.item(key)
        if not evidence or key not in catalog.items:
            continue
        candidate = MediaKey.parse(key)
        if candidate in picked:
            continue
        similarity = float(evidence[0] @ center)
        if similarity >= floor:
            candidates[candidate] = similarity
    return candidates


def rank_supplements(catalog, core, signals, *, today=None):
    """Search locally around reviewed seeds and require direct story support."""
    if core.metadata and not core.narrative:
        from ..local_retrieval import retrieve

        affinity = retrieve(catalog, signals, core.medium.value).score
        picks = {str(key) for key in core.picks}
        facts = catalog.editorial_facts or catalog.items
        matches = ((MediaKey.parse(key), affinity.get(key, 0.0)) for key, item in facts.items()
                   if key not in picks and not core.metadata.failures(item, today))
        return dict(sorted(matches, key=lambda pair: (-pair[1], str(pair[0]))))
    if core.theme is None and not core.support:
        return {}
    from ..local_retrieval import retrieve

    kind = core.medium.value
    keys = catalog.keys[kind] if core.theme is not None else (str(key) for key in core.support)
    # Validator-verified support already passed the story-evidence gate; locality only orders it.
    related = candidate_neighborhood(catalog, core, keys, floor=core.theme is not None)
    affinity = retrieve(catalog, signals, kind).score
    candidates = {}
    for identity, similarity in related.items():
        if core.theme is not None:
            key = str(identity)
            story = catalog.long_stories.get(key) or catalog.story(key)[0]
            if not story or not core.theme.matches(story):
                continue
        candidates[identity] = 0.80 * similarity + 0.20 * affinity.get(str(identity), similarity)
    return dict(sorted(candidates.items(), key=lambda pair: (-pair[1], str(pair[0]))))


def final_copy(core, items, *, name=None):
    """Public copy built from the final membership only.

    The name is the verified premise (or the user's own name). The description makes no plot claim: it states how
    the final titles were chosen, and mentions Standard additions only when some are actually shown.
    """
    if len(items) < COLLECTION_MINIMUM:
        raise ValueError("An editorial collection needs at least two final titles")
    roles = [(item.get("source", "") if isinstance(item, dict) else (item.sources[-1] if item.sources else ""))
             for item in items]
    selected = sum(role == "editorial_ai" for role in roles)
    added = sum(role == "editorial_standard" for role in roles)
    if not selected:
        raise ValueError("An editorial collection needs an AI-selected title")
    kind = "films" if core.medium is MediaType.MOVIE else "series"
    if core.metadata:
        basis = "local catalog facts and licensed story evidence" if core.narrative else "local catalog facts"
        reason = f"AI-selected {kind}, checked against {basis}. {core.metadata.label()}."
        if added:
            reason += f" Curata added {added} more that meet the same requirements."
        return (name or core.title), reason
    reason = f"AI-selected {kind} whose stories share this premise, checked against licensed story text."
    if added:
        reason += f" Curata added {added} more with locally verified story support for the same premise."
    return (name or core.title), reason
