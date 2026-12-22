"""Static TMDB vocabulary and human-readable phrasing used by recipe titles.

TMDB genre ids are stable but differ between movie and TV (e.g. Science Fiction 878
for movies vs Sci-Fi & Fantasy 10765 for TV). ``TMDBProvider.verify_genres`` compares
these tables with /genre/{type}/list during an authorized live check.
"""
from __future__ import annotations

from .model import MediaType

MOVIE_GENRES: dict[int, str] = {
    28: "Action", 12: "Adventure", 16: "Animation", 35: "Comedy", 80: "Crime",
    99: "Documentary", 18: "Drama", 10751: "Family", 14: "Fantasy", 36: "History",
    27: "Horror", 10402: "Music", 9648: "Mystery", 10749: "Romance",
    878: "Science Fiction", 10770: "TV Movie", 53: "Thriller", 10752: "War", 37: "Western",
}

TV_GENRES: dict[int, str] = {
    10759: "Action & Adventure", 16: "Animation", 35: "Comedy", 80: "Crime",
    99: "Documentary", 18: "Drama", 10751: "Family", 10762: "Kids", 9648: "Mystery",
    10763: "News", 10764: "Reality", 10765: "Sci-Fi & Fantasy", 10766: "Soap",
    10767: "Talk", 10768: "War & Politics", 37: "Western",
}

# Plural row phrases. Keeping these hand-written avoids awkward machine phrasing
# ("Science Fiction Movies Gems") and keeps titles faithful to the genre filter.
MOVIE_GENRE_PHRASE: dict[int, str] = {
    28: "Action Movies", 12: "Adventure Movies", 16: "Animated Movies", 35: "Comedies",
    80: "Crime Movies", 99: "Documentaries", 18: "Dramas", 10751: "Family Movies",
    14: "Fantasy Movies", 36: "History Films", 27: "Horror Movies", 10402: "Music Films",
    9648: "Mysteries", 10749: "Romance Movies", 878: "Sci-Fi Movies", 53: "Thrillers",
    10752: "War Movies", 37: "Westerns",
}
TV_GENRE_PHRASE: dict[int, str] = {
    10759: "Action & Adventure Series", 16: "Animated Series", 35: "Comedy Series",
    80: "Crime Series", 99: "Docuseries", 18: "Drama Series", 10751: "Family Series",
    10762: "Kids' Series", 9648: "Mystery Series", 10765: "Sci-Fi & Fantasy Series",
    10768: "War & Politics Series", 37: "Western Series",
}
# Short adjectival form used in "Underrated {X} Gems".
MOVIE_GENRE_ADJ: dict[int, str] = {
    28: "Action", 12: "Adventure", 16: "Animated", 35: "Comedy", 80: "Crime", 99: "Documentary",
    18: "Drama", 10751: "Family", 14: "Fantasy", 36: "Historical", 27: "Horror", 10402: "Music",
    9648: "Mystery", 10749: "Romance", 878: "Sci-Fi", 53: "Thriller", 10752: "War", 37: "Western",
}
TV_GENRE_ADJ: dict[int, str] = {
    10759: "Action & Adventure", 16: "Animated", 35: "Comedy", 80: "Crime", 99: "Documentary",
    18: "Drama", 10751: "Family", 9648: "Mystery", 10765: "Sci-Fi & Fantasy", 10768: "War & Politics",
    37: "Western",
}

# Genres excluded from general-purpose rows unless a recipe asks for them explicitly.
MOVIE_NOISE_GENRES = frozenset({10770})                      # TV Movie
TV_NOISE_GENRES = frozenset({10763, 10764, 10766, 10767})    # News, Reality, Soap, Talk

# TMDB discover/tv with_type values (observed mapping; TMDB's reference page lists
# only the numbers). 0 Documentary, 1 News, 2 Miniseries, 3 Reality, 4 Scripted,
# 5 Talk Show, 6 Video. Only used as an optional server-side hint.
TV_TYPE_SCRIPTED_OR_MINISERIES = "2|4"

# Release types for discover/movie with_release_type (documented 1-6).
RELEASE_PREMIERE, RELEASE_LIMITED, RELEASE_THEATRICAL, RELEASE_DIGITAL, RELEASE_PHYSICAL, RELEASE_TV = 1, 2, 3, 4, 5, 6

LANGUAGE_ADJ: dict[str, str] = {
    "ko": "Korean", "ja": "Japanese", "fr": "French", "es": "Spanish-Language", "it": "Italian",
    "de": "German", "hi": "Hindi", "zh": "Chinese-Language", "da": "Danish", "sv": "Swedish",
    "no": "Norwegian", "fa": "Persian-Language", "pt": "Portuguese-Language", "tr": "Turkish",
    "th": "Thai", "pl": "Polish", "en": "English-Language",
}
COUNTRY_ADJ: dict[str, str] = {
    "GB": "British", "KR": "Korean", "JP": "Japanese", "FR": "French", "ES": "Spanish",
    "DE": "German", "IT": "Italian", "IN": "Indian", "DK": "Danish", "SE": "Swedish",
    "AU": "Australian", "CA": "Canadian", "MX": "Mexican", "BR": "Brazilian", "TR": "Turkish",
}


def genre_names(media_type: MediaType) -> dict[int, str]:
    return MOVIE_GENRES if media_type is MediaType.MOVIE else TV_GENRES


def genre_phrase(media_type: MediaType, genre_id: int) -> str:
    table = MOVIE_GENRE_PHRASE if media_type is MediaType.MOVIE else TV_GENRE_PHRASE
    return table[genre_id]


def genre_adj(media_type: MediaType, genre_id: int) -> str:
    table = MOVIE_GENRE_ADJ if media_type is MediaType.MOVIE else TV_GENRE_ADJ
    return table[genre_id]


def noise_genres(media_type: MediaType) -> frozenset[int]:
    return MOVIE_NOISE_GENRES if media_type is MediaType.MOVIE else TV_NOISE_GENRES


def decade_label(decade: int) -> str:
    return f"{decade}s"
