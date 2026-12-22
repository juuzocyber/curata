"""Composable, provider-neutral filters.

A :class:`Filters` value is a conjunction of constraints. ``a & b`` is the logical
AND of both (stricter); ``Filters.satisfiable`` reports contradictions such as
``year >= 2010 and year <= 2000`` before any request is spent.

Set-valued constraints use conjunctive normal form: ``genres`` is a tuple of
OR-clauses that must all hold, so ``(Sci-Fi OR Fantasy) AND Thriller`` is
``(frozenset({878, 14}), frozenset({53}))``. Merging two filters concatenates the
clauses, which is exactly logical AND (an intersection of OR-sets would not be).

Dates are ISO strings or relative tokens ``@+N`` / ``@-N`` (days from the generation
date), resolved with :func:`resolve_date`. Relative tokens keep source query cache
aliases stable across days.

Every constraint that can be checked on a list item is also re-checked locally by
:meth:`Filters.matches`, so correctness never depends on the provider honouring a
server-side parameter. Constraints that list items cannot prove (keywords,
companies, people, movie runtime/country without enrichment) must be expressible
server-side; :mod:`discovery.tmdb` refuses to compile them otherwise.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Iterable

from .model import Candidate, MediaKey

Clauses = tuple[frozenset[int], ...]


def resolve_date(value: str | None, today: date) -> str | None:
    if value is None:
        return None
    if value.startswith("@"):
        return (today + timedelta(days=int(value[1:]))).isoformat()
    date.fromisoformat(value)  # validate
    return value


def rel(days: int) -> str:
    return f"@{days:+d}"


def year_start(year: int) -> str:
    return f"{year:04d}-01-01"


def year_end(year: int) -> str:
    return f"{year:04d}-12-31"


def _norm_clauses(clauses: Iterable[Iterable[int]]) -> Clauses:
    """Deduplicate, drop empty clauses' owners, and apply absorption (A ∧ (A ∨ B) = A)."""
    unique = {frozenset(int(x) for x in clause) for clause in clauses}
    if frozenset() in unique:
        raise ValueError("An empty OR-clause can never be satisfied")
    kept = [c for c in unique if not any(other < c for other in unique)]
    return tuple(sorted(kept, key=lambda c: (len(c), sorted(c))))


def all_of(*ids: int) -> Clauses:
    return _norm_clauses([[i] for i in ids])


def any_of(*ids: int) -> Clauses:
    return _norm_clauses([ids]) if ids else ()


def _max(a, b):
    return b if a is None else a if b is None else max(a, b)


def _min(a, b):
    return b if a is None else a if b is None else min(a, b)


def _intersect(a: frozenset[str], b: frozenset[str]) -> frozenset[str] | None:
    """Intersect OR-sets of single-valued attributes. Empty means 'unconstrained'."""
    if not a:
        return b
    if not b:
        return a
    return a & b  # may be empty -> unsatisfiable (reported by satisfiable())


@dataclass(frozen=True, slots=True)
class Filters:
    genres: Clauses = ()
    genres_none: frozenset[int] = frozenset()
    date_min: str | None = None
    date_max: str | None = None
    languages: frozenset[str] = frozenset()      # original language, any of
    countries: frozenset[str] = frozenset()      # origin country, any of
    languages_none: frozenset[str] = frozenset()  # local only (discover has no exclusion parameter)
    rating_min: float | None = None
    rating_max: float | None = None
    votes_min: int | None = None
    votes_max: int | None = None
    popularity_min: float | None = None          # local only (TMDB discover has no popularity filter)
    popularity_max: float | None = None
    runtime_min: int | None = None               # server-side; verified locally only when enriched
    runtime_max: int | None = None
    keywords: Clauses = ()                        # server-side only
    keywords_none: frozenset[int] = frozenset()
    companies: Clauses = ()                       # server-side only
    people: Clauses = ()                          # server-side only (cast or crew)
    exclude: frozenset[MediaKey] = frozenset()   # explicit/watched/already-used titles
    require_artwork: bool = True
    _contradiction: bool = field(default=False, repr=False)

    def __and__(self, other: "Filters") -> "Filters":
        languages = _intersect(self.languages, other.languages)
        countries = _intersect(self.countries, other.countries)
        contradiction = self._contradiction or other._contradiction
        if (self.languages and other.languages and not languages) or (
            self.countries and other.countries and not countries
        ):
            contradiction = True
        return Filters(
            genres=_norm_clauses(self.genres + other.genres),
            genres_none=self.genres_none | other.genres_none,
            date_min=_max_date(self.date_min, other.date_min),
            date_max=_min_date(self.date_max, other.date_max),
            languages=languages or frozenset(),
            countries=countries or frozenset(),
            languages_none=self.languages_none | other.languages_none,
            rating_min=_max(self.rating_min, other.rating_min),
            rating_max=_min(self.rating_max, other.rating_max),
            votes_min=_max(self.votes_min, other.votes_min),
            votes_max=_min(self.votes_max, other.votes_max),
            popularity_min=_max(self.popularity_min, other.popularity_min),
            popularity_max=_min(self.popularity_max, other.popularity_max),
            runtime_min=_max(self.runtime_min, other.runtime_min),
            runtime_max=_min(self.runtime_max, other.runtime_max),
            keywords=_norm_clauses(self.keywords + other.keywords),
            keywords_none=self.keywords_none | other.keywords_none,
            companies=_norm_clauses(self.companies + other.companies),
            people=_norm_clauses(self.people + other.people),
            exclude=self.exclude | other.exclude,
            require_artwork=self.require_artwork or other.require_artwork,
            _contradiction=contradiction,
        )

    def excluding(self, keys: Iterable[MediaKey]) -> "Filters":
        return replace(self, exclude=self.exclude | frozenset(keys))

    def resolved(self, today: date) -> "Filters":
        return replace(self, date_min=resolve_date(self.date_min, today), date_max=resolve_date(self.date_max, today))

    def satisfiable(self, today: date | None = None) -> bool:
        if self._contradiction:
            return False
        for low, high in (
            (self.rating_min, self.rating_max), (self.votes_min, self.votes_max),
            (self.popularity_min, self.popularity_max), (self.runtime_min, self.runtime_max),
        ):
            if low is not None and high is not None and low > high:
                return False
        if self.date_min and self.date_max:
            if today is None and (self.date_min.startswith("@") != self.date_max.startswith("@")):
                return True  # cannot decide mixed absolute/relative dates without a reference date
            ref = today or date(2000, 1, 1)
            if resolve_date(self.date_min, ref) > resolve_date(self.date_max, ref):
                return False
        if self.languages and self.languages <= self.languages_none:
            return False
        required = {next(iter(c)) for c in self.genres if len(c) == 1}
        if required & self.genres_none:
            return False
        if any(clause <= self.genres_none for clause in self.genres):
            return False
        return True

    def matches(self, item: Candidate, today: date, *, runtime: int | None = None,
                countries: tuple[str, ...] | None = None) -> bool:
        """Local verification of everything a list item (plus optional enrichment) can prove."""
        if item.adult or item.key in self.exclude:
            return False
        if self.require_artwork and not item.has_artwork:
            return False
        genres = set(item.genre_ids)
        if any(not (clause & genres) for clause in self.genres):
            return False
        if genres & self.genres_none:
            return False
        if self.date_min or self.date_max:
            if not item.release_date:
                return False
            low = resolve_date(self.date_min, today)
            high = resolve_date(self.date_max, today)
            if (low and item.release_date < low) or (high and item.release_date > high):
                return False
        if self.languages and item.original_language not in self.languages:
            return False
        if item.original_language in self.languages_none:
            return False
        known_countries = countries if countries is not None else item.countries
        if self.countries and known_countries and not (set(known_countries) & self.countries):
            return False
        if self.rating_min is not None and item.vote_average < self.rating_min:
            return False
        if self.rating_max is not None and item.vote_average > self.rating_max:
            return False
        if self.votes_min is not None and item.vote_count < self.votes_min:
            return False
        if self.votes_max is not None and item.vote_count > self.votes_max:
            return False
        if self.popularity_min is not None and item.popularity < self.popularity_min:
            return False
        if self.popularity_max is not None and item.popularity > self.popularity_max:
            return False
        if runtime is not None:
            if self.runtime_min is not None and runtime < self.runtime_min:
                return False
            if self.runtime_max is not None and runtime > self.runtime_max:
                return False
        return True


def _max_date(a: str | None, b: str | None) -> str | None:
    return _date_pick(a, b, max)


def _min_date(a: str | None, b: str | None) -> str | None:
    return _date_pick(a, b, min)


def _date_pick(a, b, pick):
    if a is None:
        return b
    if b is None or a == b:
        return a
    if a.startswith("@") == b.startswith("@"):
        if a.startswith("@"):
            return rel(pick(int(a[1:]), int(b[1:])))
        return pick(a, b)
    raise ValueError("Cannot merge an absolute date bound with a relative one; resolve first")


EMPTY = Filters()
