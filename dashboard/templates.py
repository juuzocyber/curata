"""Editable starter and shelf templates backed by existing discovery recipes."""

from .draft import KINDS, SCHEMA, InputError, blank_group, blank_row, choice, normalize, obj, setting, string
from discovery import guided
from discovery.model import MediaType
from discovery.starter import apply_starter
from discovery.vocab import genre_names


def card(key, category, name, detail, recipe="popular", mode="inherit", media=("movie", "series"), **options):
    return {"id": key, "category": category, "name": name, "detail": detail, "recipe": recipe,
            "mode": mode, "media": media, **options}


LIBRARY = (
    card("surprise", "Personalized", "Surprise Me", "Curata chooses a different theme and matching titles.",
         "composed", "dynamic", settings={"source": "adaptive"}),
    card("top", "Personalized", "Top Picks for You", "Find titles using your cached watch preferences.",
         "top_picks", "tracker", requires="Synced viewing preferences"),
    card("for-you", "Personalized", "For You", "Use viewing preferences when available and rotate among different recommendation strategies.",
         "composed", "dynamic", settings={"source": "adaptive"}),
    card("watched", "Personalized", "Because You Watched…", "Rotate eligible watched titles or choose a specific seed.",
         "more_like", "seed", requires="Synced viewing preferences for automatic seeds"),
    card("scifi", "Genres and microgenres", "Science Fiction", "Explore stories tagged science fiction.",
         "composed", "fixed", ("movie",), settings={"genres": [878]}),
    card("mysteries", "Genres and microgenres", "Mysteries", "Explore titles in the mystery genre.",
         "composed", "fixed", settings={"genres": [9648]}),
    card("thrillers", "Genres and microgenres", "Thrillers", "Discover films in the thriller genre.",
         "composed", "fixed", ("movie",), settings={"genres": [53]}),
    card("gems", "Discovery", "Hidden Gems", "Find lesser-known, well-rated titles.", "hidden_gems", "dynamic"),
    card("shorter", "Discovery", "Movies Under Two Hours", "Keep the movie runtime below 120 minutes.",
         "composed", "fixed", ("movie",), settings={"runtime_max": 119}),
    card("era", "Discovery", "Rediscover an Era", "Revisit past decades through curated discovery.",
         "top_rated_decade", "guided", pool=("top_rated_decade", "rediscovered")),
    card("popular", "Discovery", "Popular Picks", "Refresh a stable selection of popular titles.", "popular", "fixed"),
    card("trending", "Trending and new", "Trending Now", "Keep the theme and refresh what's trending.", "trending", "fixed"),
    card("new", "Trending and new", "Recently Released", "Browse recently released titles in your region.", "new_releases", "fixed"),
    card("soon", "Trending and new", "Coming Soon", "Discover upcoming releases.", "upcoming", "fixed"),
    card("actor", "Actors, directors and studios", "Cast Spotlight", "Select an actor to build a shelf from their credits.", "actor", "fixed"),
    card("director", "Actors, directors and studios", "Director Spotlight", "Select a director to browse their films.",
         "director", "fixed", ("movie",)),
    card("studio", "Actors, directors and studios", "Studio Collection", "Select a production company.", "studio", "fixed"),
    card("world", "International", "International Cinema", "Explore films and series from different countries.", "world_cinema", "dynamic"),
    card("anime", "Anime", "Anime Discovery", "Explore Japanese animation with dedicated metadata rules.", "anime", "guided"),
    card("manual", "Manual collections", "Handpick a Collection", "Choose and order titles that stay fixed.", "popular", "pinned"),
    card("filters", "Custom filters", "Build Your Own Theme", "Choose filters or a pool of verified recipes.", "composed", "guided"),
    card("ai", "AI-guided discovery", "Describe a Theme", "Save theme guidance for an AI-enabled refresh.",
         "composed", "ai", requires="Saved OpenRouter preset", requires_ai=True),
    card("themed", "Custom filters", "Themed Discovery", "Choose a subject to explore across rotations.", "composed", "dynamic"),
    card("theme-pool", "Custom filters", "Choose Rotating Themes", "Rotate through a list of themes you select.", "composed", "pool"),
    card("fixed", "Custom filters", "Fixed Theme", "Keep the theme while the matching titles refresh.", "composed", "fixed"),
    card("custom", "Custom filters", "Custom Shelf", "Choose the behavior, discovery engine, and content rules.", "composed", "guided"),
)


GROUP_TEMPLATES = {
    "for-you": {"name": "For You", "description": "Mix recommendations shaped by your viewing history with new ways to explore your interests.", "count": 5, "hours": 4},
    "discover": {"name": "Discover", "description": "Explore lesser-known picks, different eras, and titles from around the world.", "count": 3, "hours": 12},
    "trending": {"name": "Trending & New", "description": "Keep familiar shelf names while trending and recently released titles refresh.", "count": 2, "hours": 24},
    "themed": {"name": "Themed Discovery", "description": "Pick one interest. Curata explores different angles while keeping every shelf within it.", "count": 3, "hours": 12},
    "collections": {"name": "Collections", "description": "Start a static group for titles you choose and arrange yourself.", "count": 0, "policy": "static"},
    "custom": {"name": "Custom Group", "description": "Start empty and add and configure every shelf yourself.", "count": 0, "policy": "manual"},
}

INTERESTS = {
    "anime": {"name": "Anime", "settings": {"genres": [16], "language": "ja"}},
    "korean": {"name": "Korean Cinema", "settings": {"country": "KR"}},
    "horror": {"name": "Horror", "settings": {"genres": [27]}, "media": ["movie"]},
    "scifi": {"name": "Science Fiction", "settings": {"genres": [878]}, "media": ["movie"]},
}


def make_group(template, *, name="", count=None, media=None, policy=None, hours=None, interest=None, custom=None,
               trending_only=False):
    template = choice(template, GROUP_TEMPLATES, "group template")
    spec = GROUP_TEMPLATES[template]
    media = setting("media", media if media is not None else list(KINDS))
    policy = setting("policy", policy if policy is not None else spec.get("policy", "interval"))
    hours = setting("hours", hours if hours is not None else spec.get("hours", 12))
    count = spec["count"] if count is None else count
    if type(count) is not int or not (1 <= count <= 16 if spec["count"] else count == 0):
        raise InputError("Enter a valid number of shelves.")
    default_name = spec["name"]
    constraints = {}
    if template == "themed":
        interest = choice(interest, (*INTERESTS, "custom"), "group interest")
        if interest == "custom":
            constraints = {key: setting(key, value) for key, value in obj(custom or {}).items()
                           if key in {"genres", "language", "country"} and value}
            if not constraints:
                raise InputError("Choose a genre, language, or country for the group.")
        else:
            preset = INTERESTS[interest]
            default_name = preset["name"] + " Discovery"
            constraints = preset["settings"]
        genres = constraints.get("genres", [])
        if genres and any(not set(genres).intersection(genre_names(MediaType(kind))) for kind in media):
            raise InputError("Choose media supported by the selected genre.")
    kinds = [media[index % len(media)] for index in range(count)]
    shelves = [blank_row(kind, mode="inherit", recipe="composed") for kind in kinds]
    if template == "trending":
        labels = {"movie": "Movies", "series": "Series"}
        shelves = []
        for index, kind in enumerate(kinds):
            recent = not trending_only and index > 0 and index >= min(len(media), count - 1)
            shelves.append(blank_row(kind, mode="inherit", recipe="new_releases" if recent else "trending",
                                     name=("Recently Released " if recent else "Trending ") + labels[kind]
                                     if index < 2 or trending_only else ""))
    group_name = string(name, "group name", 100) or default_name
    defaults = guided.template(template) if template in guided.TEMPLATES else {}
    settings = defaults | constraints | {"policy": policy, "hours": hours, "media": media, "target": 10, "minimum": 5}
    if template == "trending":
        settings["behavior"] = "fixed"
    return blank_group(group_name, shelves, **settings)


def group_from_form(form):
    values = {key: form[key] for key in ("name", "count", "media", "policy", "hours", "interest", "custom") if key in form}
    if "reserve_seed" in form and type(form["reserve_seed"]) is not bool:
        raise InputError("Choose a valid seed preference.")
    group = make_group(form.get("template"), **values)
    return normalize({"schema": SCHEMA, "groups": [group]})["groups"][0]


def personalized():
    for_you = make_group("for-you")
    discover = make_group("discover")
    for_you["settings"]["strategy_preferences"] = {"creators": "more", "genres": "less"}
    for group in (for_you, discover):
        group["settings"]["exclude_in_progress_movies"] = True
    return apply_starter({"schema": SCHEMA, "groups": [for_you, discover, make_group("trending", trending_only=True)]})
