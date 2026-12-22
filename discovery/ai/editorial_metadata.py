"""Typed catalog claims for Experimental AI. Facts are verified locally, never sent with the prompt."""

from dataclasses import dataclass
from datetime import date
import math
import re

from .. import composed, vocab
from ..filters import Filters, resolve_date
from ..model import Candidate, MediaType
from . import titles

CLAIM_TYPES = ("genre", "release", "language", "country", "media", "rating", "popularity")
POOL_REF = "P01"
AUDIENCE_LABELS = {"acclaimed": "Highly rated", "popular": "Widely rated", "gems": "Lesser-known"}
PERIOD = re.compile(r"\b(?:[0-9]{1,2}(?:st|nd|rd|th)[ -]century|[0-9]{4}s?)\b", re.I)
RELEASE_WORDS = re.compile(r"\b(?:" + "|".join(titles._DECADE_WORDS) + r")\b", re.I)
COPY_PERIOD = re.compile(PERIOD.pattern + "|" + RELEASE_WORDS.pattern, re.I)
FILM_WORDS = re.compile(r"\b(?:movies?|films?|cinema|motion pictures?)\b", re.I)
SERIES_WORDS = re.compile(r"\b(?:series(?! of\b)|sitcoms?|docuseries|miniseries|telenovelas?)\b", re.I)
AVAILABILITY_CLAIM = re.compile(r"\b(?:available to (?:watch|stream)|(?:stream|watch)(?:ing)? now|free to (?:watch|stream)|"
                                r"streaming (?:on|exclusively)|in theaters now)\b", re.I)
AUDIENCE_CLAIMS = {"gems": re.compile(r"\b(?:lesser[- ]known|underrated|under[- ]the[- ]radar)\b", re.I),
                   "acclaimed": re.compile(r"\b(?:highly[- ]rated|critically acclaimed)\b", re.I),
                   "popular": re.compile(r"\b(?:widely rated|most popular|audience favorites)\b", re.I)}
QUALIFIED_PERIOD = re.compile(r"\b(?:early|mid|late|pre|post|before|after|since|through|between|until)\s*[- ]?\s*(?:the\s+)?$", re.I)


def release_period(value):
    """Return the inclusive release-year window and its canonical public label."""
    if not isinstance(value, str) or not PERIOD.fullmatch(value):
        return None
    value = value.lower().replace("-", " ")
    if value.endswith(" century"):
        century, suffix = re.fullmatch(r"(\d+)([a-z]{2}) century", value).groups()
        number = int(century)
        ending = "th" if 11 <= number % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
        if suffix != ending or number < 19:
            return None
        return (number - 1) * 100 + 1, number * 100, f"{number}{ending} century"
    start = int(value.rstrip("s"))
    if start < 1870 or (value.endswith("s") and start % 10 != 0):
        return None
    return start, start + (9 if value.endswith("s") else 0), value


@dataclass(frozen=True)
class MetadataTheme:
    medium: MediaType
    genres: tuple[int, ...]
    release: tuple[int, int, str] | None
    language: str | None
    country: str | None
    media_claim: bool
    audience: tuple[tuple[str, Filters], ...]

    @classmethod
    def parse(cls, claims, medium, today):
        if not isinstance(claims, list) or not 1 <= len(claims) <= 8:
            return None
        by_type = {}
        for claim in claims:
            if not isinstance(claim, dict) or set(claim) != {"type", "value"}:
                return None
            kind, value = claim["type"], claim["value"]
            if kind not in CLAIM_TYPES or not isinstance(value, str) or len(value) > 30:
                return None
            by_type.setdefault(kind, []).append(value.strip())
        if any(len(values) > (3 if kind == "genre" else 1) for kind, values in by_type.items()):
            return None
        first = {kind: values[0] for kind, values in by_type.items()}
        genre_ids = {label.casefold(): key for key, label in vocab.genre_names(medium).items()}
        genres = tuple(genre_ids.get(label.casefold()) for label in by_type.get("genre", ()))
        release = release_period(first.get("release"))
        language = first.get("language", "").lower() or None
        country = first.get("country", "").upper() or None
        media = first.get("media")
        rating, reach = first.get("rating"), first.get("popularity")
        if (None in genres or len(set(genres)) != len(genres)
                or "release" in first and (not release or release[0] > today.year)
                or "language" in first and not re.fullmatch(r"[a-z]{2}", language or "")
                or "country" in first and not re.fullmatch(r"[A-Z]{2}", country or "")
                or "media" in first and media != medium.value
                or "rating" in first and rating != "acclaimed"
                or "popularity" in first and reach not in {"gems", "popular"}):
            return None
        audience = []
        for mode in filter(None, (rating, reach)):
            spec = {"mode": mode, "genres_all": genres, "language": language, "country": country}
            if release:
                spec.update(year_from=release[0], year_to=release[1])
            compiled = composed.theme_filters(spec, medium, today, lambda _: None)
            if compiled is None:
                return None
            audience.append((mode, compiled[0]))
        return cls(medium, genres, release, language, country, media is not None, tuple(audience))

    def failures(self, item: Candidate | None, today: date) -> list[str]:
        if item is None:
            return ["metadata_unavailable"]
        failures = []
        if item.key.media_type is not self.medium:
            failures.append("media_type_mismatch")
        if self.genres and not set(self.genres).issubset(item.genre_ids):
            failures.append("genre_mismatch" if item.genre_ids else "genre_unknown")
        released = None
        if self.release or any(mode == "gems" for mode, _ in self.audience):
            try:
                released = date.fromisoformat(item.release_date or "")
            except ValueError:
                failures.append("release_date_unknown")
        if self.release:
            if released and not self.release[0] <= released.year <= self.release[1]:
                failures.append("release_period_mismatch")
        if self.language and self.language != item.original_language:
            failures.append("original_language_mismatch" if item.original_language else "original_language_unknown")
        if self.country and self.country not in item.countries:
            failures.append("country_of_origin_mismatch" if item.countries else "country_of_origin_unknown")
        for mode, ratings in self.audience:
            if not math.isfinite(item.vote_average):
                failures.append("rating_unavailable")
            elif item.vote_average < ratings.rating_min:
                failures.append("rating_below_floor")
            if item.vote_count < ratings.votes_min:
                failures.append("audience_below_vote_floor")
            if ratings.votes_max is not None and item.vote_count > ratings.votes_max:
                failures.append("audience_above_vote_ceiling")
            if mode == "gems" and released and released.isoformat() > resolve_date(ratings.date_max, today):
                failures.append("release_too_recent_for_gems")
        return list(dict.fromkeys(failures))

    def claims(self):
        values = [("genre", vocab.genre_names(self.medium)[key]) for key in self.genres]
        if self.release:
            values.append(("release", self.release[2]))
        values += [(kind, value) for kind, value in (("language", self.language), ("country", self.country),
                   ("media", self.medium.value if self.media_claim else None)) if value]
        values += [("rating" if mode == "acclaimed" else "popularity", mode) for mode, _ in self.audience]
        return [{"type": kind, "value": value} for kind, value in values]

    def label(self):
        parts = [AUDIENCE_LABELS[mode] for mode, _ in self.audience]
        genre = " & ".join(vocab.genre_names(self.medium)[key] for key in self.genres)
        parts.append(" ".join(filter(None, (genre, self.medium.noun))))
        if self.release:
            parts.append(self.release[2])
        if self.language:
            name = vocab.LANGUAGE_ADJ.get(self.language, self.language).removesuffix("-Language")
            parts.append(f"{name}-language")
        if self.country:
            name = vocab.COUNTRY_ADJ.get(self.country, self.country)
            parts.append(f"{name} origin")
        return " · ".join(parts)


@dataclass(frozen=True)
class MetadataPool:
    theme: MetadataTheme
    refs: tuple[str, ...]


def prequalify_pool(packet, facts, catalog_evidence, medium, today):
    """Offer one opaque cohort. Only the independent library year determines wire membership."""
    decades = {}
    for ref, story in packet.items():
        key = str(story.key)
        evidence = catalog_evidence.item(key)
        year = evidence[1].get("year") if evidence else None
        if type(year) is int and 1870 <= year <= today.year and key in facts:
            decades.setdefault(year // 10 * 10, []).append(ref)

    # The packet already reflects local eligibility and ranking. Break ties in packet order.
    for decade, cohort in sorted(decades.items(), key=lambda entry: -min(8, len(entry[1]))):
        if len(cohort) < 2:
            break
        refs = tuple(cohort[:8])
        items = [facts[str(packet[ref].key)] for ref in refs]
        claims = [{"type": "release", "value": f"{decade}s"}]
        shared_genres = set.intersection(*(set(item.genre_ids) for item in items))
        genres = vocab.genre_names(medium)
        genre = next((key for key in items[0].genre_ids if key in shared_genres and key in genres), None)
        if genre is not None:
            claims.append({"type": "genre", "value": genres[genre]})
        base = MetadataTheme.parse(claims, medium, today)
        if not base or any(base.failures(item, today) for item in items):
            continue

        # Optional refinements affect only the local label and validation. They never add or remove a wire ref.
        for kind, value in (("popularity", "gems"), ("rating", "acclaimed")):
            refined = MetadataTheme.parse(claims + [{"type": kind, "value": value}], medium, today)
            if refined and all(not refined.failures(item, today) for item in items):
                return MetadataPool(refined, refs)
        return MetadataPool(base, refs)
    return None


def supports_title_facts(text, medium, theme, *, metadata_only=False):
    """Screen recognizable catalog assertions in model copy against its declared requirements."""
    if any(pattern.search(text) for pattern in (titles._PLATFORM, AVAILABILITY_CLAIM)):
        return False
    text = re.sub(r"(?<=\w)-(?=language\b)", " ", text, flags=re.I)
    text = re.sub(r"\bnon-", "non ", text, flags=re.I)
    for match in titles._NATION_RE.finditer(text):
        languages, countries = titles._NATIONS[match.group(0).casefold()]
        if re.search(r"\b(?:non|not|excluding|except)\s+$", text[:match.start()], re.I):
            return False
        if re.match(r" language\b", text[match.end():], re.I):
            countries = ()
        elif countries:
            languages = ()
        if not theme or (theme.language not in languages and theme.country not in countries):
            return False
    catalog_headline = (FILM_WORDS if medium is MediaType.MOVIE else SERIES_WORDS).search(text)
    modes = {mode for mode, _ in theme.audience} if theme else set()
    patterns = ({mode: pattern for mode, (pattern, _) in titles._MODE_WORDS.items()}
                if metadata_only or catalog_headline else AUDIENCE_CLAIMS)
    for mode, pattern in patterns.items():
        if pattern.search(text) and mode not in modes:
            return False
    wrong_media = SERIES_WORDS if medium is MediaType.MOVIE else FILM_WORDS
    if wrong_media.search(text):
        return False
    if metadata_only or catalog_headline:
        genres = set(theme.genres) if theme else set()
        for pattern, movies, series in titles._GENRE_WORDS:
            if pattern.search(text) and not genres.intersection(movies if medium is MediaType.MOVIE else series):
                return False
    return True


def strip_verified_periods(text, release):
    """Remove only supported release expressions before screening arbitrary numbers in shelf copy."""
    def replace(match):
        word = match.group(0)
        start = titles._DECADE_WORDS.get(word.casefold())
        described = release_period(f"{start}s" if start else word)
        if (release and described and described[0] <= release[0] <= release[1] <= described[1]
                and not QUALIFIED_PERIOD.search(text[:match.start()])):
            return " "
        return f"{start}s" if start else word

    return COPY_PERIOD.sub(replace, text)
