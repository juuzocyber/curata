"""Select official, first-look trailers from an identity-checked TMDB response."""
from datetime import date
import re

from discovery.model import MediaType


_KEYS = {"YouTube": re.compile(r"[A-Za-z0-9_-]{11}"), "Vimeo": re.compile(r"[1-9][0-9]{4,11}")}
_LANGUAGE = re.compile("[a-z]{2}")
_SKIP = re.compile(
    r"\b(?:recap|spoilers?|ending|behind the scenes|red band|reaction|breakdown|explained|"
    r"deleted scenes?|sneak peek|blooper[s]?|aftershow|review|teaser)\b", re.I)
_FIRST = re.compile(r"\b(?:(?:season|series|s)\s*0?1|season one|first season)\b", re.I)
_LATER = re.compile(
    r"\b(?:seasons?|s\s*\d+|series\s*\d+|part\s*[\divx]+|finale?|chapter\s*\d+|"
    r"vol(?:ume)?\.?\s*\d+|return[s]?|new episodes?|temporada|saison|staffel|stagione)\b", re.I)


def languages(preferred, original):
    """One bounded language list for both the TMDB request and selection."""
    return tuple(dict.fromkeys(code for code in (preferred, "en", original)
                               if isinstance(code, str) and _LANGUAGE.fullmatch(code)))


def _date(value):
    try:
        return date.fromisoformat(value[:10]) if isinstance(value, str) else None
    except ValueError:
        return None


def select(raw, key, allowed):
    videos = raw.get("videos")
    if not isinstance(videos, dict) or videos.get("id", key.tmdb_id) != key.tmdb_id:
        return []
    results = videos.get("results")
    if not isinstance(results, list):
        return []
    premiere = _date(raw.get("first_air_date"))
    choices = {}
    for video in results:
        if not isinstance(video, dict) or video.get("type") != "Trailer" or video.get("official") is not True:
            continue
        site, code = video.get("site"), video.get("key")
        lang, name = video.get("iso_639_1"), video.get("name")
        if (not isinstance(site, str) or site not in _KEYS or not isinstance(code, str)
                or not _KEYS[site].fullmatch(code) or lang not in allowed
                or not isinstance(name, str) or not name.strip() or _SKIP.search(name)):
            continue
        first = False
        if key.media_type is MediaType.SERIES:
            # A series-level result may still advertise the latest season.
            first = bool(_FIRST.search(name))
            published = _date(video.get("published_at"))
            if _LATER.search(_FIRST.sub("", name)):
                continue
            if not first and (not published or not premiere or (published - premiere).days > 120):
                continue
        size = video.get("size")
        score = (first, "official" in name.casefold(), min(size, 2160) if type(size) is int else 0)
        bucket = lang, site
        if bucket not in choices or score > choices[bucket][0]:
            choices[bucket] = score, code
    # Only return validated identifiers. Never forward publisher URLs, markup or labels.
    return [dict(site=site, key=choices[lang, site][1], language=lang)
            for lang in allowed for site in ("Vimeo", "YouTube") if (lang, site) in choices]
