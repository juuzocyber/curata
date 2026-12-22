"""Adapt dashboard shelves to the existing deterministic discovery strategies."""

from discovery.composed import canonical, compose_title
from discovery.engine import RecipeChoice
from discovery.model import MediaType
from discovery.strategist import GroupIntent
from discovery.vocab import genre_names

CURATED_ROTATIONS = ("hidden_gems", "world_cinema")


def composed(kind, **fields):
    params = canonical(fields)
    return RecipeChoice("composed", {**params, "title": compose_title(params, kind)})


def automatic_shelf(row, options):
    return row["mode"] in {"auto", "dynamic", "ai"} and options.get("rotate_names", True) and not row.get("subject")


def predefined_theme_pool(row):
    if row["mode"] in {"pool", "guided", "ai"} and row.get("pool"):
        return row["pool"]
    if row["mode"] == "dynamic" and row["recipe"] in CURATED_ROTATIONS:
        return [row["recipe"]]
    return []


def group_intent(settings):
    scope = {key: settings[key] for key in ("language", "country", "year_from", "year_to") if settings.get(key)}
    if settings.get("keywords"):
        scope["keywords"] = [keyword["name"] for keyword in settings["keywords"]]
    genres = settings.get("genres") or []
    if set(genres) == {16} and scope.get("language") == "ja":
        scope.pop("language")
        scope["anime"] = True
    elif genres:
        scope["genres_any"] = genres
    kind = settings.get("intent") or ("themed" if scope else
                                      "for_you" if settings["source"] in {"adaptive", "tracker"} else "discover")
    preferences = settings.get("strategy_preferences", {}) if kind == "for_you" else {}
    return GroupIntent(kind, scope if kind == "themed" else {},
                       strategy_preferences=preferences,
                       interests=tuple(settings.get("fixed_interests") or ()),
                       prefer_watched_seed=kind == "for_you" and settings.get("prefer_watched_seed", False))


def watched_choices(kind, signals, selected=None):
    if selected:
        return [RecipeChoice("more_like", {"seed": f"{kind.value}/{selected['id']}",
                                          "seed_title": selected["name"], "reason": "selected"})]
    eligible = {seed.key: seed.title for seed in signals.seeds if seed.key.media_type is kind
                and (seed.reason == "watched" or seed.key in signals.watched)}
    eligible.update({entry.key: entry.title for entry in signals.recent if entry.key.media_type is kind
                     and entry.key in signals.watched})
    return [RecipeChoice("more_like", {"seed": str(key), "seed_title": title, "reason": "watched"})
            for key, title in list(eligible.items())[:12]]


def automatic_choices(kind, options, signals, snapshot):
    discovery = options["balance"] / 100
    allowed = genre_names(kind)
    scope_genres = [g for g in options["genres"] if g in allowed]
    scope = {"language": options["language"], "country": options["country"], "discovery": discovery}
    scoped = bool(scope_genres or scope["language"] or scope["country"])
    choices = [] if scoped else [RecipeChoice(recipe) for recipe in (
        "hidden_gems", "world_cinema", "genre_essentials", "genre_blend", "top_rated_decade",
        "new_releases", "rediscovered", "theme", "composed",
    )]
    if not scoped and (kind is MediaType.SERIES or 16 in signals.top_genres(kind)):
        choices.append(RecipeChoice("anime"))
    preferred = list(dict.fromkeys([*options["fixed_interests"], *signals.top_genres(kind)]))
    preferred = [genre for genre in preferred if genre in allowed]
    usual = (53, 80, 878, 18, 9648, 35, 16, 27) if kind is MediaType.MOVIE else (9648, 80, 10765, 18, 35, 16)
    genres = [g for g in dict.fromkeys([*preferred, *usual]) if g in allowed and g not in options["exclude_genres"]]
    countries = sorted((c for c, score in signals.country_affinity.items() if score > 0),
                       key=lambda c: (-signals.country_affinity[c], c))[:2]
    for index, genre in enumerate(genres[:8]):
        if scope_genres == [genre]:
            continue  # The scope-wide variants already cover this genre.
        required = [genre]
        if len(scope_genres) == 1 and scope_genres[0] != genre:
            required.insert(0, scope_genres[0])
        params = {**scope, "genres_all": required, "genres_any": scope_genres if len(scope_genres) > 1 else []}
        choices.extend((composed(kind, mode="gems", **params), composed(kind, mode="recent", **params)))
        if kind is MediaType.MOVIE:
            choices.append(composed(kind, mode="balanced", runtime_max=119, **params))
        if countries and not (scope["country"] or scope["language"]):
            choices.append(composed(kind, mode="balanced", **(params | {"country": countries[index % len(countries)]})))
    if scoped:
        choices.extend(composed(kind, mode=mode, genres_any=scope_genres, **scope)
                       for mode in ("gems", "recent", "popular", "balanced", "acclaimed"))
        if kind is MediaType.MOVIE:
            choices.append(composed(kind, mode="balanced", genres_any=scope_genres, **scope, runtime_max=119))
        choices.extend(composed(kind, mode="balanced", genres_any=scope_genres, **scope, year_from=year, year_to=year + 9)
                       for year in (2000, 2010, 2020))
    if not scoped and not signals.empty:
        choices.append(RecipeChoice("top_picks"))
    affinities = (snapshot or {}).get("affinities", {}).get("long_term", {})
    for role, field in (("actor", "actors"), ("director", "directors")):
        if kind is MediaType.SERIES and role == "director":
            continue
        for item in affinities.get(field, [])[:3]:
            if item["score"] > 0 and str(item["key"]).isdigit():
                choices.append(RecipeChoice(role, {"person_id": int(item["key"]), "person": item["label"]}))
    return choices


def custom_choices(kind, options, guided):
    balance = options["balance"] / 100
    common = {"genres_any": [g for g in options["genres"] if g in genre_names(kind)],
              "language": options["language"], "country": options["country"],
              "keywords_any": [keyword["name"] for keyword in options.get("keywords", [])],
              "year_from": options["year_from"], "year_to": options["year_to"], "discovery": balance}
    modes = ("balanced", "gems", "recent", "popular") if guided else ("balanced",)
    return [composed(kind, mode=mode, **common) for mode in modes]
