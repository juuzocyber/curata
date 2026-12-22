"""Versioned, credential-free dashboard draft schema."""

from copy import deepcopy
import math
import re
from urllib.parse import urlsplit
from uuid import uuid4

from discovery import vocab
from discovery.model import MediaType
from discovery.recipes import LIBRARY

SCHEMA = 1
KEY = re.compile(r"[a-z0-9][a-z0-9-]{0,63}\Z")
MEDIA_ID = re.compile(r"(?:tt[0-9]{5,12}|tmdb:[1-9][0-9]{0,11})\Z")
ART_PATH = re.compile(r"/[a-zA-Z0-9_-]+\.(?:jpg|png|webp)\Z")
KINDS = ("movie", "series")
MODES = ("manual", "rules", "fixed", "dynamic", "auto", "ai", "tracker", "pinned", "inherit", "guided", "pool", "seed")
GROUP_DEFAULTS = {
    "policy": "manual", "hours": 12, "media": ["movie", "series"], "behavior": "dynamic", "intent": "",
    "strategy_preferences": {}, "prefer_watched_seed": False,
}
DISCOVERY_DEFAULTS = {
    "target": 10, "minimum": 5, "source": "metadata", "engine": "standard", "balance": 50,
    "title_popularity": 50, "variation": 50,
    "supplement_with_standard": True, "ai_minimum": 0, "ai_editorial": False,
    "exclude_watched": True, "exclude_started_series": False, "exclude_in_progress_movies": False,
    "rotate_names": True, "duplicates": "avoid", "repetition": 3,
    "genres": [], "exclude_genres": [], "fixed_interests": [], "language": "", "country": "",
    "rating": None, "rating_max": None, "year_from": None, "year_to": None, "availability": "",
    "providers": [], "region": "US", "instruction": "", "runtime_min": None, "runtime_max": None,
    "keywords": [],
    # P13: composition preferences. Group defaults keep the earlier behaviour; a shelf inherits until it overrides.
    "media_balance": "personalized", "include_anime": True,
}
SETTINGS = {**GROUP_DEFAULTS, **DISCOVERY_DEFAULTS}
MEDIA_BALANCES = ("personalized", "balanced", "western")
INHERIT = "inherit"      # a shelf value meaning "use the group's setting" (stored as no override)
INHERITABLE = frozenset({"media_balance", "include_anime", "title_popularity"})
MAX_SHELF_TITLES = 50


def effective_minimum(options):
    """The preferred minimum, never above the target. Generation is best effort: Curata tries other themes when one
    finds fewer titles than this, then keeps the fullest faithful shelf. It never blocks publication."""
    return min(options["minimum"], options["target"])
MIN_INTERVAL_SECONDS = 60
MAX_INTERVAL_SECONDS = 365 * 24 * 3600
RECIPE_NAMES = {
    "popular": "Popular", "trending": "Trending", "hidden_gems": "Hidden gems",
    "world_cinema": "World cinema", "top_rated_decade": "Highest-rated by decade",
    "new_releases": "New releases", "genre_essentials": "Genre essentials",
    "top_picks": "Top picks for you", "more_like": "More like your favorites",
    "theme": "Keyword themes", "anime": "Anime", "studio": "Studio spotlight",
    "actor": "Cast spotlight", "director": "Director spotlight", "composed": "Custom filters",
    "upcoming": "Coming soon", "rediscovered": "Rediscover an era", "crowd_pleasers": "Audience favorites",
}
GENRE_LABELS = vocab.TV_GENRES | vocab.MOVIE_GENRES | {10764: "Reality TV", 10767: "Talk Shows"}
GENRE_LIMIT = 12


class InputError(ValueError):
    pass


def obj(value):
    if not isinstance(value, dict):
        raise InputError("Enter a valid configuration.")
    return value


def string(value, label, maximum, *, minimum=0, pattern=None):
    if not isinstance(value, str):
        raise InputError(f"Enter a valid {label}.")
    value = value.strip()
    if not minimum <= len(value) <= maximum or (pattern and not pattern.fullmatch(value)):
        raise InputError(f"Enter a valid {label}.")
    return value


def choice(value, allowed, label):
    if not isinstance(value, str) or value not in allowed:
        raise InputError(f"Choose a valid {label}.")
    return value


def number(value, label, low, high, *, integer=True):
    kinds = (int,) if integer else (int, float)
    if type(value) not in kinds or not low <= value <= high or not math.isfinite(value):
        raise InputError(f"{label} must be between {low} and {high}.")
    return value


def sequence(value, limit, label):
    if not isinstance(value, list) or len(value) > limit:
        raise InputError(f"Choose at most {limit} {label}.")
    return value


def unique(values):
    return list(dict.fromkeys(values))


def setting(key, value):
    if key == "strategy_preferences":
        value = obj(value)
        allowed = {"watched", "genres", "creators", "hidden_gems", "exploration"}
        if not value.keys() <= allowed:
            raise InputError("Choose a supported recommendation preference.")
        return {name: choice(level, ("more", "balanced", "less"), "recommendation preference")
                for name, level in value.items() if level != "balanced"}
    if key in ("genres", "exclude_genres", "fixed_interests"):
        ids = [number(i, "Genre ID", 1, 99999) for i in sequence(value, GENRE_LIMIT, "genres")]
        if not set(ids) <= GENRE_LABELS.keys():
            raise InputError("Choose a genre from the list.")
        return unique(ids)
    if key == "providers":
        return unique([number(i, "Streaming provider ID", 1, 100000) for i in sequence(value, 12, "providers")])
    if key == "keywords":
        return list({card["id"]: card for card in map(subject_card, sequence(value, 12, "keywords"))}.values())
    if key == "media":
        options = [choice(i, KINDS, "media type") for i in sequence(value, 2, "media types")]
        if not options:
            raise InputError("Allow at least one media type per group.")
        return unique(options)
    enums = {
        "policy": ("static", "interval", "manual"), "source": ("metadata", "tracker", "adaptive"),
        "engine": ("standard", "ai"), "intent": ("", "for_you", "discover", "themed", "trending"),
        "behavior": ("keep", "fixed", "dynamic"),
        "duplicates": ("avoid", "strict", "allow"), "availability": ("", "flatrate", "free", "ads", "rent", "buy"),
        "media_balance": MEDIA_BALANCES,
    }
    if key in enums:
        return choice(value, enums[key], key)
    if key == "hours":
        hours = number(value, "Rotation interval in hours", MIN_INTERVAL_SECONDS / 3600,
                       MAX_INTERVAL_SECONDS / 3600, integer=False)
        return round(hours * 3600) / 3600
    if key in ("target", "minimum") and type(value) in (int, float) and value > MAX_SHELF_TITLES:
        value = MAX_SHELF_TITLES        # drafts saved before the 50-title limit keep the largest shelf available
    limits = {"target": (1, MAX_SHELF_TITLES), "minimum": (1, MAX_SHELF_TITLES), "ai_minimum": (0, MAX_SHELF_TITLES),
              "balance": (0, 100), "title_popularity": (0, 100),
              "variation": (0, 100), "repetition": (0, 6), "rating": (0, 10), "rating_max": (0, 10),
              "year_from": (1870, 2200), "year_to": (1870, 2200),
              "runtime_min": (1, 600), "runtime_max": (1, 600)}
    if key in limits:
        if value is None and key in {"rating", "rating_max", "year_from", "year_to", "runtime_min", "runtime_max"}:
            return None
        return number(value, key.replace("_", " ").capitalize(), *limits[key],
                      integer=key not in {"rating", "rating_max"})
    if key in ("exclude_watched", "exclude_started_series", "exclude_in_progress_movies", "rotate_names",
               "prefer_watched_seed", "supplement_with_standard", "ai_editorial", "include_anime"):
        if type(value) is not bool:
            raise InputError("Choose a valid on/off setting.")
        return value
    if key == "instruction":
        return string(value, "instruction", 1200)
    pattern = re.compile(r"[a-z]{2}" if key == "language" else r"[A-Z]{2}")
    return string(value, key, 2, minimum=2, pattern=pattern) if value or key == "region" else ""


def check_range(options):
    # A preferred minimum above the target simply means "the target" (effective_minimum); it is never an error.
    for low, high in (("rating", "rating_max"), ("year_from", "year_to")):
        if options[low] is not None and options[high] is not None and options[low] > options[high]:
            raise InputError("The upper limit must be at least the lower limit.")
    if options.get("runtime_min") is not None and options.get("runtime_max") is not None:
        if options["runtime_min"] > options["runtime_max"]:
            raise InputError("The maximum runtime must be at least the minimum runtime.")


def subject_card(value):
    value = obj(value)
    return {"id": number(value.get("id"), "Selection ID", 1, 999999999999),
            "name": string(value.get("name"), "selection name", 160, minimum=1)}


def art_url(value):
    if not isinstance(value, str) or len(value) > 300:
        return ""
    if re.fullmatch(r"/assets/posters/[a-z0-9-]+\.jpg", value):
        return value
    try:
        url = urlsplit(value)
        if (url.scheme == "https" and url.netloc in {"image.tmdb.org", "images.metahub.space"}
                and not url.query and not url.fragment and re.fullmatch(r"/[a-zA-Z0-9_/.-]+", url.path)):
            return value
    except ValueError:
        pass
    return ""


def media_card(item, kind, *, strict=True):
    item = obj(item)
    identity = item.get("id") or ""
    if strict:
        identity = string(identity, "media identity", 20, minimum=1, pattern=MEDIA_ID)
        if item.get("type", kind) != kind:
            raise InputError("Select titles that match this catalog’s media type.")
    name = string(item.get("name") or "Untitled", "media title", 250, minimum=1)
    release = str(item.get("year") or item.get("releaseInfo") or "")[:12]
    return {"id": identity, "type": kind, "name": name, "year": release, "poster": art_url(item.get("poster"))}


def normalize(data):
    data = obj(data)
    if data.get("schema") != SCHEMA:
        raise InputError("This draft uses an unsupported schema version.")
    seen = set()

    def key(value):
        value = string(value, "catalog or group identifier", 64, minimum=1, pattern=KEY)
        if value in seen:
            raise InputError("Groups and catalogs need distinct identities.")
        seen.add(value)
        return value

    groups = []
    total = 0
    for group in sequence(data.get("groups"), 64, "homepage entries"):
        group = obj(group)
        standalone = group.get("standalone", False)
        if type(standalone) is not bool:
            raise InputError("Choose a valid homepage entry.")
        options = obj(group.get("settings", {}))
        legacy_rules = "title_popularity" not in options
        options = {k: setting(k, options[k]) if k in options else deepcopy(v) for k, v in SETTINGS.items()}
        check_range(options)
        current = {"id": key(group.get("id")), "name": string(group.get("name"), "group name", 100, minimum=1),
                   "settings": options, "rows": []}
        if standalone:
            current["standalone"] = True
            if not isinstance(group.get("rows"), list) or len(group["rows"]) != 1:
                raise InputError("A standalone shelf must have exactly one catalog.")
        for row in sequence(group.get("rows"), 16, "catalogs per group"):
            row = obj(row)
            kind = choice(row.get("type"), options["media"], "media type allowed by this group")
            overrides = obj(row.get("overrides", {}))
            overrides = {k: setting(k, overrides[k]) for k in DISCOVERY_DEFAULTS
                         if k in overrides and not (k in INHERITABLE and overrides[k] == INHERIT)}
            check_range(options | overrides)
            recipe = choice(row.get("recipe", "popular"), RECIPE_NAMES, "discovery recipe")
            if MediaType(kind) not in LIBRARY[recipe].media_types:
                raise InputError("Choose a recipe that supports this catalog’s media type.")
            items = {}
            for raw in sequence(row.get("items", []), 100, "manual or pinned titles per catalog"):
                card = media_card(raw, kind)
                items[card["id"]] = card
            pool = unique([choice(entry, RECIPE_NAMES, "theme recipe")
                           for entry in sequence(row.get("pool", []), 12, "theme recipes")])
            if any(MediaType(kind) not in LIBRARY[entry].media_types for entry in pool):
                raise InputError("Each theme must support this catalog’s media type.")
            mode = choice(row.get("mode"), MODES, "catalog mode")
            if mode == "pool" and not pool:
                raise InputError("Choose at least one theme for this shelf’s rotation.")
            result = {
                "id": key(row.get("id")), "type": kind,
                "name": string(row.get("name", ""), "catalog name", 100),
                "mode": mode,
                "recipe": recipe, "overrides": overrides, "items": list(items.values()),
                "theme": string(row.get("theme", ""), "pinned theme name", 160),
            }
            if mode == "rules" and recipe == "composed":
                # Older rule shelves chose a fixed recipe from the balance slider. Keep its
                # eligibility on read and across saves, even if the owner changes either slider.
                if "rule_mode" in row:
                    result["rule_mode"] = choice(row["rule_mode"], ("popular", "acclaimed", "gems"), "rule mode")
                elif legacy_rules:
                    level = overrides.get("balance", options["balance"])
                    result["rule_mode"] = "popular" if level < 34 else "gems" if level > 66 else "acclaimed"
            position_pinned = row.get("position_pinned", False)
            if type(position_pinned) is not bool:
                raise InputError("Choose whether the shelf position is pinned.")
            if position_pinned:
                result["position_pinned"] = True
            if pool:
                result["pool"] = pool
            if row.get("subject") is not None:
                if mode != "seed" and recipe not in {"actor", "director", "studio"}:
                    raise InputError("Choose a shelf that supports a title, person, or studio selection.")
                result["subject"] = subject_card(row["subject"])
            if row.get("schedule") is not None:
                schedule = obj(row["schedule"])
                result["schedule"] = {key: setting(key, schedule.get(key)) for key in ("policy", "hours")}
            if "kept_theme" in row:
                from .kept_themes import validate
                result["kept_theme"] = validate(result, options | overrides, obj(row["kept_theme"]))
            current["rows"].append(result)
            total += 1
        if "theme_media" in group:
            if "theme_mix" not in group:
                raise InputError("Choose a custom shelf mix before setting media by genre.")
            if media := obj(group["theme_media"]):
                current["theme_media"] = dict(media)
        if "theme_mix" in group:
            from .theme_mix import assign
            assign(current, group["theme_mix"])
            current["theme_mix"] = dict(group["theme_mix"])
        groups.append(current)
    if sum(not group.get("standalone") for group in groups) > 16:
        raise InputError("A homepage supports up to 16 groups.")
    if total > 64:
        raise InputError("A homepage supports up to 64 catalogs.")
    return {"schema": SCHEMA, "groups": groups}


def empty():
    return {"schema": SCHEMA, "groups": []}


def new_id(prefix):
    return f"{prefix}-{uuid4().hex}"


def blank_group(name, rows=(), **settings):
    return {"id": new_id("g"), "name": name, "settings": deepcopy(SETTINGS) | settings, "rows": list(rows)}


def blank_row(kind, *, name="", mode="dynamic", recipe="popular", items=()):
    return {"id": new_id("r"), "type": kind, "name": name, "mode": mode, "recipe": recipe,
            "items": list(items), "theme": "", "overrides": {}}


def catalog_options():
    return {
        "defaults": deepcopy(SETTINGS), "overrides": list(DISCOVERY_DEFAULTS), "modes": MODES,
        "media_balances": list(MEDIA_BALANCES),
        "genre_limit": GENRE_LIMIT,
        "interval": {"min_seconds": MIN_INTERVAL_SECONDS, "max_seconds": MAX_INTERVAL_SECONDS},
        "recipes": [{"id": key, "name": name, "types": sorted(t.value for t in LIBRARY[key].media_types)}
                    for key, name in RECIPE_NAMES.items()],
        "genres": sorted([{
            "id": key, "name": name,
            "media": [kind.value for kind in MediaType if key in vocab.genre_names(kind)],
        } for key, name in GENRE_LABELS.items()], key=lambda x: x["name"]),
    }
