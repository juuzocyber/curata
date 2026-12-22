"""Order a settled automatic collection. No retrieval, eligibility or allocation here."""
from collections import Counter
from dataclasses import replace

from . import direct_evidence, direct_shelves, media_mix
from .coherence import KIDS
from .concept_evidence import FACETS
from .dynamic_shelves import normalized
from .model import IdentityStatus, RowStatus
from .ranking import weighted_rating
from .semantic.hybrid import YEAR_TOLERANCE
from .viewer_interests import _context


# Explicitly opt in. New chart recipes and unfamiliar forms keep their own order.
_AUTOMATIC = {"composed", "concept", "theme", "genre_blend", "genre_essentials",
              "anime", "hidden_gems", "world_cinema", "rediscovered", "more_like"}


def _strength(result, tags, works):
    """Heading evidence, corroboration and viewer fit, with a bounded quality signal.

    The same vote prior applies across languages. Popularity and the volume of
    translated text earn no bonus. Keep the upstream rank as a small preference
    for close calls, including variation and library evidence unavailable here.
    """
    facet = FACETS.get(result.params.get("facet"))
    subject = next((t[8:] for t in tags if t.startswith("subject:")),
                   facet.heading if facet else result.title)
    genres = {int(t[6:]) for t in tags if t.startswith("genre:") and t[6:].isdigit()}
    genres.update(result.params.get("genres_all") or ())
    counts = Counter(g for w in works for g in w.item.genre_ids)
    # Secondary genre evidence distinguishes a central match from a crossover.
    # Avoid assuming broad Drama or the Animation format alone defines a story.
    common = {g for g, n in counts.items() if n * 2 >= len(works)} - {16, 18} - genres
    values = []
    for row_item, work in zip(result.items, works, strict=True):
        item = work.item
        quality = weighted_rating(item.vote_average, item.vote_count, result.media_type)
        labels = set(item.genre_ids)
        claim = subject in work.subjects or bool(facet and not work.facts.isdisjoint(facet.facts))
        corroborated = subject in work.cues and work.subjects.get(subject) != "synopsis"
        named = len(genres & labels) / max(1, len(genres))
        focus = len(common & labels) / max(1, len(common | (labels - genres - {16, 18})))
        # Preserve the native scorer's viewer affinity. Standard stores it on
        # [0, 1], dynamic shelves store an already weighted contribution.
        parts = row_item.components
        personal = parts.get("affinity", 0.)
        relevance = parts.get("relevance", 0.)
        prior = (len(works) - row_item.rank) / len(works)
        values.append(.32 * claim + .15 * corroborated + .32 * named + .21 * focus
                      + .53 * personal + .15 * relevance + .13 * prior
                      + .17 * max(-1.5, min(1.5, quality - 7.))
                      - .18 * (work.entry in {"sequel", "later", "spin-off"}))
    return values


def _direct(result, catalog, signals, works):
    """Only the exact, positively supported automatic seed can license a move."""
    if not signals or not direct_shelves.automatic(result, signals):
        return None
    anchor = direct_shelves._anchor(result, signals)
    seed = catalog.items.get(anchor.key)
    if (not seed or normalized(seed.item.title) != normalized(anchor.title)
            or anchor.year and abs(seed.item.year - anchor.year) > YEAR_TOLERANCE
            or KIDS.intersection(seed.item.genre_ids)
            or any(KIDS.intersection(signals.genres_of(k)) for k in signals.watched)):
        return None
    edges = catalog.edges.get(anchor.key, ())
    links = [direct_evidence.compare(seed, w, edge=w.item.key in edges, comic=True) for w in works]
    plots = [direct_evidence.story_links(seed, w) for w in works]
    return links, plots


def strongest_first(result, slot, catalog, signals, seen, *, model=None):
    """Permute a verified collection, keeping every positional proof attached."""
    n = len(result.items)
    provenance = result.provenance
    if (result.recipe_id not in _AUTOMATIC or result.status is RowStatus.LAST_GOOD
            or slot.mode != "auto" or slot.fixed_theme or slot.instruction or slot.theme_pool
            or slot.constraints or slot.source_params or not 2 <= n <= slot.size
            or provenance.get("instruction") or provenance.get("editorial_snapshot")
            or result.params.get("sort") or result.params.get("order")
            or len({i.stremio_id for i in result.items}) != n
            or not all(direct_shelves._verified(i, catalog) for i in result.items)):
        return result
    works = [catalog.items[i.key] for i in result.items]
    if any(w.identity.status is not IdentityStatus.VERIFIED or not w.item.genre_ids for w in works):
        return result
    proof = provenance.get("dynamic_shelf")
    tags = (proof or {}).get("requires", ())
    if proof is not None and len(proof.get("proofs", ())) != n:
        return result
    if "seed" in tags:
        # Composed seed ideas already carry a curated order and no recipe anchor.
        return result
    values = _strength(result, tags, works)
    direct = result.recipe_id == "more_like"
    if direct:
        evidence = _direct(result, catalog, signals, works)
        if not evidence:
            return result
        links, plots = evidence
        values = [v * .25 + link.score / 100 for v, link in zip(values, links)]
    elif model:
        values = [v + model.work_delta(work) for v, work in zip(values, works)]

    if not direct and getattr(slot, "reactions", None):
        values = [v + slot.reactions.work_delta(work) for v, work in zip(values, works)]

    strength = values
    outlook = getattr(slot, "freshness", None)
    if not direct and outlook:
        values = [v + .55 * slot.freshness.priority(work) for v, work in zip(values, works)]

    # Keep the actual rotation's audience, prior exposure and requested origin
    # mix at every position. Different languages can compete on equal terms.
    groups = []
    for work in works:
        origin = media_mix.of_candidate(work.item) if slot.media_balance != "personalized" else None
        groups.append((_context(work), origin, work.identity.imdb_id in seen, 99 in work.item.genre_ids,
                       "spotlight" in tags and len(groups) < 10,
                       bool(work.facts & direct_evidence._ADULT), bool(work.facts & direct_evidence._CHILD)))
    languages = [w.item.original_language for w in works]
    families = [w.franchise for w in works]
    used, shown = Counter(), set()
    order = list(range(n))
    for pos in range(n):
        positions = [j for j in range(pos, n) if groups[order[j]] == groups[order[pos]]]

        def priority(j):
            i = order[j]
            # Variety breaks close calls, without preferring any one language.
            return (values[i] - .055 * min(2, used[languages[i]]) - .25 * (families[i] in shown), -i)

        for j in sorted(positions, key=priority, reverse=True):
            i = order[j]
            if j == pos:
                break
            passed = [order[p] for p in positions if p < j]
            if families[i] and (families[i] in shown or any(families[k] == families[i] for k in passed)):
                continue
            if direct:
                # Never push a more specific link down, undo an independently
                # checked lead, or move a merely similar genre into the opening.
                if (not links[i].strong or not links[i].proof
                        or any(links[k].score > links[i].score or plots[k] - plots[i] for k in passed)
                        or pos < 3 and links[order[pos]].strong):
                    continue
            # Stable insertion within this audience. Other positions are fixed.
            for p, member in zip(positions, [i, *passed]):
                order[p] = member
            break
        selected = order[pos]
        used[languages[selected]] += 1
        if families[selected]:
            shown.add(families[selected])
    if outlook and not direct and n > 5:
        # One final pass on the settled row. A new title can replace a return
        # in the opening only within the same audience and origin. Leave
        # direct links, franchise sequence and explicit taste choices intact.
        for pos in range(4, -1, -1):
            prior = order[pos]
            if not outlook.seen[works[prior].identity.imdb_id]:
                continue
            choices = []
            for j in range(5, n):
                alt = order[j]
                if (outlook.seen[works[alt].identity.imdb_id] or groups[alt][2]
                        or groups[prior][:2] != groups[alt][:2] or groups[prior][3:] != groups[alt][3:]
                        or languages[prior] != languages[alt]
                        or strength[alt] < strength[prior] - .12
                        or values[alt] <= values[prior]
                        or families[alt] and families.count(families[alt]) > 1
                        or families[prior] and families.count(families[prior]) > 1):
                    continue
                choices.append(j)
            if choices:
                best = max(choices, key=lambda p: values[order[p]])
                order[pos], order[best] = order[best], order[pos]
    if order == list(range(n)):
        return result
    if proof is not None:
        proof = {**proof, "proofs": [proof["proofs"][i] for i in order]}
        provenance = {**provenance, "dynamic_shelf": proof}
    items = tuple(replace(result.items[i], rank=r) for r, i in enumerate(order, 1))
    return replace(result, items=items, provenance=provenance)
