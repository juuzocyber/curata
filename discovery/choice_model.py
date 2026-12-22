"""Bounded local preferences from explicit choices. Eligibility is decided upstream."""
from collections import Counter
from dataclasses import replace
from math import exp, tanh
from .media_mix import candidate_is_anime
from .narrative import directions

# The keys are the model vocabulary. The corresponding question copy lives in the dashboard.
GENRES = {28: "action", 12: "adventure", 16: "animation", 35: "comedy", 80: "crime", 99: "documentary",
          18: "drama", 10751: "family", 14: "fantasy", 36: "history", 27: "horror", 10402: "music",
          9648: "mystery", 10749: "romance", 878: "science", 53: "thriller", 10752: "war",
          37: "western", 10759: "action", 10765: "science", 10768: "war", 10762: "family"}
CONCEPT = {"timelines": "time", "post_apocalypse": "collapse", "mind_games": "obsession",
           "reality_illusion": "perception", "revenge": "vendetta", "detectives": "investigation",
           "dystopia": "control", "mind_bending_scifi": "perception", "political_intrigue": "society",
           "conspiracies": "control", "psychological_horror": "obsession", "obsession": "obsession"}
THEME = {"heist": "theft", "coming_of_age": "growing", "time_travel": "time", "space_travel": "frontier",
         "psychological_thriller": "obsession", "whodunit": "investigation", "post_apocalyptic": "collapse",
         "revenge": "vendetta", "cyberpunk": "control", "dystopia": "control"}
SUBJECT = {"Heists and Capers": "theft", "Inside Organized Crime": "underworld",
           "Time Travel and Time Loops": "time", "Life After the Apocalypse": "collapse",
           "Detectives on the Case": "investigation", "Police Procedurals": "investigation",
           "Tales of Revenge": "vendetta", "Space Opera": "frontier", "Coming of Age": "growing",
           "Dystopian Worlds": "control", "Psychological Thrillers": "obsession"}
THEME_LIMIT = .16
TITLE_LIMIT = .073


def _era(year):
    return "classic" if year < 1990 else "modern" if year >= 2010 else "nineties"


def _metadata(c):
    tags = {GENRES[g] for g in c.genre_ids if g in GENRES}
    if c.genre_ids and 16 not in c.genre_ids and 99 not in c.genre_ids:
        tags.add("live")
    if c.original_language:
        tags.add("english" if c.original_language == "en" else "world")
    if c.year:
        tags.add(_era(c.year))
    if c.vote_count:
        tags.add("popular" if c.vote_count >= 2500 else "gems" if c.vote_count < 400 else "mid")
    return tags


def fit(pairs, method="logistic"):
    """L2-regularized pairwise logistic fit with one sparse feature per option."""
    counts = Counter(k for a, b in pairs for k in (a, b))
    if not counts:
        return {}
    weights = dict.fromkeys(counts, 0.)
    for _ in range(28 if method == "logistic" else 1):
        gradient = Counter()
        for a, b in pairs:
            slope = 1 / (1 + exp(weights[a]-weights[b])) if method == "logistic" else 1
            gradient[a] += slope
            gradient[b] -= slope
        for k, count in counts.items():
            if method == "logistic":
                weights[k] += .7 * (gradient[k] - .65 * weights[k]) / count
            else:
                weights[k] = gradient[k] / (count if method == "mean" else 1)
    return weights


class ChoiceModel:
    def __init__(self, pairs, scope="both", method="logistic", *, votes=()):
        self.pairs = pairs
        self.weights = fit([(a, b) for _, a, b in pairs], method)
        self.strength = min(1., len(pairs) / 6)
        # Keep the pairwise fit and its strength independent of new declarations.
        # Each option is a conjunction. A vote for a mystery comedy alone says
        # nothing about straight mysteries or straight comedies.
        self.votes = Counter()
        for features, sign in votes:
            self.votes[frozenset(features)] += sign
        self.scope = scope
        self.adjustments = {}
        self.cache = {}
        self._sources = {}

    def score(self, tags):
        if self.adjustments and (chosen := self.adjustments.keys() & tags):
            # A direct correction outweighs the quiz on that subject. Keep evidence
            # for unrelated subjects and allow competing corrections to cancel.
            delta = sum(self.adjustments[k] for k in sorted(chosen))
            return max(-1., min(1., delta + .25 * self._answers(tags - chosen)))
        return self._answers(tags)

    def _answers(self, tags):
        legacy = self.strength * max(-1., min(1., sum(self.weights[k] for k in sorted(tags) if k in self.weights)))
        if not self.votes:
            return legacy
        # A single vote uses less than half the available adjustment. Repeated
        # votes saturate, opposing votes cancel and all existing limits still apply.
        evidence = sum(n for required, n in self.votes.items() if required.issubset(tags))
        return max(-1., min(1., legacy + tanh(.45 * evidence)))

    def idea(self, idea, genres):
        if self.scope not in ("themes", "both"):
            return 0.
        tags = {GENRES[g] for g in genres if g in GENRES}
        tags.add(idea.family)
        if idea.recipe in ("concept", "theme"):
            tags.add("story")
        direction = THEME.get(idea.params.get("theme")) or CONCEPT.get(idea.params.get("concept"))
        if direction:
            tags.add(direction)
        if idea.family in ("anime", "animation"):
            tags.add("animation")
        if idea.recipe in ("genre_essentials", "genre_blend") or idea.family == "blend":
            tags.add("genre")
        if idea.recipe == "top_rated_decade":
            tags.add("acclaimed")
        if decade := idea.params.get("decade"):
            if str(decade).isdigit():
                tags.add(_era(int(decade)))
        if language := idea.params.get("lang") or idea.params.get("language"):
            tags.add("english" if language == "en" else "world")
        return THEME_LIMIT * self.score(tags)

    def premise(self, labels, works=()):
        """Use the verified proposal's tags, never infer facts from its display name."""
        if self.scope not in ("themes", "both"):
            return 0.
        tags = set()
        for label in labels:
            category, _, value = label.partition(":")
            if category == "genre" and value.isdigit():
                tags.add("genre")
                if int(value) in GENRES:
                    tags.add(GENRES[int(value)])
            elif category == "subject":
                tags.add("story")
                if value in SUBJECT:
                    tags.add(SUBJECT[value])
            elif category == "era" and value.isdigit():
                tags.add(_era(int(value)))
            elif category == "language" and value:
                tags.add("english" if value == "en" else "world")
            elif label == "international":
                tags.add("world")
            elif label == "seed":
                tags.add("seed")
            elif label == "story":
                tags.add("story")
        # Some editorial proposals carry just a focus and a broad genre.
        # A correction can still apply when the verified members support it.
        # Never infer a topic from the words of a heading or re-score a seed.
        if self.adjustments and "seed" not in tags:
            members = list(works)
            if members and all(members):
                support = Counter(tag for work in members for tag in self._work_tags(work)
                                  if tag in self.adjustments)
                tags.update(k for k, n in support.items() if n * 4 >= 3 * len(members))
        return THEME_LIMIT * self.score(tags)

    def _work_tags(self, work):
        tags = _metadata(work.item)
        if "anime" in self.adjustments and candidate_is_anime(work.item):
            tags.add("anime")
        if work.facts:
            tags.update(directions({"subject": work.facts}))
        return tags

    def work_delta(self, work):
        """The page editor has already joined and verified the catalog's public facts."""
        if self.scope not in ("order", "both"):
            return 0.
        return TITLE_LIMIT * self.score(self._work_tags(work))

    def features(self, c, session):
        # A warm pass can add missing metadata after an initial offline attempt.
        snap = session.snapshot if session is not None else None
        source = c.genre_ids, c.original_language, c.year, c.vote_count, id(snap), getattr(c, "countries", ())
        if self._sources.get(c.key) == source:
            return self.cache[c.key]
        tags = _metadata(c)
        if "anime" in self.adjustments and candidate_is_anime(c):
            tags.add("anime")
        if snap is not None:
            loc = snap.locate(c.key.media_type.tmdb_path, c.key.tmdb_id)
            if loc is not None:
                year = snap.year_of(loc)
                if not year or not c.year or abs(year - c.year) <= 1:
                    tags.update(directions(snap.record(loc).get("facts") or {}))
        self._sources[c.key] = source
        self.cache[c.key] = tags
        return tags

    def order(self, ranked, session, recipe):
        if not (self.weights or self.votes or self.adjustments) or self.scope == "themes":
            return ranked
        result = []
        for item in ranked:
            signal = self.score(self.features(item.candidate, session))
            if recipe in ("more_like", "more_like_these"):
                # No declaration alone can create or rehabilitate a weak seed relationship.
                if max(item.components.get(k, 0.) for k in ("seed_relationship", "story_link")) <= 0:
                    signal = 0.
            delta = TITLE_LIMIT * signal
            # The adjustment is local to selection. Do not serialize per-title responses.
            result.append(replace(item, score=item.score + delta, base=item.base + delta) if delta else item)
        if all(a is b for a, b in zip(result, ranked)):
            return ranked
        return sorted(result, key=lambda s: (-s.score, s.candidate.key))
