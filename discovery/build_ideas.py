"""Private page comparison. Derive ideas from the current pool of verified works.

These are proposals only. The ordinary slot checks, page reservations, scoring
and ordering run again every time a position on the page is considered.
"""
from collections import defaultdict

from . import coherence, cross_format, media_mix, replacements, story_collections, story_themes, vocab
from .choice_model import GENRES
from .model import MediaType
from .shelf_catalog import _record
from .signals import medium_of


# Literal library classifications, with an independent provider genre. In
# particular the TV provider's single Sci-Fi & Fantasy tag proves neither half.
_FOCUS = {
    (37, "Spaghetti Westerns"): ("spaghetti western",),
    (37, "Revisionist Westerns"): ("revisionist western",),
    (99, "Music Documentaries"): ("concert film", "music documentary film", "rockumentary"),
    (99, "Nature Documentaries"): ("nature documentary", "wildlife documentary"),
    (99, "True Crime Documentaries"): ("true crime", "true crime documentary"),
    (99, "Sports Documentaries"): ("sports documentary", "sports documentary film"),
    (10402, "Concert Films"): ("concert film",),
    (10749, "Period Romances"): ("historical film", "historical drama", "period drama film"),
    (10749, "Romantic Dramas"): ("romantic drama", "romantic drama film", "romantic drama television series"),
    (10749, "Romantic Musicals"): ("musical film", "musical comedy"),
    (16, "Slice-of-Life Anime"): ("slice of life anime and manga", "iyashikei"),
    (16, "Sports Anime"): ("sports anime and manga", "spokon"),
    (16, "Anime Romances"): ("romance anime and manga", "romantic comedy anime and manga"),
    (16, "Anime With a Supernatural Twist"): ("supernatural anime and manga",),
    (16, "Anime Comedies"): ("comedy anime and manga", "romantic comedy anime and manga"),
    (16, "Action Anime"): ("action anime and manga",),
    (16, "Magical Girl Anime"): ("magical girl anime and manga",),
    (16, "Psychological Anime"): ("psychological anime and manga",),
    (16, "Horror Anime"): ("horror anime and manga",),
    (10765, "Urban Fantasy"): ("urban fantasy",),
    (10765, "Dark Fantasy Series"): ("dark fantasy",),
    (14, "Dark Fantasy Movies"): ("dark fantasy", "dark fantasy film"),
    (878, "Arthouse Sci-Fi"): ("arthouse science fiction film",),
    (878, "Military Science Fiction"): ("military science fiction",),
    (878, "Sci-Fi Horror"): ("science fiction horror film",),
    (28, "Martial Arts Movies"): ("martial arts film", "kung fu film", "wuxia"),
    (28, "Samurai Movies"): ("samurai cinema", "chanbara"),
    (27, "Gothic Horror"): ("gothic horror film", "gothic film", "gothic horror"),
    (27, "Found Footage Horror"): ("found footage film", "found footage horror film"),
    (53, "Techno-Thrillers"): ("techno-thriller",),
    (36, "Historical Dramas"): ("historical drama", "historical drama film", "period drama film"),
    (18, "Psychological Dramas"): ("psychological drama film", "psychological drama"),
    (18, "Political Dramas"): ("political drama", "political drama film"),
    (18, "Independent Dramas"): ("independent film",),
    (18, "Korean Period Dramas"): ("sageuk",),
    (35, "Workplace Comedies"): ("workplace comedy", "workplace sitcom"),
    (35, "Animated Sitcoms"): ("animated sitcom",),
    (35, "Road Trip Comedies"): ("road movie", "road trip"),
    (35, "Comedies About Growing Up"): (
        "teen film", "coming-of-age film", "coming-of-age television program", "teen drama television",
        "teen television series", "youth series", "coming-of-age anime and manga", "teen sitcom",
        "college life television program", "high school student", "teenager"),
    (35, "Comedy With a Dark Side"): (
        "black comedy", "black comedy film", "black comedy television series", "comedy horror", "comedy horror film"),
    (35, "Satire and Parody"): (
        "satire", "satirical film", "political satire", "satirical television series", "parody", "parody film"),
    (35, "Buddy Comedies"): ("buddy film", "buddy comedy film", "female buddy film", "buddy cop film"),
    (35, "Musical Comedies"): ("musical comedy", "musical film"),
    (35, "Comedies About Heists"): ("heist film",),
    (35, "Sci-Fi Comedies"): (
        "science fiction television series", "science fiction comedy", "science fiction film"),
    (35, "Zombie Comedies"): ("zombie comedy", "zombie film"),
    (35, "Comedies With a Touch of Fantasy"): (
        "fantasy television series", "fantasy television program", "fantasy film", "fantasy anime and manga"),
    (35, "Comedies About Love and Dating"): (
        "romantic comedy", "romantic comedy film", "romantic comedy television series",
        "romantic comedy television program", "romance television series"),
    (18, "Biographical Dramas"): ("biographical film", "biographical television series", "biographical drama film"),
    (36, "History Through Real Lives"): ("biographical film", "biographical drama film"),
    (36, "Historical Epics"): ("epic film", "historical epic film"),
    (18, "Legal Dramas"): ("legal drama", "courtroom drama", "trial film"),
    (18, "Medical Dramas"): ("medical drama",),
    (18, "Period Dramas"): ("historical drama", "period drama film", "historical drama film",
                            "historical television series", "sageuk"),
    (18, "Sports Dramas"): ("sport film", "sports drama", "sports anime and manga"),
    (18, "TV Thrillers"): ("thriller television series",),
    (18, "Action Dramas"): ("action television series", "action-adventure television series"),
    (80, "Crime and the Courts"): ("legal drama", "courtroom drama", "trial film", "legal thriller"),
    (80, "Crime and Espionage"): ("espionage television series", "spy film", "espionage film"),
    (80, "Crime Suspense Series"): ("thriller television series", "thriller"),
    (27, "Monster Movies"): ("monster film", "kaiju", "kaiju film"),
    (27, "Slasher Movies"): ("slasher film",),
    (27, "Independent Horror"): ("independent film",),
    (27, "Body Horror and Splatter Films"): ("body horror", "splatter film"),
    (878, "Science Fiction in Space"): ("space opera", "space exploration", "interstellar travel", "space travel"),
    (10765, "Science Fiction Series"): ("science fiction television series", "science fiction anime and manga"),
    (10765, "Fantasy Series"): ("fantasy television series", "fantasy television program", "fantasy anime and manga"),
    (10765, "Supernatural Series"): ("supernatural television series", "supernatural anime and manga",
                                     "paranormal television program", "vampire television program",
                                     "werewolf television program"),
    (10765, "Alternate History Series"): ("alternate history television series",),
    (16, "Mecha Anime"): ("mecha",),
    (16, "School Life in Anime"): ("school anime and manga",),
    (16, "Anime Adventures"): ("adventure anime and manga",),
    (16, "Anime Mysteries"): ("mystery anime and manga",),
    (16, "Anime Thrillers"): ("thriller anime and manga",),
    (16, "Fantasy Anime"): ("fantasy anime and manga",),
    (16, "Science Fiction Anime"): ("science fiction anime and manga",),
    (10751, "Growing Up in Family Films"): ("coming-of-age film", "teen film"),
    (10751, "Family Fairy Tales"): ("cinematic fairy tale",),
    (16, "Anime About Growing Up"): ("coming-of-age anime and manga",),
    (16, "Historical Anime"): ("historical anime and manga",),
    (16, "Dystopian Anime"): ("dystopian anime and manga",),
    (16, "Anime After the Apocalypse"): ("post-apocalyptic anime and manga",),
    (16, "Anime Dramas"): ("drama anime and manga",),
    (16, "Romantic Comedy Anime"): ("romantic comedy anime and manga",),
    (18, "Ensemble Dramas"): ("ensemble film", "ensemble cast film", "ensemble drama"),
    (18, "Teen Dramas"): ("teen drama", "teen drama television", "teen television series", "teen film"),
    (18, "Anthology Dramas"): ("anthology series", "anthology film", "anthology television series"),
    (18, "Melodramas"): ("melodrama", "melodrama film", "melodrama television series"),
    (18, "Family Sagas"): ("family saga", "family saga film"),
    (35, "Screwball Comedies"): ("screwball comedy", "screwball comedy film"),
    (35, "Slapstick Comedies"): ("slapstick", "slapstick film", "slapstick comedy"),
    (35, "Mockumentary Comedies"): ("mockumentary", "mockumentary film", "mockumentary television series"),
    (10749, "Romantic Fantasies"): ("romantic fantasy", "romantic fantasy film", "fantasy romance film"),
    (10402, "Rock Musicals"): ("rock musical", "rock musical film", "rock opera"),
    (99, "Documentary Portraits"): ("biographical documentary", "biographical film", "biographical documentary film"),
    (99, "Documentaries About Film"): ("filmmaking", "film industry", "cinema", "film director"),
    (878, "Sci-Fi Adventures in Time"): ("time travel", "time travel film", "time loop"),
    (878, "Space Operas"): ("space opera", "space opera film"),
    (878, "Dystopian Sci-Fi"): ("dystopian film", "dystopia", "dystopian fiction"),
    (27, "Folk Horror"): ("folk horror film", "folk horror"),
    (27, "Horror Anthologies"): ("anthology series", "anthology film", "horror anthology film"),
    (80, "Prison Dramas"): ("prison film", "prison drama", "prison television series"),
}
_BY_FACT = defaultdict(list)
for _topic, _terms in _FOCUS.items():
    for _term in _terms:
        _BY_FACT[_term].append(_topic)

_BY_STORY = {
    "Death investigations": (9648, "Investigating a Death"),
    "Space travel": (878, "Science Fiction in Space"),
    "Extraterrestrials": (878, "Science Fiction About Aliens"),
    "Alternate realities": (878, "Parallel Worlds"),
    "Medical drama": (18, "Medical Dramas"),
    "Sports": (18, "Sports Dramas"),
}
_PAIRS = {
    MediaType.MOVIE: {
        (36, 10752): "War and History", (36, 53): "Historical Thrillers", (36, 28): "Historical Action Movies",
        (16, 878): "Animated Science Fiction", (16, 14): "Animated Fantasy", (16, 35): "Animated Comedies",
        (16, 18): "Animated Dramas", (10751, 35): "Family Comedies", (10751, 878): "Family Sci-Fi",
        (10751, 14): "Family Fantasy Movies", (27, 14): "Fantasy Horror", (27, 28): "Action Horror",
    },
    MediaType.SERIES: {
        (16, 9648): "Animated Mysteries", (16, 18): "Animated Dramas",
        (16, 10759): "Animated Action & Adventure", (10759, 9648): "Action & Adventure Mysteries",
    },
}
_ADAPTATIONS = {35: "Comedy", 9648: "Mystery", 27: "Horror", 878: "Sci-Fi"}


def _context(work):
    i = work.item
    return (medium_of(i.key.media_type, i.genre_ids, i.original_language, i.countries),
            bool(coherence.KIDS.intersection(i.genre_ids)))


def _topics(work):
    """Use only controlled terms from the matched record or an extracted story cue."""
    genres = set(work.item.genre_ids)
    for term in sorted(work.facts & _BY_FACT.keys()):
        for genre, title in _BY_FACT[term]:
            if genre not in genres or (genre == 16 and not media_mix.candidate_is_anime(work.item)):
                continue
            if title.endswith("Series") and work.item.key.media_type is not MediaType.SERIES:
                continue
            if title.endswith(("Films", "Movies")) and work.item.key.media_type is not MediaType.MOVIE:
                continue
            if title == "Comedies With a Touch of Fantasy" and not genres & {14, 10765}:
                continue
            if title == "Sci-Fi Comedies" and not genres & {878, 10765}:
                continue
            if title == "Comedies About Heists" and 80 not in genres:
                continue
            if title == "Zombie Comedies" and 27 not in genres:
                continue
            if title == "Comedies About Love and Dating" and (
                    work.item.key.media_type is MediaType.MOVIE and 10749 not in genres
                    or not genres.isdisjoint({80, 27}) or "horror television series" in work.facts):
                continue
            if title == "Period Dramas" and "alternate history television series" in work.facts:
                continue
            if title == "Korean Period Dramas" and work.item.original_language != "ko":
                continue
            if title == "Sci-Fi Horror" and 27 not in genres:
                continue
            if title == "Animated Sitcoms" and 16 not in genres:
                continue
            if title == "Prison Dramas" and 18 not in genres:
                continue
            yield genre, title, f"Catalog classification · {term}"
    for cue in sorted(work.direct & _BY_STORY.keys()):
        genre, title = _BY_STORY[cue]
        if genre in genres:
            yield genre, title, f"Story summary · {cue}"


def _suitable(work, supporters, purpose):
    """Check sensitive crossovers against a watch in the same viewing context."""
    if cross_format._explicit(work):
        return False
    genres = set(work.item.genre_ids)
    if genres & coherence.KIDS and (genres & {27, 53, 80, 10752, 10768} or
            any(f.startswith(("black comedy", "raunchy", "horror")) for f in work.facts)):
        return False
    if purpose == 35 and "police procedural" in work.facts:
        return False
    if purpose == 35 and genres & {80, 9648, 10765} and work.item.genre_ids[0] != 35:
        if not any("comedy" in f or f == "sitcom" for f in work.facts):
            return False
    sensitive = genres & {27, 53, 80, 99, 10752, 10768}
    return any(sensitive <= watched for watched in supporters)


def _adaptation(pool, work):
    """A checked source can be another screen work. Never assume a book."""
    item = work.item
    record, _ = _record(pool.catalog.snapshot, item.key, item.year, work.identity.imdb_id)
    facts = record.get("facts") or {}
    source = facts.get("based_on") or ()
    return (isinstance(source, (list, tuple)) and len(source) == 1 and isinstance(source[0], str)
            and bool(source[0].strip()) and not facts.get("series") and not facts.get("franchise"))


def _crossovers(pool, supporters, premise):
    """Combine several smaller, demonstrated interests into one full shelf.

    Each secondary genre has a single distinct witness. The existing final
    links check then requires both kinds of variety even after exclusions,
    franchise pruning, ordering and truncation.
    """
    if pool.family or pool.audiences:
        return
    names = vocab.genre_names(pool.kind)
    topics = names.keys() - {16, 18, 99, 10751, 10762} - vocab.noise_genres(pool.kind)
    for (context, primary), support in sorted(supporters.items()):
        if (primary not in topics or context[1] or len(support) < 4
                or 3 * len(support) < 2 * len(pool.anchors)
                or pool.comedy and primary != 35):
            continue
        branches = defaultdict(list)
        for key, genres in support.items():
            for secondary in (genres & topics) - {primary}:
                branches[secondary].append(key)
        if len(branches) < 2 or len(set().union(*branches.values())) < 3:
            continue
        witnesses = {}
        for genre in sorted(branches, key=lambda g: (len(branches[g]), g)):
            candidates = set(branches[genre]) - set(witnesses.values())
            if candidates:
                witnesses[genre] = min(candidates, key=lambda k: (len(support[k]), k))
        if len(witnesses) < 2:
            continue
        links, members = {}, {}
        for key, work in pool.items.items():
            item = work.item
            if (key in pool.anchors or primary not in item.genre_ids or _context(work) != context
                    or item.vote_count < 50 or item.vote_average < 6.6):
                continue
            for secondary in item.genre_ids:
                if secondary not in witnesses:
                    continue
                witness = witnesses[secondary]
                if not _suitable(work, (support[witness],), 35 if secondary == 35 else primary):
                    continue
                members[key] = f"{names[primary]} · {names[secondary]} · A pairing in your viewing history"
                links[key] = witness
                break
        if len(members) >= 5 and len(set(links.values())) >= 2:
            yield premise(f"{vocab.genre_adj(pool.kind, primary)} Meets Other Genres",
                          (f"genre:{primary}", "focus:genre crossovers"),
                          "Each title combines two genres you have watched together.",
                          .23, members, links=links)


def _build(pool, premise):
    # Pool.anchors has already removed weak engagement, contrary ratings and
    # repeat franchises. Require watched, checked works for this additional pass.
    watched = pool.signals.watched | (pool.signals.completed or frozenset())
    anchors = pool.anchors.keys() & pool.items.keys() & watched
    if not pool.use_tracker or len(anchors) < 2:
        return
    adaptations = set()
    if pool.catalog.snapshot is not None:
        for key in anchors:
            work = pool.items[key]
            genres = _ADAPTATIONS.keys() & pool.anchors[key][0]
            if genres and _adaptation(pool, work):
                adaptations.add(key)
    adapted = {genre for genre in _ADAPTATIONS
               if sum(genre in pool.anchors[k][0] for k in adaptations) >= 2}
    names = vocab.genre_names(pool.kind)
    pairs = replacements._PAIRS[pool.kind] | _PAIRS[pool.kind]
    # Index once per preview pool. Never put the viewer or catalog into a
    # process-wide cache. Ineligible items will still be removed per slot.
    supporters, records = defaultdict(dict), defaultdict(dict)
    for key, work in pool.items.items():
        i = work.item
        if key not in anchors and (key in pool.anchors or i.vote_average < 6.4 or i.vote_count < 25):
            continue
        context = _context(work)
        genres = set(i.genre_ids)
        if key in anchors:
            for g in genres:
                supporters[context, g][key] = genres
        for g, title, fact in _topics(work):
            records[context, g, title, ("focus:" + title,)][key] = fact
        if genres & adapted and (key in adaptations or key not in anchors and _adaptation(pool, work)):
            for g in genres & adapted:
                title = _ADAPTATIONS[g] + " Adaptations"
                records[context, g, title, ("focus:adaptations",)][key] = "Catalog identifies a source work"
        for (g, h), title in pairs.items():
            if g in genres and h in genres:
                records[context, g, title, (f"genre:{h}",)][key] = names[h]
        # Region adds something a language filter cannot establish. Require
        # a single verified country, and actual watches from that country.
        if context[0] != "anime" and len(i.countries) == 1 and (country := i.countries[0]) in vocab.COUNTRY_ADJ:
            for g in genres & {35, 80, 9648, 27, 10765, 878, 53, 18}:
                title = f"{vocab.COUNTRY_ADJ[country]} {vocab.genre_phrase(pool.kind, g)}"
                records[context, g, title, ("country:" + country,)][key] = f"Origin · {country}"
        minutes = work.identity.runtime
        if pool.kind is MediaType.MOVIE and minutes and (minutes < 100 or minutes >= 120):
            short = minutes < 100
            for g in genres & {35, 80, 27, 36, 10752, 878, 53, 10749}:
                title = vocab.genre_phrase(pool.kind, g) + (" Under 100 Minutes" if short else " of Two Hours or More")
                records[context, g, title, ("runtime:<100" if short else "runtime:120+",)][key] = f"{minutes} min"

    yield from _crossovers(pool, supporters, premise)
    for (context, genre, title, tags), evidence in records.items():
        support = supporters[context, genre]
        if len(support) < 2 or pool.comedy and genre != 35 and "genre:35" not in tags:
            continue
        witnesses = support.keys() & evidence.keys()
        # A substantial, repeated interest may support discovery within its
        # subgenres. Drama alone never proves a particular story or profession.
        focus = tags[0].startswith("focus:")
        dominant = len(support) >= max(4, len(pool.anchors) / 2) and genre != 18
        if len(witnesses) < 2 and not (focus and dominant and "focus:adaptations" not in tags):
            continue
        if "Dark Side" in title and not witnesses:
            continue
        if tags[0].startswith("country:") and len(witnesses) < max(2, len(support) / 5):
            continue
        if tags[0].startswith("runtime:") and len(witnesses) * 3 < len(support):
            continue
        members = {k: f"{names[genre]} · {proof}" for k, proof in evidence.items()
                   if k not in anchors and _suitable(pool.items[k], support.values(), genre)}
        # A repeated crime interest also occurs in other contexts, such as
        # action and suspense. Give those separate interests a genuinely
        # different pool, while keeping the ordinary crime options intact.
        if (pool.kind is MediaType.SERIES and pool.crime_interest and not pool.comedy
                and genre != 80 and "genre:80" not in tags):
            members = {k: proof for k, proof in members.items()
                       if 80 not in pool.items[k].item.genre_ids
                       and not {"Police Procedurals", "Detectives on the Case"} & pool.items[k].subjects.keys()}
        links = {}
        if tags[0].startswith("runtime:"):
            # Length alone is a weak justification. Every title must also
            # link to one of the watches and the final row needs two witnesses.
            for key in members:
                neighbors = pool.neighbors.get(key, {})
                related = [k for k in witnesses if neighbors.get(k, 0.) >= .64]
                if related and pool.items[key].item.vote_average >= 6.5:
                    links[key] = min(related, key=lambda k: (-neighbors[k], k))
            members = {k: members[k] + " · Close library match" for k in links}
        if len(members) < 5:
            continue
        specificity = (.225 if focus else .16) + min(.09, len(witnesses) * .035)
        reason = (f"Several titles you watched combine {names[genre]} with this theme."
                  if len(witnesses) >= 2 else f"A narrower selection within {names[genre]}, a genre you often watch.")
        if pool.international and context[0] in {"film", "series"} and not tags[0].startswith("country:"):
            international = {k: f"{proof} · Original language · {pool.items[k].item.original_language}"
                             for k, proof in members.items() if pool.items[k].item.original_language != "en"}
            label = "International " + title
            if len(international) >= 5 and len(label) <= 55:
                yield premise(label, (f"genre:{genre}", *tags, "international"), reason,
                              specificity + .06, international, links=links)
        yield premise(title, (f"genre:{genre}", *tags), reason, specificity, members, links=links)


def options(pool, size, premise):
    if size < 5:
        return ()
    if not hasattr(pool, "_extra_ideas"):
        pool._extra_ideas = tuple(_build(pool, premise))
    return pool._extra_ideas


def _stories(pool, premise):
    """Offer a plot within demonstrated tastes. Never promote a bare genre match."""
    watched = pool.signals.watched | (pool.signals.completed or frozenset())
    anchors = pool.anchors.keys() & pool.items.keys() & watched if pool.use_tracker else set()
    supporters = defaultdict(dict)
    for key in anchors:
        work = pool.items[key]
        genres = set(work.item.genre_ids)
        for genre in genres:
            supporters[_context(work), genre][key] = genres
    explicit = set()
    if pool.model and pool.model.scope in {"themes", "both"}:
        explicit = {g for g, label in GENRES.items() if pool.model.score({label}) >= .30}
    if not supporters and not explicit:
        return
    records = defaultdict(dict)
    names = vocab.genre_names(pool.kind)
    for key, work in pool.items.items():
        item = work.item
        if key not in anchors and (key in pool.anchors or item.vote_count < 25 or item.vote_average < 6.4):
            continue
        context = _context(work)
        for genre, title, proof in story_themes.matches(work):
            if genre not in names or pool.comedy and genre != 35:
                continue
            support = supporters[context, genre]
            if len(support) < 2 and genre not in explicit:
                continue
            if key in anchors or _suitable(work, support.values() if support else (explicit,), genre):
                records[context, genre, title][key] = proof

    shared = defaultdict(list)
    for (context, genre, title), evidence in records.items():
        support = supporters[context, genre]
        witnesses = len(support.keys() & evidence.keys())
        # A medium alone says little about a specific premise. Two war
        # documentaries do not establish an interest in concert films.
        if genre in {18, 16, 99} and not witnesses and genre not in explicit:
            continue
        members = {k: f"{names[genre]} · {proof}" for k, proof in evidence.items() if k not in anchors}
        if len(support) >= 2 and members and (genre not in {18, 16, 99} or witnesses):
            shared[context, title].append((genre, members, support.keys() & evidence.keys()))
        if len(members) < 5:
            continue
        if witnesses >= 2:
            why = "This theme crops up in several titles you've watched."
        elif genre in explicit:
            why = f"Your Taste Profile shows an interest in {names[genre]}."
        else:
            why = f"These stories explore a side of {names[genre]} you might enjoy."
        yield premise(title, (f"genre:{genre}", "focus:" + title, "story"), why,
                      .32 + .02 * min(witnesses, 2), members)

    # A time loop in a comedy and one in a sci-fi film can belong on the
    # same shelf. Each branch still has to qualify independently above.
    # Never tag the whole collection as a genre only some members share.
    for (_, title), branches in shared.items():
        if len(branches) < 2:
            continue
        combined, watched_matches = {}, set()
        for _, part, seen in sorted(branches, key=lambda b: b[0]):
            combined.update(part)
            watched_matches.update(seen)
        if (len(combined) < 5 or not watched_matches
                or any(len(part) == len(combined) for _, part, _ in branches)):
            continue
        why = "This story turns up in your viewing history and across genres you watch."
        yield premise(title, ("story", "focus:" + title, "shared-premise"), why,
                      .31 + .02 * min(len(watched_matches), 2), combined)

    if not getattr(pool, "family", False) and not getattr(pool, "audiences", None):
        yield from story_collections.options(records, supporters, names, anchors, premise)
        yield from story_collections.extended(records, supporters, names, anchors, premise)


def story_options(pool, size, premise):
    if size < 5:
        return ()
    if not hasattr(pool, "_story_options"):
        pool._story_options = tuple(_stories(pool, premise))
        pool._short_stories = tuple(p for p in pool._story_options if "spotlight" not in p.tags)
    if size < 20 and len(pool._short_stories) != len(pool._story_options):
        return pool._short_stories
    return pool._story_options
