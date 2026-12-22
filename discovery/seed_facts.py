"""Backfill pre-P14.4 seed metadata from normal typed detail cache entries only."""
from dataclasses import replace

from .tmdb import TMDBClient
from .vocab import genre_names


def cached_genres(client, key, year):
    path = f"/{key.media_type.tmdb_path}/{key.tmdb_id}"
    for extra in ({"append_to_response": "external_ids,credits"}, {}):
        params = {"language": client.language, **extra}
        entry = client.store.cache_get(TMDBClient.cache_key(path, params), client.clock.time())
        if not entry:
            continue
        row = entry[0]
        if not isinstance(row, dict) or row.get("id") != key.tmdb_id:
            continue
        date = row.get("release_date" if key.media_type.tmdb_path == "movie" else "first_air_date")
        if year and date and (not str(date)[:4].isdigit() or abs(int(str(date)[:4]) - year) > 1):
            return ()
        ids = row.get("genre_ids") or [g.get("id") for g in row.get("genres") or () if isinstance(g, dict)]
        known = genre_names(key.media_type)
        genres = tuple(g for g in ids if type(g) is int and g in known)
        if genres:
            return genres
    return ()


def with_genres(signals, client, seeds):
    found = {}
    for key, year in seeds:
        if key not in found and not signals.genres_of(key):
            genres = cached_genres(client, key, year)
            if genres:
                found[key] = genres
    return replace(signals, title_genres={**signals.title_genres, **found}) if found else signals
