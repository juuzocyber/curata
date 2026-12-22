"""Optional starter homepage. All titles use public metadata, never tracker history."""

from .draft import blank_group, blank_row

MOVIES = (
    ("tt1160419", "Dune", 2021, "dune"),
    ("tt2543164", "Arrival", 2016, "arrival"),
    ("tt0816692", "Interstellar", 2014, "interstellar"),
    ("tt1856101", "Blade Runner 2049", 2017, "blade-runner"),
    ("tt1375666", "Inception", 2010, "inception"),
    ("tt0133093", "The Matrix", 1999, "matrix"),
    ("tt6751668", "Parasite", 2019, "parasite"),
    ("tt0102926", "The Silence of the Lambs", 1991, "silence"),
    ("tt1130884", "Shutter Island", 2010, "shutter-island"),
    ("tt0114369", "Se7en", 1995, "seven"),
    ("tt0110912", "Pulp Fiction", 1994, "pulp-fiction"),
    ("tt0468569", "The Dark Knight", 2008, "dark-knight"),
)
SERIES = (
    ("tt11280740", "Severance", 2022, "severance"),
    ("tt5753856", "Dark", 2017, "dark"),
    ("tt7366338", "Chernobyl", 2019, "chernobyl"),
    ("tt3581920", "The Last of Us", 2023, "last-of-us"),
    ("tt0903747", "Breaking Bad", 2008, "breaking-bad"),
    ("tt3032476", "Better Call Saul", 2015, "better-call-saul"),
)


def titles(kind):
    return [{"id": identity, "type": kind, "name": title, "year": str(year),
             "poster": f"/assets/posters/{slug}.jpg"}
            for identity, title, year, slug in (MOVIES if kind == "movie" else SERIES)]


def starter():
    movie, series = titles("movie"), titles("series")
    return {"schema": 1, "groups": [
        blank_group("Essentials", (
            blank_row("movie", name="Modern sci-fi essentials", mode="pinned", items=movie[:6]),
            blank_row("series", name="Series worth starting", mode="manual", items=series),
        ), policy="static", target=6),
        blank_group("Movie Discovery", (
            blank_row("movie", name="After dark", mode="manual", items=movie[6:]),
            blank_row("movie", mode="dynamic", recipe="hidden_gems"),
        ), policy="interval", hours=12, target=10),
        blank_group("Personalized Discovery", (
            blank_row("series", mode="tracker", recipe="top_picks"),
        ), policy="interval", hours=4),
    ]}
