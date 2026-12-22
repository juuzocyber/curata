"""Bounded editorial proposals over the same public library hits the concept recipe will retrieve.

An angle is a semantic neighbourhood intersected with an explicit subject or genre. A genre shared
by the search results can support a narrower heading. It cannot establish a character's motives.
Only public facts are cached, for the lifetime of a semantic session.
"""
from __future__ import annotations

from dataclasses import dataclass

from .model import MediaKey, MediaType
from .semantic.concepts import CONCEPTS, COVERS, EVIDENCE

POOL_SIZE = 200
MAX_ANCHORS = 32


@dataclass(frozen=True)
class Facet:
    heading: str
    concepts: tuple[str, ...]
    facts: tuple[str, ...]


# Controlled senses, not free-form word matches. The heading is limited to what the intersection
# establishes. In particular, neither "crime" nor "thriller" establishes a detective or a heist.
FACETS = {
    "procedural": Facet("Inside the Police Investigation", ("detectives",),
                        ("police procedural", "police television drama")),
    "espionage": Facet("The World of Espionage", ("conspiracies", "political_intrigue"),
                       ("espionage", "spy film", "espionage television series", "spy fiction")),
    "politics": Facet("Thrillers in the Corridors of Power", ("conspiracies", "political_intrigue"),
                      ("political thriller", "political thriller film", "political thriller television series")),
    "noir": Facet("Film Noir and Neo-Noir", ("morally_complex_crime", "twists_betrayals"),
                  ("neo-noir", "film noir", "neo-noir film")),
    "crime_thriller": Facet("Crime Thrillers", ("morally_complex_crime", "twists_betrayals"),
                            ("crime thriller film", "crime thriller", "crime thriller television series")),
    "time": Facet("Time Travel and Time Loops", ("mind_bending_scifi", "timelines"),
                  ("time travel", "time loop", "time-travel film", "time-travel television program")),
    "machine": Facet("Artificial Minds", ("philosophical_scifi", "mind_bending_scifi"),
                     ("artificial intelligence", "artificial intelligence in fiction")),
    "alternate": Facet("Histories That Never Were", ("mind_bending_scifi", "timelines"),
                       ("alternate history", "alternate history film", "alternate history television series")),
    "disaster": Facet("When Disaster Strikes", ("survival",),
                      ("disaster film", "disaster television series")),
    "survivors": Facet("Fighting to Stay Alive", ("survival",), ("survival film", "survival fiction")),
    "collapse": Facet("Life After the Apocalypse", ("post_apocalypse",),
                      ("post-apocalyptic film", "post-apocalyptic television series", "post-apocalyptic fiction",
                       "post-apocalyptic anime and manga")),
    "dystopian": Facet("Dystopian Worlds", ("dystopia",),
                       ("dystopian film", "dystopian television series", "dystopian fiction")),
    "vengeance": Facet("Tales of Revenge", ("revenge",), ("revenge", "revenge series", "revenge film")),
    "ghosts": Facet("Ghosts and Hauntings", ("supernatural_mysteries", "small_town_mysteries"),
                    ("ghost film", "ghost", "ghost story", "haunted house")),
    "dark_fantasy": Facet("The Darker Side of Fantasy Anime", ("anime_mind", "supernatural_battles"),
                          ("dark fantasy", "dark fantasy anime and manga")),
    "psychological": Facet("Thrillers of the Mind", ("mind_games", "reality_illusion", "slow_burn_mysteries"),
                           ("psychological thriller", "psychological thriller film")),
    "cyberpunk": Facet("Cyberpunk Worlds", ("philosophical_anime", "dystopia", "philosophical_scifi"),
                       ("cyberpunk", "cyberpunk film", "cyberpunk anime and manga")),
    "organized": Facet("Inside Organized Crime", ("morally_complex_crime", "twists_betrayals"),
                       ("gangster film", "organized crime", "mafia film", "yakuza film")),
}


def planning_facets():
    from .review_policy import variant
    if variant() == "legacy":
        return {k: f for k, f in FACETS.items() if k not in ("cyberpunk", "organized")}
    return FACETS


def premise(recipe_id, params):
    """Underlying idea independent of wording, medium, inferred audience and editorial modifiers."""
    if recipe_id == "concept":
        key = params.get("concept")
        return key if key in CONCEPTS else None
    if recipe_id == "theme":
        key = params.get("theme")
        return COVERS.get(key, key)
    if recipe_id == "composed" and params.get("keywords_any"):
        keywords = frozenset(params["keywords_any"])
        if keywords == {"alternate reality", "simulated reality", "dream"}:
            return "reality_illusion"
        if keywords == {"time loop", "time travel", "alternate reality"}:
            return "mind_bending_scifi"
        if keywords == {"conspiracy"}:
            return "conspiracies"
    return None


def facts(record):
    data = record.get("facts") or {}
    return frozenset(str(term).strip().casefold() for field in ("genre", "subject") for term in data.get(field) or ())


def defer_repeats(ranked, medium, history, preview_history, page):
    """Prefer new ideas within the existing retry budget, even after a primary fails.

    Keep the positions already reserved for watched seeds. No group is assumed to advance at
    another group's rate. Live rows count even when they have been retained for several visits.
    """
    from .strategist import _idea_key, preview_title
    recent = {}
    previous = [*history, *preview_history]
    for row in previous:
        recent[row.group] = max(recent.get(row.group, row.generation), row.generation)

    def tags(recipe, params, title):
        out = {_idea_key(recipe, params)}
        if key := premise(recipe, params):
            out.add("premise:" + key)
        if recipe == "concept" and params.get("facet"):
            out.add("facet:" + str(params["facet"]))
        if title:
            out.add("label:" + title.strip().casefold())
        return out

    shown = {}
    for rows, live in ((previous, False), (page, True)):
        for row in rows:
            value = 3 if live else 2 - (recent[row.group] - row.generation)
            if value > 0:
                for token in tags(row.recipe_id, row.params, row.title):
                    shown[token] = max(value, shown.get(token, 0))
    if not shown:
        return ranked

    def order(entry):
        recipe, params = entry
        tokens = tags(recipe.id, params, preview_title(recipe.id, params, medium))
        return max(shown.get(token, 0) for token in tokens)

    fixed = {"more_like", "more_like_these"}
    choices = iter(sorted((entry for entry in ranked if entry[0].id not in fixed), key=order))
    return [entry if entry[0].id in fixed else next(choices) for entry in ranked]


def supported(record, facet):
    return not facts(record).isdisjoint(facet.facts)


def anchors(signals, session, medium):
    """One vote per work in this format. An incomplete sample or a low rating is not endorsement."""
    groups = {}
    engagement = getattr(signals, "title_evidence", {})
    seeds = sorted(signals.seeds, key=lambda s: (-s.weight, str(s.key)))
    snap = session.snapshot
    for seed in [s for s in seeds if s.key.media_type is medium][:MAX_ANCHORS]:
        key = seed.key
        if key in signals.excluded or signals.ratings.get(key, 1) <= 0.5 or engagement.get(key, 1) <= 0.18:
            continue
        if key not in signals.watched and key not in (signals.completed or ()) and (
                seed.reason != "favorite" and signals.ratings.get(key, 0) < 0.7):
            continue
        loc = snap.locate(medium.tmdb_path, key.tmdb_id)
        if loc is None or not snap.searchable_at(loc):
            continue
        work = snap.franchise_of(loc) or str(key)
        groups.setdefault(work, set()).update(facts(snap.record(loc)))
    return tuple(groups.values())


@dataclass(frozen=True)
class Match:
    key: MediaKey
    work: str
    facets: frozenset[str]
    eligible: bool


def pool(session, concept, medium):
    """Screen the first recipe pool against the existing semantic floor, before counting distinct works.

    The real eligibility, identity, artwork, tone and post-verification evidence checks still apply.
    Never cache viewing evidence or include it in a search request.
    """
    from .coherence import CONCEPT_CLOSE, CONCEPT_DELTA, _supported, concept_hits
    memo = getattr(session, "_concept_pool", None)
    if memo is None:
        memo = session._concept_pool = {}
    index = (concept, medium)
    if index not in memo:
        snap = session.snapshot
        hits = concept_hits(session, concept, medium.tmdb_path)[:POOL_SIZE]
        options = {k: f for k, f in FACETS.items() if concept in f.concepts}
        result = []
        for hit in hits:
            loc = hit.shard, hit.row
            media, tid = snap.key_of(loc)
            if media != medium.tmdb_path or tid < 1:
                continue
            key = MediaKey(medium, tid)
            work = snap.franchise_of(loc) or str(key)
            gap = hits[0].score - hit.score
            row = snap.record(loc) if gap <= CONCEPT_DELTA else {}
            ok = gap <= CONCEPT_CLOSE or (gap <= CONCEPT_DELTA and _supported(row, EVIDENCE[concept]))
            tags = facts(row) if ok else frozenset()
            lenses = frozenset(k for k, f in options.items() if not tags.isdisjoint(f.facts))
            result.append(Match(key, work, lenses, ok))
        memo[index] = tuple(result)
    return memo[index]


def depth(matches, signals):
    """Count independent works, excluding known exclusions and already completed works for planning."""
    counts = {}
    exclude = signals.hard_exclusions(True)
    for match in matches:
        if match.eligible and match.key not in exclude:
            counts.setdefault("", set()).add(match.work)
            for key in match.facets:
                counts.setdefault(key, set()).add(match.work)
    return {k: len(v) for k, v in counts.items()}


def restrictions(session, concept, facet, medium):
    """Return keys to skip before costly hydration and identity checks. Decline unsupported requests."""
    option = FACETS.get(facet)
    if option is None or concept not in option.concepts:
        return None
    try:
        matches = pool(session, concept, medium)
        if not any(facet in m.facets for m in matches):
            return None
        return frozenset(m.key for m in matches if facet not in m.facets)
    except Exception:  # A broken library cannot qualify a factual claim.
        return None


def qualify(accepted, session, concept, facet, media, info):
    """Recheck the exact public fact on each verified identity, including tail spares. Fail closed."""
    option = FACETS.get(facet)
    kept = []
    if info and option and concept in option.concepts:
        try:
            snap = session.snapshot
            for item in accepted:
                key = item[0].candidate.key
                loc = snap.locate(media, key.tmdb_id)
                if key.media_type.tmdb_path == media and loc is not None and snap.searchable_at(loc) and (
                        snap.key_of(loc) == (media, key.tmdb_id) and supported(snap.record(loc), option)):
                    kept.append(item)
        except Exception:
            kept = []
    return kept, {**info, "facet": facet, "fact_matches": len(kept), "fact_dropped": len(accepted) - len(kept)}
