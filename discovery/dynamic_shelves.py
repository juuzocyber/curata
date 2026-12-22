"""Build and compare fully evidenced shelves for one draft slot. All state is per preview."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import hashlib
import math
import re

from . import alternatives, coherence, cross_format, media_mix, replacements, specialist, vocab
from .choice_model import GENRES
from .engine import EngineConfig, _audience_genres
from .filters import Filters
from .incumbent_fit import unsupported
from .model import MediaType, RowItem
from . import paired_shelves
from .ranking import popularity_adjustments
from .recipes import GENRE_BLENDS
from .semantic.franchise import title_stem
from .shelf_evidence import assess, defend
from .story_themes import EDITORIAL_RELATIONS as RELATED
from .shelf_names import idea, original_heading
from .signals import medium_of
from .viewer_interests import mixed_audiences

# Keep the previous balanced prior in the evidence and quality comparisons.
_VOTE_PRIOR = .14 - .20 * .5

# These subjects can anchor their own shelves. Keep them out of the
# general affinity calculation used to rank unrelated recommendations.
_SHELF_ONLY_SUBJECTS = frozenset({
    "Superheroes in Action", "Animated Musicals", "Buddy Movies", "Zombie Horror", "Supernatural Horror",
})

# An intersection must be readable in either a long or a short row. Only generate
# subject/genre pairs whose labels can be combined without changing their sense.
_ANGLES = {
    "Life After the Apocalypse": "Post-Apocalyptic {}",
    "Dystopian Worlds": "Dystopian {}",
    "Tales of Revenge": "{} About Revenge",
    "The World of Espionage": "{} About Spies",
    "Inside Organized Crime": "{} About Organized Crime",
    "Coming of Age": "Coming-of-Age {}",
    "Time Travel and Time Loops": "{} With Time Travel or Loops",
    "Cyberpunk Worlds": "Cyberpunk {}",
    "Artificial Intelligence": "{} About Artificial Intelligence",
    "Ghosts and Hauntings": "Ghost Stories in {}",
    "Second World War": "{} Set During World War II",
    "Serial Killers": "{} About Serial Killers",
    "Vampires": "Vampire {}",
    "Heists and Capers": "Heists and Capers in {}",
}
_SUBJECT_LABELS = {
    pattern.format(label): subject for subject, pattern in _ANGLES.items()
    for phrases in (vocab.MOVIE_GENRE_PHRASE, vocab.TV_GENRE_PHRASE) for label in phrases.values()
}
_GENRE_PAIRS = {
    MediaType.MOVIE: {(27, 878): "Sci-Fi Horror", (9648, 878): "Sci-Fi Mysteries",
                      (14, 10749): "Fantasy Romances", (16, 10751): "Animated Family Movies",
                      (10749, 878): "Sci-Fi Romances", (10751, 12): "Family Adventures"},
    MediaType.SERIES: {(9648, 10765): "Sci-Fi & Fantasy Mysteries", (16, 10751): "Animated Family Series",
                       (16, 10765): "Animated Sci-Fi & Fantasy", (10751, 35): "Family Comedies",
                       (10751, 10759): "Family Adventure Series"},
}

# Only a direct, positive choice for the exact combination adds a proposal.
# Every member still needs both provider genres and the usual eligibility checks.
_DECLARED_BLENDS = {
    MediaType.MOVIE: {
        (37, 35): "Western Comedies", (37, 878): "Sci-Fi Westerns", (37, 9648): "Western Mysteries",
        (37, 27): "Horror Westerns", (37, 10749): "Western Romances", (37, 28): "Action Westerns",
        (35, 878): "Sci-Fi Comedies", (35, 14): "Fantasy Comedies", (28, 878): "Sci-Fi Action Movies",
        (16, 14): "Animated Fantasy Movies", (80, 99): "Crime Documentaries", (28, 53): "Action Thrillers",
    },
    MediaType.SERIES: {
        (37, 35): "Western Comedy Series", (37, 9648): "Western Mystery Series",
        (37, 10765): "Sci-Fi & Fantasy Westerns", (80, 99): "Crime Docuseries",
        (35, 10765): "Sci-Fi & Fantasy Comedies", (16, 18): "Animated Drama Series",
    },
}


def _genre_pairs(medium, model):
    pairs = GENRE_BLENDS[medium] | _GENRE_PAIRS[medium]
    votes = getattr(model, "votes", None)
    if votes:
        for pair, title in _DECLARED_BLENDS[medium].items():
            if votes.get(frozenset(GENRES[g] for g in pair), 0) > 0:
                pairs[pair] = title
    return pairs


# Provider classifications must agree with genre claims made by a narrower library tag.
_CORROBORATE = {
    "Crime Thrillers": ({80, 53}, {80, 9648}),
    "Inside Organized Crime": ({80}, {80}),
    "Dark Comedies": ({35}, {35}),
    "Sitcoms": ({35}, {35}),
    "Romantic Comedies": ({35, 10749}, {35}),
    "Dark Fantasy": ({14}, {10765}),
    "Psychological Horror": ({27}, {9648}),
    "Psychological Thrillers": ({53}, {9648}),
    "Political Thrillers": ({53}, {9648}),
    "Police Procedurals": ({80}, {80}),
    "Courtroom Dramas": ({18}, {18}),
    "Star-Crossed Lovers": ({10749}, {18}),
    "Martial Arts": ({28}, {10759}),
    "Cyberpunk Worlds": ({878}, {10765}),
}


def _supports(title, genres, medium):
    if title in _CORROBORATE:
        required = _CORROBORATE[title][int(medium is MediaType.SERIES)]
        if not genres.issuperset(required):
            return False
    if title in {"Life After the Apocalypse", "Dystopian Worlds", "Time Travel and Time Loops"}:
        if genres.intersection({35, 10751, 10762}) or not genres.intersection({878, 9648, 53, 27, 10765, 18}):
            return False
    if title in {"Psychological Horror", "Psychological Thrillers", "Serial Killers"} and 35 in genres:
        return False
    return True


def normalized(value):
    return re.sub(r"\W", "", value.casefold())


def _series_stem(title):
    # Include the unnumbered first installment, even when only a sequel has a
    # library franchise ID. This also handles inconsistent series metadata.
    stem = title_stem(title)
    return normalized(stem.removeprefix("stem:") if stem else title)


_ROMANCE = re.compile(
    r"\b(?:romances?|romantic|rom[- ]?coms?|lovers?|courtships?|dating|fall(?:s|ing)? in love|"
    r"(?:first|forbidden|unrequited|lost|young|true) love|love (?:gets|at|and|in|across|after|stories|story|triangles?))\b",
    re.I,
)
_REGIONAL_GENRES = {f"{adj} {phrase}": phrase for adj in vocab.COUNTRY_ADJ.values()
                    for phrases in (vocab.TV_GENRE_PHRASE, vocab.MOVIE_GENRE_PHRASE) for phrase in phrases.values()}
_RELATED_HEADINGS = {
    "dark comedy": ("Dark Comedies", "Comedy With a Dark Side"),
    "fantasy comedy": ("Fantasy Comedies", "Comedies With a Touch of Fantasy"),
    "coming of age": ("Coming of Age", "Coming-of-Age Stories", "Growing Up in Family Films",
                      "Comedies About Growing Up", "Anime About Growing Up"),
    "legal drama": ("Legal Dramas", "Courtroom Dramas", "Crime and the Courts"),
    "biography": ("Biographical Dramas", "History Through Real Lives"),
    "science fiction": ("Science Fiction Series", "Science Fiction Anime"),
    "fantasy": ("Fantasy Anime", "Fantasy Series"),
    "alternate history": ("Alternate History Series", "Histories That Never Were"),
    "crime suspense": ("Crime Suspense Series", "Crime Thrillers"),
    "adaptations": ("Screen Adaptations", "Comedy Adaptations", "Mystery Adaptations",
                    "Historical Adaptations", "Horror Adaptations", "Sci-Fi Adaptations"),
}
_SHARED_FOCUS = {idea(name): "focus:" + tag for tag, names in _RELATED_HEADINGS.items() for name in names}
_STORY_ALIASES = frozenset(name for names in RELATED.values() for name in names)


def _page_idea(title):
    """Changing a decade, market or format does not give a broad category a second slot."""
    title = original_heading(title)
    title = _REGIONAL_GENRES.get(title, title)
    base = re.split(r"\s+set in\b", title, maxsplit=1, flags=re.I)[0]
    if cross_format.is_heading(title):
        base = re.sub(r" on (?:TV|Film)$", "", base)
    base = re.sub(r"\s+(?:to explore|of the \d{4}s|from the \d{4}s)$", "", base, flags=re.I)
    base = re.sub(r"^(?:international |[\w-]+-language |\d{4}s )", "", base, flags=re.I)
    label = idea(base)
    if label in {"sitcom", "sitcoms", "situation comedy"}:
        return "comedy"
    return label


def subjects_of(title, tags=()):
    """Reserve the same premise across media, qualifiers and changed wording."""
    from .story_collections import COLLECTIONS
    title = original_heading(title)
    result = {tag for tag in tags if tag.startswith("subject:")}
    for part in COLLECTIONS.get(title, ()):
        result.update(subjects_of(part))
    result.update(tag for tag in tags if tag.startswith("focus:"))
    if title in paired_shelves.COMPANIONS:
        result.update(("focus:" + title, "focus:" + paired_shelves.COMPANIONS[title]))
    # Held cards can arrive without provenance. Keep the underlying premise
    # reserved even when another group uses its older, more literal heading.
    if title in RELATED or title in _STORY_ALIASES:
        result.add("focus:" + title)
    for related in RELATED.get(title, ()):
        result.add("subject:" + _SUBJECT_LABELS.get(related, related))
        result.add("focus:" + related)
        if focus := _SHARED_FOCUS.get(idea(related)):
            result.add(focus)
    if focus := _SHARED_FOCUS.get(idea(title.removeprefix("International "))):
        result.add(focus)
    if cross_format.is_heading(title):
        result.add(cross_format.RESERVATION)
    if title in _ANGLES or title in _SUBJECT_LABELS:
        result.add("subject:" + _SUBJECT_LABELS.get(title, title))
    if title.endswith((" of Two Hours or More", " Under 100 Minutes")) or any(t.startswith("runtime:") for t in tags):
        result.add("subject:runtime")
    # Keep the single broad romance reservation. A first love and a
    # marriage in trouble have different premises. Their common genre still
    # counts toward saturation in the whole-page comparison.
    if (title not in RELATED or title in COLLECTIONS) and ("genre:10749" in tags or _ROMANCE.search(title)):
        result.add("subject:romance")
    if " set in " in title.casefold() or any(t.startswith("setting:") for t in tags):
        result.add("subject:setting")
    return result


@dataclass
class Page:
    external: set = field(default_factory=set)
    titles: set = field(default_factory=set)
    headings: set = field(default_factory=set)
    themes: Counter = field(default_factory=Counter)
    recent: set = field(default_factory=set)
    displayed: Counter = field(default_factory=Counter)
    recent_names: set = field(default_factory=set)
    active_subjects: set = field(default_factory=set)
    recent_subjects: set = field(default_factory=set)
    seed_used: bool = False
    visible: set = field(default_factory=set)
    format_topics: set = field(default_factory=set)
    language_pairs: int = 0
    comedy_pairs: int = 0

    def add(self, title, external, names, tags=()):
        self.external.update(external)
        self.titles.update(normalized(t) for t in names if t)
        self.headings.add(_page_idea(title))
        # "story" describes the kind of evidence, not a shared subject.
        self.themes.update(tag for tag in tags if tag != "story")
        self.format_topics.update(specialist.format_topics(tags))
        self.count_language_pair(tags)
        self.active_subjects.update(subjects_of(title, tags))
        self.seed_used |= title.casefold().startswith(("because you ", "more like "))

    def count_language_pair(self, tags):
        if any(t.startswith("language:") for t in tags) and sum(t.startswith("genre:") for t in tags) == 2:
            self.language_pairs += 1
            if "genre:35" in tags and "genre:16" not in tags:
                self.comedy_pairs += 1


def _viewing_language(pool):
    """Protect a consistent international interest without imposing a language filter.

    Require positive, independent watches in this format and corroboration
    across the history. Unknown or mixed evidence stays with the usual ranker.
    """
    if not pool.stories or not pool.use_tracker or not pool.international or pool.family or pool.audiences:
        return None
    watched = pool.signals.watched | (pool.signals.completed or frozenset())
    if len(watched) < 4 or len(pool.anchors.keys() & watched) < 3 or len(pool.languages) != 1:
        return None
    code = next(iter(pool.languages))
    if not code or code in {"en", "und", "xx"} or code in pool.signals.avoid_languages:
        return None
    if pool.signals.explicit_languages and code not in pool.signals.explicit_languages:
        return None
    for key in watched:
        work = pool.catalog.items.get(key)
        if work is None or work.item.original_language != code:
            return None
    return code


def _common_genres(pool):
    """A narrow preference needs independent watches, not just a high aggregate weight."""
    if not pool.stories or not pool.use_tracker or pool.family or pool.audiences:
        return frozenset()
    watched = pool.signals.watched | (pool.signals.completed or frozenset())
    local = pool.anchors.keys() & watched & pool.items.keys()
    if len(local) < 2 or len(local) != len(pool.anchors):
        return frozenset()
    # Two local witnesses need corroboration across the entire history.
    evidence = local if len(local) >= 3 else watched
    if len(evidence) < 3 or (len(local) == 2 and len(evidence) < 4):
        return frozenset()
    common = set(vocab.genre_names(pool.kind)) - {18, 16, 10751, 10762}
    for key in evidence:
        work = pool.catalog.items.get(key)
        if work is None:
            return frozenset()
        common.intersection_update(work.item.genre_ids)
        if not common:
            break
    return frozenset(common - pool.signals.avoided_genres(pool.kind))


def _anchors(signals, medium):
    """Engagement is independent of language, genre or the size of a watchlist."""
    recent = {r.key: r.weight for r in signals.recent}
    seeds = {s.key: s for s in signals.seeds if s.key.media_type is medium}
    keys = set(seeds) | recent.keys() | {k for k, r in signals.ratings.items() if r >= .7}
    for key in sorted(keys):
        seed = seeds.get(key)
        if (key.media_type is not medium or key in signals.excluded or signals.ratings.get(key, 1) <= .5
                or signals.title_evidence.get(key, 1) <= .18):
            continue
        watched = key in signals.watched or key in (signals.completed or ())
        favorite = seed and seed.reason == "favorite"
        if not (watched or favorite or signals.ratings.get(key, 0) >= .7):
            continue
        weight = (1.5 if favorite else 1 if watched else .65) + .5 * recent.get(key, 0)
        weight += max(0., signals.ratings.get(key, 0) - .65) * 2
        yield key, weight, seed


def _genres(item):
    return [vocab.genre_names(item.key.media_type)[g] for g in item.genre_ids
            if g in vocab.genre_names(item.key.media_type)]


def _language(lang):
    name = vocab.LANGUAGE_ADJ.get(lang)
    if name and not name.endswith("-Language"):
        name += "-Language"
    return name


def _seed_link(anchor, genres, subjects, shared, devices, *, edge, close):
    """Keep the seed's defining tone and audience. Require independent story evidence."""
    if not anchor or not genres or (anchor ^ genres) & {16, 27, 35, 99, 10749, 10751, 10762}:
        return False
    # A comedy with a crime premise is a different promise from an unrelated comedy.
    if not (anchor & genres) or ((anchor & {80, 9648}) and not anchor & genres & {80, 9648}):
        return False
    if ("Sitcoms" in subjects and "Sitcoms" not in shared
            or "Romantic Comedies" in subjects and "Romantic Comedies" not in shared):
        return False
    return bool((shared or devices) and (edge or close))


def _defended(title, works, replacement, tags):
    """A fuller row on the same subject may compete if its evidence is as strong."""
    if not defend(title, works):
        return False
    if "subject:" + title not in tags or not defend(title, replacement):
        return True

    def strength(row):
        return sum(assess(work, title) or 0. for work in row) / len(row)

    return strength(works) > strength(replacement) + 1e-9


@dataclass
class Premise:
    title: str
    tags: tuple
    why: str
    specificity: float
    members: dict = field(default_factory=dict)
    repair: bool = False
    links: dict = field(default_factory=dict)


class Pool:
    def __init__(self, catalog, medium, signals, *, use_tracker, model=None, stories=False):
        self.catalog = catalog
        self.model = model
        self.stories = stories
        self.genre_pairs = _genre_pairs(medium, model)
        self._deltas = {}
        self.kind = medium
        self.use_tracker = use_tracker
        self.signals = signals
        self.items = {k: w for k, w in catalog.items.items() if k.media_type is medium}
        self.subjects = Counter()
        self.subject_count = Counter()
        self.genres = Counter()
        self.languages = Counter()
        self.settings = Counter()
        self.total = 0.
        self.anchors = {}
        self.seed_names = {}
        self.proposals = {}
        vectors = []
        if use_tracker:
            for (m, genre), value in signals.genre_affinity.items():
                if m is medium and value > 0:
                    self.genres[genre] += value
            seen = set()
            for key, weight, seed in sorted(_anchors(signals, medium), key=lambda a: -a[1])[:32]:
                work = self.items.get(key)
                series = work.franchise if work else None
                if series and series in seen:
                    continue
                seen.add(series)
                self.total += weight
                subjects, vector = catalog.seed(key, seed.year if seed else None)
                vectors.append((key, vector))
                genres = set(work.item.genre_ids if work else signals.genres_of(key))
                subjects = {t: v for t, v in subjects.items() if _supports(t, genres, medium)}
                for name in subjects:
                    self.subjects[name] += weight
                    self.subject_count[name] += 1
                for genre in genres:
                    self.genres[genre] += weight
                if work and 16 not in genres:
                    self.languages[work.item.original_language] += weight
                if work:
                    self.settings.update((place, genre) for place in work.settings for genre in genres)
                self.anchors[key] = genres, subjects
                if seed and key in signals.watched and len(seed.title) <= 42:
                    self.seed_names[key] = seed.title
        if self.total:
            self.genres = Counter({g: min(1., v / self.total) for g, v in self.genres.items()})
        known_genres = [g for g, _ in self.anchors.values() if g]
        if use_tracker and not known_genres:
            # Missing evidence for one format cannot turn a family-only history into adult recommendations.
            for other in MediaType:
                if other is medium:
                    continue
                for key, _, _ in _anchors(signals, other):
                    work = catalog.items.get(key)
                    genres = set(work.item.genre_ids if work else signals.genres_of(key))
                    if genres:
                        known_genres.append(genres)
        self.family = bool(known_genres) and all(coherence.KIDS.intersection(g) for g in known_genres)
        self.audiences = mixed_audiences(self.anchors, self.items)
        self.comedy = len(self.anchors) >= 3 and sum(35 in g for g, _ in self.anchors.values()) * 4 >= 3 * len(self.anchors)
        crime_count = sum(80 in g for g, _ in self.anchors.values())
        self.crime_interest = (crime_count >= 2 and 3 * crime_count >= len(self.anchors)
                               if self.anchors else self.genres[80] >= .5)
        self.international = sum(v for k, v in self.languages.items() if k != "en") >= max(2., self.total / 2)
        self.viewing_language = _viewing_language(self)
        self.concentrated = _common_genres(self)
        try:
            self.neighbors = catalog.neighbors(medium, vectors)
        except Exception:  # No valid vector search. Metadata membership is independent.
            self.neighbors = {}
        self.affinity = {}
        self.retrieved = {}
        self._index(use_tracker)
        if self.audiences:
            self.audiences.offer(self)

    def _index(self, personalized):
        for key, work in self.items.items():
            item = work.item
            genre_ids = set(item.genre_ids)
            fit = self.signals.affinity(item) if personalized else 0.
            if not self.signals.genre_affinity and self.genres:
                fit += .3 * min(1., max(self.genres[g] for g in genre_ids))
            supported = {t: p for t, p in work.subjects.items() if _supports(t, genre_ids, self.kind)}
            subject = min(1., max((self.subjects[t] for t in supported if t not in _SHELF_ONLY_SUBJECTS), default=0.))
            similarity = max(self.neighbors.get(key, {}).values(), default=0.)
            semantic = max(0., min(1., (similarity - .55) * 4))
            shared = max((self.genres[g] for g in genre_ids if g != 18), default=0.)
            self.affinity[key] = .23 * fit + .12 * subject + .22 * semantic + .14 * shared
            self.retrieved[key] = {"metadata"}
            if semantic:
                self.retrieved[key].add("semantic")
            for title, proof in supported.items():
                source = "synopsis" if proof == "synopsis" else "library"
                self.retrieved[key].add(source)
                count = self.subject_count[title]
                reason = (f"This theme appears in {count} different works from your profile." if count > 1 else
                          "This theme and genre appear in your profile.")
                evidence = f"Story summary matches {title}." if source == "synopsis" else f"Catalog subject · {proof}"
                tag = "subject:" + title
                bonus = .105 + .135 * min(1., self.subjects[title] / 2)
                self._offer(title, (tag,), reason, bonus, key, evidence)
                if title in _ANGLES:
                    genres = genre_ids & vocab.genre_names(self.kind).keys()
                    for g in genres & {18, 53, 27, 35, 80, 9648, 878, 10749, 10765, 16}:
                        if title == "Inside Organized Crime" and g == 80:
                            continue  # The qualifier would repeat the subject.
                        label = _ANGLES[title].format(vocab.genre_phrase(self.kind, g))
                        self._offer(label, (tag, f"genre:{g}"), reason, bonus + .15 * self.genres[g], key,
                                    evidence + " · " + vocab.genre_names(self.kind)[g])
            medium = medium_of(self.kind, genre_ids, item.original_language, item.countries)
            lang = item.original_language
            language = _language(lang) if lang != "en" else None
            decade = item.year // 10 * 10
            for genre in (genre_ids & vocab.genre_names(self.kind).keys()) - vocab.noise_genres(self.kind):
                label = vocab.genre_phrase(self.kind, genre)
                genre_name = vocab.genre_names(self.kind)[genre]
                reason = (f"{genre_name} appears in your profile." if self.genres[genre] > 0
                          else "Matches your genre settings.")
                subject = (f"genre:{genre}",)
                proof = f"{item.year} · {', '.join(_genres(item))}"
                bonus = .115 * self.genres[genre]
                self._offer(label, subject, reason, bonus, key, proof)
                era = (self.signals.decade_for(medium, decade) or 0) if personalized else 0
                if decade >= 2000 or era > 0:
                    self._offer(f"{label} of the {decade}s", (*subject, f"era:{decade}"),
                                reason + f" All these titles debuted in the {decade}s.",
                                bonus + .025 + .085 * era, key, proof)
                if self.international and lang != "en" and 16 not in genre_ids:
                    self._offer(f"International {label}", (*subject, "international"),
                                "Matches the mix of original languages in your viewing history.",
                                bonus + .135, key, f"Original language · {lang} · {proof}")
                if language:
                    liked = self.signals.own_language(medium, lang) if personalized else 0
                    language_reason = ("Combines a genre and original language from your profile."
                                       if liked > 0 and self.genres[genre] else reason)
                    self._offer(f"{language} {label}", (*subject, f"language:{lang}"), language_reason,
                                bonus + .045 + .105 * liked, key, f"{language} · {proof}")
                for place in work.settings:
                    if self.settings[place, genre] >= 2:
                        self._offer(f"{label} Set in {place}", (*subject, f"setting:{place}"),
                                    f"Several titles in your profile share this genre and a setting in {place}.",
                                    bonus + .135, key, f"Setting · {place} · {proof}")
            for pair, label in self.genre_pairs.items():
                if genre_ids.issuperset(pair):
                    fit = sum(min(1., self.genres[g]) for g in pair) / 2
                    self._offer(label, tuple(f"genre:{g}" for g in pair),
                                "Both genres appear in your profile." if all(self.genres[g] for g in pair)
                                else "Each title combines both genres.",
                                .095 + .175 * fit, key, "Genres · " + ", ".join(_genres(item)))
                    if self.international and lang != "en" and 16 not in genre_ids:
                        tags = tuple(f"genre:{g}" for g in pair)
                        self._offer(f"International {label}", (*tags, "international"),
                                    "Combines two genres with a range of original languages.",
                                    .15 + .20 * fit, key, f"Original language · {lang} · " + ", ".join(_genres(item)))
            for seed, name in list(self.seed_names.items())[:3]:
                anchor, subjects = self.anchors[seed]
                same = genre_ids & anchor
                shared = sorted(supported.keys() & subjects.keys())
                if not same or key == seed:
                    continue
                seed_work = self.items.get(seed)
                devices = sorted(work.devices & seed_work.devices) if seed_work else []
                close = self.neighbors.get(key, {}).get(seed, 0) >= .64
                edge = key in self.catalog.edges.get(seed, ())
                if not _seed_link(anchor, genre_ids, subjects, shared, devices, edge=edge, close=close):
                    continue
                facts = (shared or devices)[:1] + [vocab.genre_names(self.kind)[g] for g in sorted(same)
                                                   if g in vocab.genre_names(self.kind)]
                self._offer(f"Because You Watched {name}", ("seed", f"seed:{seed}"),
                            "A shared story element backed by a recommendation or a close library match.",
                            .22, key, "Shared with " + name + " · " + ", ".join(facts))

    def _delta(self, key):
        # This cache belongs to one request's pool, never the shared public inventory.
        if key not in self._deltas:
            self._deltas[key] = self.model.work_delta(self.items[key])
        return self._deltas[key]

    def _offer(self, title, tags, why, specificity, key, proof):
        if len(title) > 55:
            return
        proposal = self.proposals.get(tags)
        if not proposal:
            proposal = self.proposals[tags] = Premise(title, tags, why, specificity)
        proposal.members[key] = proof

    def eligible(self, slot, today, page, opts, *, family_animation=None):
        signals = self.signals
        hidden = signals.hard_exclusions(slot.exclude_watched is not False)
        if slot.exclude_watched is not False:
            hidden |= signals.watched
        if self.kind is MediaType.SERIES and opts.get("exclude_started_series"):
            hidden |= signals.started_series | signals.in_progress
        if self.kind is MediaType.MOVIE and opts.get("exclude_in_progress_movies"):
            hidden |= signals.in_progress
        hard = (slot.filters or Filters()).resolved(today) & Filters(
            exclude=hidden, languages_none=signals.avoid_languages,
            genres_none=signals.avoided_genres(self.kind) | vocab.noise_genres(self.kind))
        if not hard.satisfiable(today):
            return
        request = {g for clause in hard.genres for g in clause}
        audience = _audience_genres(signals, self.kind) - request
        if self.family:
            audience -= coherence.KIDS
            if family_animation is not None:
                # Positive family animation evidence applies to this intersection alone.
                audience.discard(16)
        minimum_runtime = EngineConfig("", "", {}).min_movie_runtime
        for key, work in self.items.items():
            if family_animation is not None and key not in family_animation:
                continue
            item, ident = work.item, work.identity
            if (ident.imdb_id in page.external or f"tmdb:{key.tmdb_id}" in page.external
                    or normalized(item.title) in page.titles or signals.ratings.get(key, 1) <= .5
                    or signals.title_evidence.get(key, 0) < 0 or audience.intersection(item.genre_ids)
                    or self.family and not coherence.KIDS.intersection(item.genre_ids)
                    or coherence.KIDS.intersection(item.genre_ids) and {27, 53, 80}.intersection(item.genre_ids)
                    or self.comedy and not request and 35 not in item.genre_ids
                    or not slot.include_anime and media_mix.candidate_is_anime(item)
                    or hard.countries and not item.countries
                    or (self.kind is MediaType.MOVIE and ident.runtime is not None
                        and ident.runtime < minimum_runtime)
                    or ident.imdb_id in page.recent
                    or ident.runtime is None and (hard.runtime_min is not None or hard.runtime_max is not None)
                    or not hard.matches(item, today, runtime=ident.runtime)):
                continue
            yield key

    def _connection(self, proposal, opts, filters):
        """A strong story match can stand alone. A generic genre cannot justify an unrelated story."""
        if "ranking:family" in proposal.tags:
            # Only the synthetic editor offers this native audience cut. It
            # grants no cross-format exception to candidate eligibility.
            return self.family and self.use_tracker and not self.audiences and not self.anchors
        if "audience:family" in proposal.tags:
            return bool(self.audiences)
        if "seed" in proposal.tags:
            return True
        known = set(opts.get("fixed_interests", ())) | {g for clause in filters.genres for g in clause}
        genres = {int(t[6:]) for t in proposal.tags if t.startswith("genre:")}
        subject = next((t[8:] for t in proposal.tags if t.startswith("subject:")), None)
        if subject:
            # A single broad association (revenge, a war, a city) can be incidental.
            # A second independent work corroborates it. For a new profile, keep
            # the connection specific to a genre strongly represented in the seeds.
            if not self.subjects[subject] or any(self.genres[g] < .3 and g not in known for g in genres):
                return False
            if self.subject_count[subject] >= 2:
                return True
            return (len(self.anchors) <= 2 and bool(genres) and
                    any(self.genres[g] >= .65 and g != 18 for g in genres))
        if "international" in proposal.tags and not self.international:
            return False
        for tag in proposal.tags:
            if tag.startswith("language:"):
                lang = tag.partition(":")[2]
                if (lang not in filters.languages and lang not in self.signals.explicit_languages
                        and self.languages[lang] < 2 and not (
                            "genre:16" in proposal.tags and (self.signals.own_language("anime", lang) > 0
                            or proposal.repair and self.signals.own_language("animation", lang) > 0))):
                    return False
        if genres & known:
            return True
        if "secondary-intersection" in proposal.tags:
            # The empty-slot builder checked both interests separately. A
            # large history can make both tiny fractions of all watches.
            return (not known and self.use_tracker and self.stories and len(genres) == 2
                    and all(sum(g in watched for watched, _ in self.anchors.values()) >= 2 for g in genres))
        if "shared-premise" in proposal.tags:
            # This has no common genre tag. Only the watched, same-audience
            # story builder may propose it, never for a directed genre slot.
            return not known and self.use_tracker and self.stories and "story" in proposal.tags
        if "story" in proposal.tags and not known and len(genres) == 1:
            # An evidenced story within a second interest need not account
            # for a third of the entire profile. The builder also checks
            # these watches in the same medium and audience as each work.
            genre = next(iter(genres))
            if (self.model and self.model.scope in ("themes", "both") and genre in GENRES
                    and self.model.score({GENRES[genre]}) >= .30):
                return True
            watched = self.signals.watched | (self.signals.completed or frozenset())
            return sum(k in watched and genre in gs for k, (gs, _) in self.anchors.items()) >= 2
        if not self.genres:
            return False
        if len(genres) > 1 and min(self.genres[g] for g in genres) < .22:
            return False
        primary = genres - {18}
        return max((self.genres[g] for g in primary or genres), default=0) >= .32

    def _fresh_alternative(self, old, proposal, members, displayed):
        """Only break close calls on later visits with genuinely different full rows."""
        if old.generation <= 0 or not displayed or len(old.items) != len(members):
            return False
        # Count repeated positions, not the number of prior displays per title.
        previous = sum(i.stremio_id in displayed for i in old.items)
        returning = sum(self.items[k].identity.imdb_id in displayed for k in members)
        if previous * 5 < 2 * len(members) or returning * 10 > len(members):
            return False
        # Use two independent positive anchors. Aggregate genre weights and
        # unviewed saves alone cannot establish an interest.
        for tag in proposal.tags:
            if tag.startswith("subject:") and self.subject_count[tag[8:]] >= 2:
                return True
            if tag.startswith("genre:") and tag != "genre:18":
                genre = int(tag[6:])
                if sum(genre in genres for genres, _ in self.anchors.values()) >= 2:
                    return True
        return False

    def choose(self, slot, opts, today, page, old, report, *, collect=None, ideas=False):
        """Optionally expose full, scored alternatives before comparing with the incumbent.

        The synthetic comparison can also try a cross-format fallback when
        there is no viewing history at all in this slot's medium.
        """
        family_menu = False
        if collect is not None and ideas and self.family:
            from . import family_options
            family_menu = family_options.needs_alternative(self, slot, opts, old)
        selection = self._choose(slot, opts, today, page, old, report, collect=collect, ideas=ideas,
                                 family_menu=family_menu)
        if family_menu and not selection:
            # A specific but unrelated story is a weak control for this
            # audience. Require an independently verified, complete row.
            replacement = family_options.best(self, collect, page, slot.size)
            if replacement:
                report.pop("kept", None)
                return replacement
        if (not selection and self.use_tracker and not self.anchors and not opts.get("fixed_interests")
                and cross_format.RESERVATION not in page.active_subjects and slot.size >= 5):
            source = MediaType.MOVIE if self.kind is MediaType.SERIES else MediaType.SERIES
            proposal = cross_format.option(self, old, _anchors(self.signals, source), Premise)
            if proposal:
                report.pop("kept", None)
                return self._choose(slot, opts, today, page, old, report, [proposal], collect=collect)
            if collect is not None and ideas:
                from . import bridge_ideas
                extra = bridge_ideas.options(self, old, tuple(_anchors(self.signals, source)), Premise)
                if extra:
                    report.pop("kept", None)
                    return self._choose(slot, opts, today, page, old, report, extra, collect=collect)
        if ((selection and collect is None) or opts.get("fixed_interests") or report["eligible"] < slot.size
                or page.language_pairs >= 2):
            return selection
        extra = list(replacements.options(self, old, self.genre_pairs, _language))
        if not extra:
            return selection
        retry = {}
        alternative = self._choose(slot, opts, today, page, old, retry, extra, collect=collect)
        if selection:
            return selection
        if alternative:
            report.pop("kept", None)
            report.update(retry)
        return alternative

    def _choose(self, slot, opts, today, page, old, report, extra=None, *, collect=None, ideas=False,
                family_menu=False):
        transfer = extra and cross_format.RESERVATION in extra[0].tags
        outlook = (getattr(slot, "freshness", None)
                   if not (transfer or self.family or self.audiences) else None)
        family = extra[0].members if transfer and "audience:family" in extra[0].tags else None
        eligible = set(self.eligible(slot, today, page, opts, family_animation=family))
        report.update(eligible=len(eligible), retrieved=len(self.items), semantic=bool(self.neighbors),
                      missing_identity=len(self.catalog.observed[self.kind] - self.catalog.verified.keys()),
                      semantic_hits=len(self.neighbors), semantic_unavailable=len(self.neighbors.keys() - self.items.keys()),
                      summaries=len(self.catalog.text & self.items.keys()))
        filters = slot.filters or Filters()
        popularity_control = opts.get("title_popularity", 50) / 100
        # Discovery adjusts positive interest evidence only. Exploration must
        # never turn negative feedback into a recommendation or invent a fit.
        closeness = .35 * (1 - opts["balance"] / 50) if self.use_tracker else 0.
        scored = {}
        earlier = set()
        for key in eligible:
            work = self.items[key]
            item = work.item
            quality = (item.vote_average - 6.3) * item.vote_count / (item.vote_count + 90)
            popularity = min(1., math.log1p(item.vote_count) / 9)
            jitter = int(hashlib.sha256(f"{old.seed}:{key}".encode()).hexdigest()[:4], 16) / 65535
            if item.year < 2000 and not (filters.date_max and filters.date_max < "2000-01-01"):
                medium = medium_of(self.kind, item.genre_ids, item.original_language, item.countries)
                if (self.signals.decade_for(medium, item.year // 10 * 10) or 0.) <= 0:
                    earlier.add(key)
            scored[key] = (self.affinity[key] + .115 * quality + _VOTE_PRIOR * popularity
                           + .08 * opts["variation"] / 100 * jitter - .105 * (key in earlier)
                           - .22 * page.displayed[work.identity.imdb_id])
        candidates = []
        options = extra or (*self.proposals.values(), *specialist.options(self, old, page, _language))
        if self.stories and not extra:
            # Consider an evidenced story before a broad genre claims its
            # strongest members. Collecting a comparison ballot must never
            # change the ordinary selection for the same inventory.
            from . import build_ideas
            options = (*options, *build_ideas.story_options(self, slot.size, Premise))
        for proposal in options:
            if len(proposal.members) < min(3, slot.size):
                continue
            if not transfer and not self._connection(proposal, opts, filters):
                continue
            allowed = proposal.members.keys() & eligible
            if self.audiences:
                for members, secondary in self.audiences.options(proposal.tags, allowed):
                    candidates.append((proposal, members, secondary))
            else:
                candidates.append((proposal, allowed, False))
        chosen = []
        proposals = []
        original = {i.stremio_id for i in old.items}
        requested = set(opts.get("fixed_interests", ())) | {g for clause in filters.genres for g in clause}
        police = set()
        if self.kind is MediaType.SERIES and not self.crime_interest and 80 not in requested:
            # A crime tag is a conservative proxy here, never a claim that the series is a procedural.
            police = {k for k in eligible if 80 in self.items[k].item.genre_ids
                      or {"Police Procedurals", "Detectives on the Case"} & self.items[k].subjects.keys()}

        def rounds():
            for proposal, allowed, secondary in candidates:
                yield proposal, allowed, secondary, True
            if extra or len(eligible) < slot.size:
                return
            rescue = not chosen
            if (rescue or collect is not None) and not self.audiences and not self.family:
                for proposal in alternatives.options(self, old, slot.size):
                    if self._connection(proposal, opts, filters):
                        yield proposal, proposal.members.keys() & eligible, False, rescue
            if collect is not None and ideas:
                from . import build_ideas
                if (old.generation > 0 and self.concentrated and not requested and not slot.filters
                        and not self.family and not self.audiences):
                    for proposal in paired_shelves.options(self, slot.size, eligible, Premise):
                        # Leave room for a later rotation if the specialty is
                        # already on screen, including a held peer group.
                        primary = paired_shelves.PRIMARY[proposal.title]
                        if _page_idea(vocab.genre_phrase(self.kind, primary)) not in page.headings:
                            yield proposal, proposal.members.keys(), False, True
                if family_menu:
                    from . import family_options
                    for proposal in family_options.options(self, Premise):
                        if len(proposal.members) >= slot.size and self._connection(proposal, opts, filters):
                            yield proposal, proposal.members.keys() & eligible, False, False
                for proposal in build_ideas.options(self, slot.size, Premise):
                    if len(proposal.members) < slot.size or not self._connection(proposal, opts, filters):
                        continue
                    allowed = proposal.members.keys() & eligible
                    if self.audiences:
                        for members, secondary in self.audiences.options(proposal.tags, allowed):
                            yield proposal, members, secondary, False
                    else:
                        yield proposal, allowed, False, False

        for proposal, allowed, secondary, ordinary in rounds():
            if (_page_idea(proposal.title) in page.headings or idea(proposal.title) in page.recent_names
                    or ("seed" in proposal.tags and page.seed_used)):
                continue
            subjects = subjects_of(proposal.title, proposal.tags)
            if subjects & page.active_subjects or (subjects - {"subject:romance"}) & page.recent_subjects:
                continue
            if "seed" in proposal.tags and opts.get("strategy_preferences", {}).get("watched") == "less":
                continue
            if (not self.family and not self.audiences and "seed" not in proposal.tags
                    and not any(t in ("genre:10751", "genre:10762") for t in proposal.tags)):
                allowed = {k for k in allowed if not coherence.KIDS.intersection(self.items[k].item.genre_ids)}
            values = scored
            if any(tag.startswith("subject:") for tag in proposal.tags):
                values = {k: scored[k] + adj for k in allowed
                          if (adj := assess(self.items[k], proposal.title, proposal.tags)) is not None}
                allowed = values.keys()
            diagnostic = {"title": proposal.title, "matches": len(proposal.members), "eligible": len(allowed),
                          "reason": proposal.why, "target": slot.size, "requires": list(proposal.tags)}
            if ordinary:
                proposals.append(diagnostic)
            if len(allowed) < slot.size:
                continue
            # Rank only eligible, supported candidates. Keep the original values for
            # evidence floors, comparisons with the incumbent and saved proofs.
            direct = "seed" in proposal.tags
            reach = popularity_adjustments((self.items[k].item for k in allowed),
                                           None if direct else popularity_control)

            def priority(k):
                score = values[k]
                if "watch-depth" in proposal.tags:
                    strength, _, specific = proposal.links[k]
                    return self.items[k].item.vote_average < 6.4, not specific, -strength, -score, k
                if not direct:
                    if self.model:
                        score += self._delta(k)
                    if closeness:
                        score += closeness * max(0., self.affinity[k])
                    score += reach.get(k, 0.)
                    if outlook:
                        score += outlook.priority(self.items[k])
                    if getattr(slot, "reactions", None):
                        score += slot.reactions.work_delta(self.items[k])
                    if not requested and not (filters.languages or filters.countries):
                        # Prefer the viewer's language inside the theme, including
                        # genre and subject collections. Eligibility is unchanged.
                        item = self.items[k].item
                        if self.viewing_language and item.original_language == self.viewing_language:
                            score += .36
                return self.items[k].identity.imdb_id in page.displayed, -score, k

            ranked = sorted(allowed, key=priority)
            if "paired" in proposal.tags:
                ranked = paired_shelves.interleave(ranked, proposal.links)
            unique, seen, franchises = [], set(), set()
            for key in ranked:
                work = self.items[key]
                stems = {_series_stem(work.item.title)}
                if work.item.original_title:
                    stems.add(_series_stem(work.item.original_title))
                if (extra or not ordinary or "story" in proposal.tags) and self.kind is MediaType.MOVIE:
                    stems.update(replacements.series_stems(work.item.title))
                if stems & seen or work.franchise and work.franchise in franchises:
                    continue
                unique.append(key)
                seen.update(stems)
                franchises.add(work.franchise)
                if len(unique) >= 2 * slot.size:
                    break
            if len(unique) < slot.size:
                continue
            if not (filters.languages or filters.countries or "genre:16" in proposal.tags):
                unique = media_mix.arrange(unique, lambda k: media_mix.of_candidate(self.items[k].item),
                                           slot.media_balance, slot.size)
            if not any(tag.startswith("era:") for tag in proposal.tags):
                # One older discovery is welcome. Without supporting history, prefer newer openings.
                first = next((k for k in unique if k in earlier), None)
                unique.sort(key=lambda k: k in earlier and k != first)
            if police and not ({"genre:80", "seed", "subject:Police Procedurals",
                                "subject:Detectives on the Case"} & set(proposal.tags)):
                # On a general shelf allow one crime crossover per five positions.
                # Keep the order of both lists and abstain when no full alternative exists.
                distinct = []
                crossovers = 0
                deferred = []
                for key in unique:
                    if deferred and crossovers < 1 + len(distinct) // 5:
                        distinct.append(deferred.pop(0))
                        crossovers += 1
                    if key in police:
                        if crossovers >= 1 + len(distinct) // 5:
                            if "workplace" in proposal.tags:
                                deferred.append(key)
                            continue
                        crossovers += 1
                    distinct.append(key)
                if len(distinct) < slot.size:
                    continue
                unique = distinct
            members = unique[:slot.size]
            if "spotlight" in proposal.tags:
                from .story_collections import opening
                members = opening(proposal, unique, slot.size)
                if not members:
                    continue
            if ("international" in proposal.tags and
                    len({self.items[k].item.original_language for k in members}) < 2):
                continue
            repeats = sum(self.items[k].identity.imdb_id in page.displayed for k in members[:5])
            if repeats > sum(i.stremio_id in page.displayed for i in old.items[:5]):
                if not family_menu:
                    continue
                # Only the alternative menu may consider earlier exposures
                # outside the hard recent window. The ordinary winner is unchanged.
                ordinary = False
            if len([k for k in members if self.items[k].identity.imdb_id not in original]) < math.ceil(slot.size * .3):
                continue
            head = sum(values[k] for k in members[:5]) / min(5, slot.size)
            floor = min(values[k] for k in members)
            if proposal.repair and (floor < .3 or floor < .5 * head):
                continue
            if proposal.repair and self.kind is MediaType.MOVIE and "genre:16" in proposal.tags:
                members = alternatives.entry_points(self, members, values)
                head = sum(values[k] for k in members[:5]) / min(5, slot.size)
            if not alternatives.complete(proposal, members):
                continue
            crowding = specialist.crowding(self, page, proposal.tags, members)
            # Every title in this slot is already required to be comedic. A prior
            # crossover should not make hiding this shared genre more attractive.
            if self.comedy and not requested and "genre:35" in proposal.tags:
                crowding -= page.comedy_pairs
            if "subject:romance" in subjects & page.recent_subjects:
                crowding += 1
            fixed = any(f"genre:{g}" in proposal.tags for g in opts.get("fixed_interests", ()))
            score = (.40 * head + .29 * sum(values[k] for k in members) / slot.size + .18 * floor
                     + proposal.specificity - .16 * crowding + .15 * fixed)
            if self.viewing_language and not requested and not (filters.languages or filters.countries):
                # The first pass reserves titles before the page comparison.
                # Measure how well the whole proposed collection fits here too.
                share = sum(self.items[k].item.original_language == self.viewing_language
                            for k in members) / len(members)
                score += .32 * (share - .5)
            if outlook and not direct:
                score += outlook.collection(proposal.title, [self.items[k] for k in members],
                                            self, opts, story="story" in proposal.tags)
            diagnostic.update(score=round(score, 4), opening=round(head, 4), weakest=round(floor, 4))
            if collect is not None:
                collect.append((score, proposal, self._row_items(members, values)))
            if ordinary:
                chosen.append((score, proposal, members, secondary, {k: values[k] for k in members}))
        proposals.sort(key=lambda p: (-p.get("score", -1), -p["eligible"], p["title"]))
        report.update(proposals=proposals[:8], considered=len(proposals))
        if not chosen:
            if not candidates:
                report["kept"] = "No matching themes had enough evidence in this profile or the shelf settings."
            return None
        winner = min(chosen, key=lambda entry: (
            entry[3], -entry[0] - (self.model.premise(entry[1].tags, (self.items[k] for k in entry[2]))
                                   if self.model else 0.), entry[1].title))
        if old.generation > 0:
            winner = alternatives.fresher_variant(self, chosen, winner, page.displayed)
        score, best, members, _, values = winner
        # Do not trade a supported, specific row for a generic full one. Compare on
        # the same inventory without counting unverified Standard entries as dislikes.
        blend = (old.recipe_id == "genre_blend" or len(old.params.get("genres_all") or ()) >= 2
                 or _page_idea(old.title) in {_page_idea(t) for t in self.genre_pairs.values()})
        specific = blend or old.recipe_id in {"concept", "theme"} or bool(old.params.get("keywords_any"))
        # A family-only profile has a better evidenced match when the control's
        # opening lacks family tags. Genre evidence is not a child safety rating.
        works = [self.items.get(i.key) for i in old.items]
        opening = [w.item for w in works[:5] if w]
        mismatch = self.audiences and self.audiences.mismatch(works)
        if mismatch:
            specific = False
        if self.family and sum(not coherence.KIDS.intersection(c.genre_ids) for c in opening) * 2 > len(old.items[:5]):
            specific = False
        elif (not mismatch and self.subject_count[old.title] and len(works) * 5 >= slot.size * 4
              and _defended(old.title, works, [self.items[k] for k in members], best.tags)):
            report["kept"] = "Standard has a supported story theme throughout the shelf."
            return None
        if (self.audiences and len(works) == slot.size and all(
                w and w.item.key in self.audiences.members["family"] for w in works)):
            report["kept"] = "Standard already has a full shelf of family titles."
            return None
        if specific and unsupported(self, old, best, members):
            specific = False
        if (specific and blend and len(old.items) >= min(5, slot.size)
                and sum(t.startswith("genre:") for t in best.tags) == 1
                and "story" not in best.tags
                and not any(t.startswith("subject:") for t in best.tags)):
            report["kept"] = "Standard already combines two genres."
            return None
        old_values = [scored[i.key] for i in old.items[:5] if i.key in scored]
        if old_values and not mismatch:
            control = sum(old_values) / len(old_values)
            # First select the strongest complete alternative as usual. On a
            # broad returning shelf only, give freshness a small deciding vote.
            fresh = not specific and self._fresh_alternative(old, best, members, page.displayed)
            if extra and not transfer:
                # Require better opening fit even without the added specificity bonus.
                if sum(values[k] for k in members[:5]) / 5 <= control:
                    return None
            elif score + (.03 if fresh else 0.) < control + (.19 if specific else .045):
                report["kept"] = "Standard has a stronger opening for this profile."
                return None
        if specific and len(old.items) >= min(5, slot.size) and best.specificity < .19:
            report["kept"] = "Standard already has a specific theme."
            return None
        return best, self._row_items(members, values)

    def _row_items(self, members, values):
        items = []
        for rank, key in enumerate(members, 1):
            work = self.items[key]
            item = work.item
            imdb = work.identity.imdb_id
            items.append(RowItem(key, imdb, imdb, item.title, work.identity.year or item.year, rank, values[key],
                                 {"affinity": self.affinity[key]}, tuple(sorted(self.retrieved[key])), item.poster_path))
        return tuple(items)
