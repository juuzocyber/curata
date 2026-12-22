"""Cache-only candidate-first Discover ranking and local shelf allocation."""

from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass, replace
from itertools import combinations, product, zip_longest
import json
import math
from pathlib import Path
import re
import sqlite3
import zlib

import numpy as np

from .interests import interests
from .model import MediaKey, MediaType
from .signals import medium_of
from .storage import HARD_MAX_AGE
from .tmdb import candidate_from

KINDS = ("movie", "series")
INTERESTS_TITLE = "More from your interests"
INTERESTS_DISPLAY_TITLES = {"movie": "More movies you may enjoy", "series": "More series you may enjoy"}
INTERESTS_TITLE_ALIASES = frozenset(title.lower() for title in INTERESTS_DISPLAY_TITLES.values())


class Evidence:
    """Use a single verified library snapshot throughout the local decision."""

    def __init__(self, session):
        self.session = session
        self.records = {}

    def item(self, key):
        if key not in self.records:
            kind, number = key.split("/")
            snap = self.session.snapshot
            loc = snap.locate(lib_media(kind), int(number)) if kind in KINDS else None
            self.records[key] = (None if loc is None or not snap.searchable_at(loc) else
                                 (unit(snap.vector(loc)), snap.record(loc)))
        return self.records[key]


class Catalog:
    """Read verified candidates from the existing provider cache without warming it."""

    def __init__(self, store, session, now, today, stories_path, *, editorial_metadata=False):
        self.evidence = Evidence(session)
        self.items = {}
        self.vectors = {}
        self.keys = {}
        self.neighbors = defaultdict(list)
        self.facets = set()
        self.long_stories = {}
        self.stories = {}
        self.imdb = {}
        self.editorial_facts = {} if editorial_metadata else None
        start = now - HARD_MAX_AGE
        # Read from one SQLite snapshot without touching cache access or expiration state.
        uri = Path(store.path).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.execute("BEGIN")
            verified, origins = {}, {}
            for kind, number, imdb, countries in db.execute(
                "SELECT media_type,tmdb_id,imdb_id,countries FROM identities WHERE status='verified' "
                "AND imdb_id IS NOT NULL AND checked_at>=? AND expires_at>?", (start, now)):
                key = f"{kind}/{number}"
                verified[key] = imdb
                if countries:
                    origins[key] = tuple(filter(None, countries.split(",")))
            for endpoint, body in db.execute("SELECT key,body FROM http_cache WHERE fetched_at>=? ORDER BY key", (start,)):
                self._add(endpoint, body, verified, today.isoformat())
        # Apply the same verified origin fallback to the selector's anime and
        # country checks as to editorial facts, even for list-only movies.
        for key, item in self.items.items():
            if not item.countries and key in origins:
                self.items[key] = replace(item, countries=origins[key])
        if self.editorial_facts is not None:
            self.editorial_facts.update(self.items)
        for kind in KINDS:
            keys = sorted(key for key in self.items if key.startswith(kind + "/") and self.evidence.item(key))
            self.keys[kind] = keys
            self.vectors[kind] = (np.stack([self.evidence.item(key)[0] for key in keys])
                                  if keys else np.empty((0, 0)))
        if stories_path and Path(stories_path).is_file():
            self._load_stories(Path(stories_path))

    def _add(self, endpoint, body, verified, today):
        seed, detail, discover = SEED_LIST.match(endpoint), DETAIL.match(endpoint), DISCOVER.match(endpoint)
        match = seed or detail or discover
        if not match:
            return
        kind = MediaType.parse("series" if match[1] == "tv" else "movie")
        data = json.loads(zlib.decompress(body))
        rows = [data] if detail and not seed else data.get("results", [])
        keys = []
        for row in rows:
            candidate = candidate_from(row, kind)
            if not candidate or candidate.adult or not candidate.year or not candidate.poster_path:
                continue
            key = str(candidate.key)
            if key not in verified or candidate.release_date > today or not candidate.has_artwork:
                continue
            previous = self.items.get(key)
            if detail:
                # Full provider details carry genres as objects. A partial cache
                # entry must not erase evidence needed for hard exclusions.
                genres = tuple(g["id"] for g in row.get("genres") or ()
                               if isinstance(g, dict) and type(g.get("id")) is int)
                candidate = replace(candidate, genre_ids=genres or candidate.genre_ids or
                                    (previous.genre_ids if previous else ()),
                                    countries=candidate.countries or (previous.countries if previous else ()))
            if previous is None or detail:
                self.items[key] = candidate
                self.imdb[key] = verified[key]
            elif not previous.genre_ids and candidate.genre_ids:
                self.items[key] = replace(previous, genre_ids=candidate.genre_ids)
            keys.append(key)
        if seed:
            self.neighbors[(kind.value + "/" + seed[2], seed[3])].extend(keys)
        elif discover:
            self.facets.update(keys)

    def _load_stories(self, path):
        uri = path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            for keys in self.keys.values():
                for key in keys:
                    record = self.evidence.item(key)[1]
                    row = db.execute("SELECT compact, narrative, page FROM stories WHERE qid=?", (record["qid"],)).fetchone()
                    if row:
                        self.stories[key] = (row[0], row[2])
                        if row[1]:
                            self.long_stories[key] = row[1]

    def story(self, key):
        return self.stories.get(key, ("", None))

    def franchise(self, key):
        item = self.evidence.item(key)
        return item[1].get("franchise") if item else None

    def card(self, key, retrieval):
        item = self.items[key]
        return {"key": key, "title": item.title, "year": item.year, "sources": retrieval.provenance(key),
                "affinity": round(retrieval.score[key], 4)}


LABEL = re.compile(r"^(?:An? (?:\d{4} )?(?:[\w-]+ )?(?:film|series|miniseries|television film|short film)\.|"
                   r"[A-Z][\w ]{1,24}:[^.]*\.)\s*")


TRIVIA = re.compile(r"(?i)\b(?:it stars|the (?:film|series) starred|stars [A-Z]|starring|star as|directed by|written by|"
                    r"produced by|screenplay|cinematograph|music|score|composed|soundtrack|released|premiere|box office|"
                    r"grossed|budget|principal photography|filming|nominat|won the|award|distributed|lead roles|"
                    r"festival|debut|designed|art director|broadcast|aired|channel|network|episodes?\b|season|"
                    r"presented by|was shown|version of|remake|uncredited|rotation|produced for|is an? \d{4})")


OPENER = re.compile(r"(?i)^the (?:film|series|show|miniseries|programme|program) is an? ")


CUES = re.compile(r"(?i)\b(?:plot|follows?|story|tells|about|centres|centers|revolves|when|after|discovers?|must|tries|"
                  r"attempts?|struggles?|falls? in love|investigat\w*|murder\w*|young|family|life|journey|escape\w*|"
                  r"revenge|haunt\w*|secret|forced|becomes?|finds?|fight\w*|survive\w*|returns?|meets?)\b")


def unit(v):
    return v / max(float(np.linalg.norm(v)), 1e-8)


def lib_media(kind):
    return "movie" if kind == "movie" else "tv"


SEED_LIST = re.compile(r"/(movie|tv)/(\d+)/(recommendations|similar)\?")


DETAIL = re.compile(r"/(movie|tv)/(\d+)\?")


DISCOVER = re.compile(r"/discover/(movie|tv)\?")


WORD = re.compile(r"[a-z]+(?:'[a-z]+)?")


STOP = frozenset("""
 about after again also amid among and another are around away back because becomes before being both brings
 but can could does during each either ends even every film finally finds first follows for from get gets give
 goes going good had has have having help her here himself herself his how into is its like life live lives
 long look made make makes many may meanwhile meets met might more most much must new next now off old once
 one only other out over own part puts right same school series season see sees seems set she short show since
 some soon start story still such take taken takes tells than that the their them then there these they thing
 think this those three through time television together too tries turns two under until upon very want wants
 was way were what when where which while who whom why will with within without works would year years you
 your young director directed release released episode actor actress premiered productions characters based
 american british japanese korean french german english chinese indian canadian australian spanish italian
 drama comedy action horror thriller romance historical animated animation fantasy fiction mystery films better
 cast stars title protagonist later eventually following upon second has been however reveals receives herself
 himself suddenly initially especially instead including following beginning both away whatever several
 japanese japan adaptation novel manga comic comics television light streaming animated episode media production
 announces officially franchise including featuring called mentioned characters original view different known version
 accepts actor company becomes members friend friends wanted reveals making having returns decides accepts attempts
 arrives explains becomes leaves realizes discovers framed learns believed tells tries begins manages follows
""".split())


def interleave(lists):
    """Preserve the head of each independent lane rather than truncating a global centroid."""
    seen = set()
    for tier in zip_longest(*lists):
        for key in tier:
            if key is not None and key not in seen:
                seen.add(key)
                yield key


@dataclass
class Retrieval:
    sources: dict
    score: dict
    fused: list
    direct: list
    eligible: int

    def provenance(self, key):
        return [name for name, ids in self.sources.items() if key in ids]


def retrieve(catalog, signals, kind):
    """Compare one centroid, parallel interests, bridges, provider edges and contextual discovery."""
    m = MediaType.parse(kind)
    evidence = catalog.evidence
    hidden = signals.watched | signals.excluded | (signals.completed or frozenset())
    keys = catalog.keys[kind]
    keep = [i for i, key in enumerate(keys)
            if catalog.items[key].key not in hidden and catalog.items[key].original_language not in signals.avoid_languages
            and not (set(catalog.items[key].genre_ids) & signals.avoided_genres(m))]
    keys = [keys[i] for i in keep]
    if not keys:
        return Retrieval({}, {}, [], [], 0)
    matrix = catalog.vectors[kind][keep]
    item_by_key = catalog.items
    anchor_seeds = [seed for seed in signals.seeds if evidence.item(str(seed.key))]
    anchors = {str(seed.key): evidence.item(str(seed.key))[0] for seed in anchor_seeds}
    own = [seed for seed in anchor_seeds if seed.key.media_type == m]
    seed_list = own or anchor_seeds
    genre_preference = signals.genre_affinity
    metadata = {}
    for key in keys:
        c = item_by_key[key]
        medium = medium_of(m, c.genre_ids, c.original_language, c.countries)
        genre = max((genre_preference.get((m, g), 0) for g in c.genre_ids), default=0)
        language = signals.language_for(medium, c.original_language) or 0
        era = signals.decade_for(medium, c.year // 10 * 10) or 0
        consensus = (c.vote_average * c.vote_count + 6.5 * 100) / (c.vote_count + 100)
        metadata[key] = (0.031 * genre + 0.044 * language + 0.015 * era +
                         0.012 * (consensus - 6.5) + 0.006 * min(4, math.log1p(c.popularity)))
    if not seed_list or signals.avoid_keywords:
        return Retrieval({}, {}, [], [], len(keys))
    long = unit(sum(seed.weight * anchors[str(seed.key)] for seed in seed_list))
    recent = sorted((s for s in signals.recent if str(s.key) in anchors and s.key.media_type == m),
                    key=lambda s: (-s.weight, str(s.key)))[:3]
    recent_vector = unit(sum(s.weight * anchors[str(s.key)] for s in recent)) if recent else long
    clusters = [c.centroid for c in interests(signals, evidence.session) if m in c.media()][:4]
    solo = [anchors[str(seed.key)] for seed in seed_list[:4]]
    lanes = [*clusters, *solo, recent_vector]
    bridges = [(a, b) for a, b in combinations(clusters or solo, 2) if 0.45 < float(a @ b) < 0.85][:4]
    lanes_sim = matrix @ np.stack(lanes).T
    long_sim = matrix @ long
    best = lanes_sim.max(axis=1)
    scores = {key: float(0.77 * best[i] + 0.23 * long_sim[i] + metadata[key])
              for i, key in enumerate(keys)}
    def top(values, size=200):
        return [keys[i] for i in np.argsort(-values, kind="stable")[:size]]

    allowed = set(keys)
    neighbors = lambda seed: list(interleave([catalog.neighbors[str(seed.key), name]
                                             for name in ("recommendations", "similar")]))
    provider_lanes = [neighbors(seed) for seed in own[:5]]
    provider = list(interleave(provider_lanes))
    anchors2 = [key for key in provider if key in allowed][:24]
    graph = list(interleave([catalog.neighbors[key, "recommendations"][:16] for key in anchors2]))
    facet = sorted(allowed & catalog.facets, key=lambda k: (-scores[k], k))
    sources = {
        "centroid": top(long_sim),
        "interests": list(interleave([top(lanes_sim[:, i], 75) for i in range(len(lanes))])),
        "bridge": list(interleave([top(np.minimum(matrix @ a, matrix @ b), 85) for a, b in bridges])),
        "provider": [k for k in provider if k in allowed],
        "two_hop": [k for k in graph if k in allowed],
        "discover": facet[:200],
    }
    # Adapt MovieMatch's interleaving and Watchly's staged expansion. Retain diverse lane heads, then use local affinity.
    direct = list(interleave([sources[n] for n in ("provider", "interests", "discover", "centroid", "two_hop", "bridge")]))
    fused = list(interleave([sources[n][:12] for n in ("interests", "provider", "bridge", "discover", "two_hop")]))
    remaining = sorted(set(direct) - set(fused), key=lambda k: (-scores[k] - 0.012 * sum(
        k in source[:75] for source in sources.values()), k))
    return Retrieval(sources, scores, fused + remaining, direct, len(keys))


def story_terms(text):
    singles, pairs = set(), set()
    for sentence in re.split(r"[.!?;:]", text):
        words = WORD.findall(sentence.lower())
        singles.update(w for w in words if len(w) > 5 and w not in STOP and not w.endswith(("edly", "ally", "tions")))
        pairs.update(" ".join((a, b)) for a, b in zip(words, words[1:])
                     if min(len(a), len(b)) >= 4 and a not in STOP and b not in STOP
                     and not a.endswith("ly") and not b.endswith("ly"))
    return singles, pairs


@dataclass(frozen=True)
class Theme:
    label: str
    terms: tuple
    keys: tuple
    core: tuple


def discover_themes(catalog, keys):
    """Discover shared narrative terms from licensed stories, retaining overlapping memberships."""
    positions = defaultdict(set)
    for key in keys:
        singles, pairs = story_terms(catalog.long_stories.get(key) or catalog.story(key)[0])
        for phrase in singles | pairs:
            positions[phrase].add(key)
    n = len(keys)
    terms = {term: matches for term, matches in positions.items()
             if 4 <= len(matches) <= max(4, int(n * .34))}
    proposed = []
    ranked = sorted(terms, key=lambda term: (-len(terms[term]) * (1.25 if " " in term else 1), term))[:85]
    vectors = np.stack([catalog.evidence.item(key)[0] for key in keys])
    index = {key: n for n, key in enumerate(keys)}
    for term in ranked:
        matches = terms[term]
        if " " in term:
            exact = tuple(sorted(matches))
            proposed.append(Theme(term.title(), (term,), exact, exact))
            continue
        if len(matches) >= 9 and term.endswith(("ion", "ment", "ity", "ade", "ance", "ors", "ers", "ing")):
            # Single terms are weaker evidence. Keep the most central records and mark the label as a broad subject.
            core = sorted(matches)
            neighborhood = unit(vectors[[index[k] for k in core]].mean(axis=0))
            cohesion = {k: float(vectors[index[k]] @ neighborhood) for k in core}
            floor = max(0.61, float(np.quantile(list(cohesion.values()), 0.24)))
            main = tuple(k for k in core if cohesion[k] >= floor)
            proposed.append(Theme(f"Stories of {term}", (term,), main, main))
        # Intersections of recurring plot features are separate options from either broad topic.
        links = []
        for other in ranked:
            if " " in other or other <= term or term[:5] == other[:5]:
                continue
            common = matches & terms[other]
            if len(common) < 5:
                continue
            lift = len(common) * n / (len(matches) * len(terms[other]))
            if lift >= 1.5:
                links.append((len(common) * math.log(lift), other, common))
        for _, other, common in sorted(links, key=lambda option: (-option[0], option[1]))[:3]:
            exact = tuple(sorted(common))
            # Some tails express the same plot relationship in different words. Expansion requires
            # at least one term and closeness to the exact cohort rather than closeness to the persona.
            center = unit(vectors[[index[k] for k in exact]].mean(axis=0))
            closeness = vectors @ center
            floor = max(float(np.quantile(closeness, 0.83)), 0.64)
            extended = tuple(k for k in sorted((matches | terms[other]) - common) if closeness[index[k]] >= floor)
            proposed.append(Theme(f"{term.capitalize()} and {other}", (term, other), exact + extended, exact))
    return proposed


OBJECTIVE = frozenset({"actor", "director", "person", "network", "studio", "collection", "franchise",
                       "more_like", "more_like_these", "trending", "upcoming", "top_picks"})


def item_keys(page, width=None):
    return {item["key"] for row in page for item in row["items"][:width]}


def region(catalog, key):
    candidate = catalog.items.get(key)
    if not candidate:
        return ""
    return candidate.countries[0] if candidate.countries else candidate.original_language


def work_key(catalog, key):
    title = catalog.items[key].title if key in catalog.items else None
    return (catalog.imdb.get(key, key.removeprefix("external/")), re.sub(r"\W+", "", title.casefold()) if title else key)


def allocate_cards(catalog, retrieval, keys, occupied, target, personal_floor):
    used = set(occupied)
    works = {work_key(catalog, key)[1] for key in used}
    identities = {work_key(catalog, key)[0] for key in used}
    franchises = Counter(filter(None, (catalog.franchise(key) for key in used)))
    chosen = []
    for key in keys:
        identity, work = work_key(catalog, key)
        franchise = catalog.franchise(key)
        if key in used or identity in identities or work in works or (franchise and franchises[franchise] >= 2):
            continue
        if retrieval.score[key] < personal_floor:
            continue
        chosen.append(key)
        identities.add(identity)
        works.add(work)
        if franchise:
            franchises[franchise] += 1
        if len(chosen) >= target:
            break
    return chosen


def ordered(retrieval, keys, memory, *, direct=False):
    def score(entry):
        rank, key = entry
        base = retrieval.score[key] + (0.08 / (1 + rank / 16) if direct else 0)
        penalty = 0.060 * memory.get(key, 0)
        # Keep recommendations whose affinity substantially outweighs the recent exposure penalty.
        return -(base - penalty), rank
    return [k for _, k in sorted(enumerate(keys), key=score)]


def indexes(page):
    # Only the known, unconstrained automatic entries in this Recommended fixture are experiment slots.
    return {kind: next((n for n in reversed(range(len(page))) if page[n]["media"] == kind
                        and page[n].get("eligible", False)), None)
            for kind in KINDS}


def memory(history):
    seen = {}
    for age, page in enumerate(reversed(history[-2:])):
        for key in item_keys(page):
            seen.setdefault(key, 0.7 ** age)
        for key in item_keys(page, 5):
            seen[key] = max(seen.get(key, 0), 1.4 * 0.7 ** age)
    return seen


def counts_in_medium(catalog, signals, kind):
    # A single film seed in a TV-first profile supplies exploratory evidence only.
    return len({catalog.franchise(str(seed.key)) or str(seed.key) for seed in signals.seeds
                if seed.key.media_type.value == kind and catalog.evidence.item(str(seed.key))})


def supply(catalog, signals, retrieved, kind, page, target, standard_history):
    result = {"tier": 0, "confidence": counts_in_medium(catalog, signals, kind), "keys": []}
    slot = indexes(page)[kind]
    if slot is None or result["confidence"] < 2 or not retrieved.fused:
        return result
    sources = retrieved.sources
    # Give each strong source a head reservation. Provider neighbor edges stay a small independent lane.
    head = list(interleave([sources["discover"][:45], sources["interests"][:36],
                            sources["centroid"][:25], sources["provider"][:14]]))
    used = set(head)
    ladder = head + [k for k in interleave([sources["discover"], sources["interests"], sources["centroid"],
                                            sources["provider"], sources["bridge"]]) if k not in used]
    standard_used = item_keys([row for n, row in enumerate(page) if n != slot])
    ranked = ordered(retrieved, ladder[:200], memory(standard_history), direct=True)
    floor = float(np.quantile([retrieved.score[k] for k in ranked], 0.25)) - 0.05
    qualified = allocate_cards(catalog, retrieved, ranked[:120], standard_used, 120, floor)
    tier = 200 if len(qualified) < 2 * target else 120
    if tier == 200:
        qualified = allocate_cards(catalog, retrieved, ranked, standard_used, 200, floor)
    return result | {"tier": tier, "keys": qualified}


# Exact story phrases only. Each modifier has a small set of plausible narrative heads.
# A pair of arbitrary adjacent words ("find themselves") does not constitute a premise.
_HEADS = {
    "settings": ("space lunar orbital haunted remote isolated abandoned underground underwater secret",
                 "station base colony village island locations laboratory facility"),
    "people": ("private amateur paranormal undercover retired corrupt serial rival",
               "investigator detective agent killer lawyer scientist"),
    "stakes": ("bank prison diamond museum casino train armed daring military rescue space suicide",
               "robbery heist escape mission expedition operation"),
    "conflict": ("political corporate criminal government international organized military alien",
                 "corruption conspiracy crime invasion scandal"),
    "bonds": ("forbidden secret childhood unexpected unlikely bitter sibling",
              "romance friendship rivalry relationship"),
    "ideas": ("artificial virtual parallel alternate", "intelligence reality universe world"),
}
_PHRASES = {(a, b) for left, right in _HEADS.values() for a in left.split() for b in right.split()}
_PLURAL = {"robbery": "robberies", "rivalry": "rivalries", "reality": "realities",
           "friendship": "friendships", "conspiracy": "conspiracies", "colony": "colonies",
           "facility": "facilities", "laboratory": "laboratories"}
MOTIF_STOP = frozenset("centers become becomes daughter mother father police family officer department killed young "
                       "finds following series discovers journey people killing stranger money house place episodes "
                       "against themselves himself herself each other find during between while about".split())
_FRAGMENTS = {"united states", "york city", "literary work", "ocean avenue"}


def _phrase_name(term):
    a, b = term.split()
    if a in MOTIF_STOP or b in MOTIF_STOP or term in _FRAGMENTS:
        return None
    if b == "revenge" and a in {"seek", "seeks", "seeking", "exact", "exacts", "exacting"}:
        return "Revenge"
    for head in (b, b.removesuffix("s")):
        if (a, head) in _PHRASES:
            if head not in ("corruption", "crime", "intelligence", "locations"):
                head = _PLURAL.get(head, head + "s")
            return f"{a} {head}".title()
    # Keep the previous exact-phrase fallback, e.g. sports teams and specific institutions.
    return term.title()


def story_collections(catalog, keys, size):
    """Pool only literal phrase variants, preserving the order of the verified candidate list."""
    cohorts = defaultdict(dict)
    counts = Counter()
    phrases = {}
    for key in keys:
        text = catalog.long_stories.get(key) or catalog.story(key)[0]
        singles, pairs = story_terms(text)
        counts.update(singles | pairs)
        phrases[key] = pairs
    # Same phrase supply and shortlisting as discover_themes. Unused centroids and pairwise
    # intersections cannot support these names and need no vector pass.
    cap = max(4, int(len(keys) * .34))
    supply = (term for term, n in counts.items() if 4 <= n <= cap)
    ranked = set(sorted(supply, key=lambda term: (-counts[term] * (1.25 if " " in term else 1), term))[:85])
    for key, pairs in phrases.items():
        for phrase in pairs & ranked:
            label = _phrase_name(phrase)
            if label:
                cohorts[label][key] = None
    for label, members in cohorts.items():
        if max(5, min(size, 8)) <= len(members) <= cap:
            yield {"title": label, "keys": list(members), "by": "local-motif", "weight": 0.22}


def local_options(catalog, keys, size):
    direct = {"title": INTERESTS_TITLE, "keys": keys, "by": "local-direct", "weight": 0.13}
    motifs = story_collections(catalog, keys, size) if len(keys) >= 5 else []
    return [direct, *sorted(motifs, key=lambda x: (-len(x["keys"]), x["title"]))[:2]] if keys else []


def repeats(page, history, width):
    previous = item_keys([r for p in history[-2:] for r in p])
    keys = [i["key"] for shelf in page for i in shelf["items"][:width]]
    return sum(k in previous for k in keys) / max(1, len(keys))


def recycled_offer(base, selected, history):
    """A new heading or a shuffled tail does not make a recent collection new.

    Leave the incumbent eligible. A repeat can rescue an empty or much thinner row.
    Use only the owner's requested horizon, bounded by the existing archive.
    """
    depth = min(6, base.get("repetition", 0))
    if not depth or len(selected) < 5 or base["found"] < max(5, len(selected) * .8):
        return False
    keys = [i["key"] for i in selected]
    for page in history[-depth:]:
        for row in page:
            if row["media"] != base["media"]:
                continue
            prior = [i["key"] for i in row["items"]]
            if keys[:5] == prior[:5] or set(keys) == set(prior):
                return True
    return False


def compose(standard, options, cards, historical, standard_history, franchise, work, limits):
    """A shared allocator for local and model proposals. It can decline every replacement."""
    slots = indexes(standard)
    baseline_head = repeats(standard, standard_history, 5)
    baseline_full = repeats(standard, standard_history, None)
    previous = memory(historical)
    best, score = standard, 0.0
    for choices in product(*([None, *options.get(kind, ())] for kind in KINDS)):
        active = {slots[kind] for kind, opt in zip(KINDS, choices) if opt is not None and slots[kind] is not None}
        if not active:
            continue
        protected = [row for n, row in enumerate(standard) if n not in active]
        taken = item_keys(protected)
        ids = {work(k)[0] for k in taken}
        names = {work(k)[1] for k in taken}
        franchises = Counter(filter(None, (franchise(k) for k in taken)))
        shelf_names = {_title(row["title"]) for row in protected if row["title"]}
        shelf_names.update(_title(row["title"]) for p in historical[-2:] for row in p
                           if row.get("editorial_by") not in (None, "local-direct"))
        before = Counter(limits(k) for k in item_keys(standard, 5) if limits(k))
        proposed = list(standard)
        benefit = 0.0
        for kind, option in zip(KINDS, choices):
            if option is None:
                continue
            idx = slots[kind]
            if idx is None or _title(option["title"]) in shelf_names:
                break
            base = standard[idx]
            allowed = [k for k in option["keys"] if k in cards]
            if option["by"] == "local-direct":
                order = allowed
            else:
                order = sorted(allowed, key=lambda k: (previous.get(k, 0) * 0.05 - cards[k]["affinity"], k))
            selected = []
            for key in order:
                ident, name = work(key)
                group = franchise(key)
                if key in taken or ident in ids or name in names or (group and franchises[group] >= 2):
                    continue
                selected.append(cards[key])
                taken.add(key)
                ids.add(ident)
                names.add(name)
                if group:
                    franchises[group] += 1
                if len(selected) == base["target"]:
                    break
            if len(selected) < min(base["target"], max(5, base["found"], base.get("minimum", 0))):
                break
            if recycled_offer(base, selected, historical):
                break
            title = INTERESTS_DISPLAY_TITLES[kind] if option["by"] == "local-direct" else option["title"]
            shelf_names.add(_title(title))
            proposed[idx] = base | {"title": title, "recipe": "editorial-preview", "found": len(selected),
                                    "items": selected, "editorial_by": option["by"],
                                    "connection": option.get("connection"), "proofs": option.get("proofs")}
            benefit += option["weight"] + 0.05 * (len(selected) - base["found"]) / base["target"]
        else:
            after = Counter(limits(k) for k in item_keys(proposed, 5) if limits(k))
            bad_regions = any(n > max(20, before[key]) for key, n in after.items())
            if bad_regions or repeats(proposed, historical, 5) > baseline_head + 1e-12:
                continue
            if repeats(proposed, historical, None) > baseline_full + 1e-12:
                continue
            if benefit > score:
                best, score = proposed, benefit
    return best


def _title(text):
    from .shelf_names import idea
    # Legacy story titles in history may still carry the old display suffix.
    title = " ".join(re.findall(r"\w+", (text or "").lower().replace("· series", "")))
    # The old title and both display labels still represent one interest-based shelf.
    return INTERESTS_TITLE.lower() if title in INTERESTS_TITLE_ALIASES else idea(title)


def protected_head(page):
    optional = set(indexes(page).values())
    return item_keys([row for i, row in enumerate(page) if i not in optional], 5)


def defer_overlaps(option, cards, size, next_head, recent):
    """Defer imminent protected-head overlaps only when a near-equivalent card is available."""
    keys = option["keys"]
    if option["by"] != "local-direct" or len(keys) <= size or not next_head:
        return option
    kept, spare = list(keys[:size]), list(keys[size:size+9])
    moved = []
    for position, key in enumerate(kept):
        if position < 2 or len(moved) == 5:
            continue
        if key not in next_head:
            continue
        # A less relevant alternative must be close, especially for the visible head.
        tolerance = 0.012 if position < 5 else 0.025
        alternative = next((other for other in spare if other not in next_head and other not in recent
                            and cards[other]["affinity"] >= cards[key]["affinity"]-tolerance), None)
        if alternative:
            kept[position] = alternative
            spare.remove(alternative)
            moved.append(key)
    available = set(kept)
    return option | {"keys": kept + [key for key in keys if key not in available]}


def choose(standard, options, cards, catalog, standard_history, history, *, policy, next_standard=None):
    if policy == "standard" or not any(options.values()):
        return standard
    if policy == "balanced" and next_standard:
        upcoming = protected_head(next_standard)
        recent = set().union(*(item_keys(page) for page in history[-2:]))
        options = {kind: [defer_overlaps(o, cards, standard[n]["target"], upcoming, recent) for o in options[kind]]
                   if n is not None else [] for kind, n in indexes(standard).items()}
    comparison = history if policy == "same-history" else standard_history
    return compose(standard, options, cards, history, comparison, catalog.franchise, lambda k: work_key(catalog, k),
                   lambda k: region(catalog, k))
