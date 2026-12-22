"""Alternative interpretations of a single anchor using local, public library features.

Claims here only change scores. Never display a plot inference as a fact.
"""
from dataclasses import replace
import re

# Distinct concrete cues can support one story direction. The prompts are public constants.
ANGLES = {
    "perception": (r"dream|amnesia|memor|simulated reality|delusion|hallucination|flashback|unreliable narrator",
                   "a story of dreams, false memories and illusions where people can no longer trust what is real"),
    "time": (r"time travel|time.travel|time loop|predestination|causality|parallel universe",
             "a time paradox, changing events through time travel or being trapped in a time loop"),
    "theft": (r"heist|caper|bank robber|art theft",
              "a crew of professional thieves meticulously plans and executes a complicated robbery"),
    "contact": (r"alien|extraterrestrial|first contact",
                "the first encounter with an alien civilization and the struggle to communicate with them"),
    "control": (r"cyberpunk|dystopi|surveillance|mind control|artificial intelligence|corporate",
                "a corporation or government uses technology to control people's minds and lives"),
    "obsession": (r"psychological thriller|obsession|paranoia|alienation|mental disorder",
                  "psychological suspense about isolation, obsession and paranoia as someone begins to unravel"),
    "society": (r"racism|social class|exploitation|class conflict|satir|black comedy|prejudice",
                "social satire exposing prejudice, privilege and the exploitation of people by a powerful elite"),
    "vendetta": (r"revenge|vengeance|vigilante", "someone sets out to take revenge for a terrible wrong"),
    "collapse": (r"zombie|apocalyp|pandemic|epidemic", "people trying to survive an outbreak as society collapses"),
    "underworld": (r"gangster|organized crime|mafia|yakuza|drug cartel|mob film",
                   "a struggle for power and loyalty inside an organized crime family"),
    "investigation": (r"serial killer|police procedural|criminal investigation|detective fiction",
                      "a detective investigates a series of disturbing murders and tracks the killer"),
    "journey": (r"mytholog|epic film|sword and|quest|legendary",
                "a hero sets out on a perilous quest in a world of myth and legend"),
    "growing": (r"coming.of.age|adolescen|growing up",
                "a young person growing up and finding their identity through friendship and first love"),
    "frontier": (r"space opera|space travel|space exploration|astronaut|outer space",
                 "an ambitious science fiction story of astronauts exploring space and distant worlds"),
    "romance": (r"romantic comedy|romantic drama|unrequited love|romance film",
                "a romance about two people falling in love despite obstacles keeping them apart"),
}


def directions(facts):
    text = " | ".join(v for field in ("subject", "genre") for v in facts.get(field, ()))
    return {k for k, (pattern, _) in ANGLES.items() if re.search(pattern, text, re.I)}


# Deliberately literal. For instance, an alien invasion does not imply first contact.
DEVICES = frozenset("""
cyberpunk|steampunk|heist film|caper film|time loop|time travel|time-travel film|amnesia|
first contact fiction|alien invasion|zombie film|body horror|slasher film|ghost film|
legal thriller|courtroom drama|gangster film|organized crime|revenge|serial killer|
virtual reality|simulated reality|space opera|martial arts film|samurai film|
siege|prison escape|artificial intelligence|spy film|kaiju film|mecha|isekai
""".strip().replace("\n", "").split("|"))


def precise(ranked, snap, ref, locate, genres, peers):
    """Specific shared devices plus story and quality. No general semantic expansion."""
    anchor = snap.record(ref)
    def devices(record):
        facts = record.get("facts") or {}
        return DEVICES.intersection([*facts.get("subject", ()), *facts.get("genre", ())])
    cues = devices(anchor)
    if not cues or not genres or len(ranked) < 6:
        return ranked
    v = snap.vector(ref)
    result = []
    for item in ranked:
        c = item.candidate
        result.append(item)
        if any(bool(genres & mask) != bool(mask.intersection(c.genre_ids)) for mask in ({16}, {10751, 10762})):
            continue
        loc = locate(c.key, c.year)
        if loc is None:
            continue
        w = snap.vector(loc)
        sim = float(v @ w)
        if sim < .64 or item.components.get("quality", 0) < .25:
            continue
        other = snap.record(loc)
        common = cues & devices(other)
        if not common or not genres.intersection(c.genre_ids):
            continue
        support = max((float(w @ peer) for peer in peers), default=0.)
        # Counteract one broad source advantage, with a ceiling across correlated tags.
        delta = min(.36, .11 + (sim - .64) * 1.7 + .10 * item.components["quality"]
                    + min(.065, max(0., support - .67)))
        if c.title.casefold() == anchor["label"].casefold():
            delta = -.12
        result[-1] = replace(item, score=item.score + delta, base=item.base + delta,
                             components={**item.components, "shared_device": delta})
    return sorted(result, key=lambda s: (-s.score, s.candidate.key))


def rerank(ranked, session, ref, locate, genres, peers, mode):
    """Compare seed, other works and candidates along several independently supported angles."""
    import numpy as np
    snap = session.snapshot
    record = snap.record(ref)
    anchor = record.get("facts") or {}
    vector = snap.vector(ref)
    keys = directions(anchor)
    options = {}
    for name in sorted(keys):
        query = session._query_vector(ANGLES[name][1]) if mode not in ("direct", "facts") else None
        # Local neighbourhood, not a single collapsed profile average.
        votes = sorted((max(0., float(query @ p) - .42) for p in peers), reverse=True)[:3] if query is not None else []
        options[name] = query, min(.14, sum(votes) * .6)
    rows = []
    for s in ranked:
        c = s.candidate
        loc = locate(c.key, c.year)
        if loc is None or (genres and any(bool(genres & group) != bool(group.intersection(c.genre_ids))
                                          for group in ({10751, 10762}, {16}))):
            continue
        v = snap.vector(loc)
        sim = float(v @ vector)
        if sim < .58:
            continue
        facts = snap.record(loc).get("facts") or {}
        tags = directions(facts)
        common = {k for k in ("director", "creator", "subject", "based_on")
                  if set(anchor.get(k, ())).intersection(facts.get(k, ()))}
        rows.append((s, v, sim, tags, common))
    if len(rows) < 4:
        return ranked
    updates = {}
    matrix = np.stack([r[1] for r in rows])
    strengths = {}
    for name, (query, votes) in options.items():
        if query is None:
            continue
        scores = matrix @ query
        # A close reading must stand out even against other neighbours of the seed.
        floor = max(.40, float(np.median(scores)) + .025)
        strengths[name] = np.clip((scores-floor)/.09, 0, 1)
    for i, (s, v, sim, tags, common) in enumerate(rows):
        matches = tags & keys
        signal = min(1., max(0., (sim - .61) / .10))
        story = max((float(vals[i]) * (.34 + options[k][1]) for k, vals in strengths.items()), default=0.)
        exact = max((.26 + options[k][1] for k in matches), default=0.)
        peer = max((float(v @ p) for p in peers), default=0.)
        direct = min(.30, max(0., (sim - .64) * 2.2))
        if mode == "direct":
            delta = direct
        else:
            if not (common or matches or story > .11):
                continue
            gain = max(story, exact) + .08 * bool(common) + .06 * (len(matches) > 1)
            if mode == "facts":
                gain = exact
            else:
                gain += direct + min(.12, max(0., (peer - .66) * 1.4))
            delta = min(.52, signal * gain)
        if record.get("label", "").casefold() == s.candidate.title.casefold():
            delta = -.25
        if delta:
            updates[s.candidate.key] = replace(s, score=s.score+delta, base=s.base+delta,
                                               components={**s.components, "story_link": delta})
    if mode == "focus":
        # Protect the spine of a strong conventional result. Compete for up to two
        # openings by strength of the link itself, not another vote for popularity.
        by_key = {s.candidate.key: s for s in ranked}
        alternatives = []
        for s, vec, sim, tags, common in rows:
            match = tags & keys
            changed = updates.get(s.candidate.key)
            if changed is None:
                continue
            if changed.score < s.score:
                if len(rows) > 7:
                    by_key[s.candidate.key] = changed
                continue
            # Broad aliens, love stories and growing up don't establish a distinctive connection.
            if not (common or match - {"contact", "romance", "growing"}):
                continue
            if sim < .64 or s.components["quality"] < .35 or s.components["penalty"] < 0:
                continue
            if sim < .70 and not (match or "based_on" in common):
                continue
            strength = (changed.score - s.score + .18 * s.components["quality"] +
                        .07 * bool(common) + .08 * bool(match))
            if strength >= .48:
                alternatives.append((strength, s, match))
        used = set()
        for strength, s, match in sorted(alternatives, key=lambda a: -a[0]):
            if len(used) >= 2:
                break
            angle = tuple(sorted(match))
            if angle in used:
                continue
            target = ranked[1 + len(used)].score + .018
            delta = min(.48, target - s.score)
            if delta > .02:
                used.add(angle)
                by_key[s.candidate.key] = replace(s, score=s.score+delta, base=s.base+delta,
                                                  components={**s.components, "story_link": delta})
        updates = by_key
    return sorted((updates.get(s.candidate.key, s) for s in ranked), key=lambda s: (-s.score, s.candidate.key))


def corroborated(ranked, session, ref, locate, genres, peers, consensus=True):
    """Review-only. A shared interpretation must also stand out for two positive neighbours."""
    if len(peers) < 2 or not genres or len(ranked) < 10:
        return ranked
    import numpy as np
    snap = session.snapshot
    record = snap.record(ref)
    cues = directions(record.get("facts") or {})
    if not cues:
        return ranked
    rows = []
    for s in ranked:
        c = s.candidate
        if any(bool(genres & mask) != bool(mask.intersection(c.genre_ids)) for mask in ({16}, {10751, 10762})):
            continue
        loc = locate(c.key, c.year)
        if loc is not None:
            rows.append((s, loc))
    if len(rows) < 8:
        return ranked
    matrix = np.stack([snap.vector(loc) for _, loc in rows])
    links = matrix @ np.stack(peers).T
    # Normalize each interest against this pool. One near-duplicate cannot provide both votes.
    residual = links - np.maximum(.63, np.median(links, axis=0))
    joint = np.sort(residual, axis=1)[:, -2]
    direct = matrix @ snap.vector(ref)
    angles, supported = {}, {}
    for tag in sorted(cues):
        vector = session._query_vector(ANGLES[tag][1])
        if vector is not None:
            matches = matrix @ vector
            angles[tag] = matches - max(.435, float(np.median(matches)))
            if consensus and sorted(float(vector @ p) for p in peers)[-2] >= .48:
                supported[tag] = matches
    alternatives = []
    for i, (s, loc) in enumerate(rows):
        if direct[i] < .64 or s.components["quality"] < .3 or s.components["penalty"] < 0:
            continue
        if s.candidate.title.casefold() == record["label"].casefold():
            continue
        facts = cues & directions(snap.record(loc).get("facts") or {})
        agreement = max((float(v[i]) for tag, v in supported.items()
                         if angles[tag][i] > .03), default=0.)
        if joint[i] < .018 and agreement < .49:
            continue
        strength = max([v[i] for v in angles.values()] + [0.])
        if not facts and strength < .04:
            continue
        score = (.3 * s.components["quality"] + max(2 * joint[i], agreement - .41) + (direct[i] - .64)
                 + min(.15, strength * 1.3) + .06 * bool(facts))
        if score >= .33:
            alternatives.append((float(score), s))
    boosts = {}
    for _, s in sorted(alternatives, key=lambda x: -x[0])[:2]:
        delta = min(.44, ranked[1 + len(boosts)].score + .012 - s.score)
        if delta > 0:
            boosts[s.candidate.key] = replace(s, score=s.score+delta, base=s.base+delta,
                                              components={**s.components, "story_link":delta})
    return sorted((boosts.get(s.candidate.key, s) for s in ranked), key=lambda s: (-s.score, s.candidate.key))
