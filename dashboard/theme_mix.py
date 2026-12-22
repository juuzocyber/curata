"""Plan Standard group interests without changing shelf settings or catalog IDs."""
from collections import Counter
from math import ceil

from discovery import vocab
from discovery.dynamic_shelves import Premise
from discovery.choice_model import ChoiceModel, GENRES
from discovery.model import MediaType
from discovery.vocab import genre_names
from .draft import GENRE_LABELS, InputError
from .themes import group_intent

MEDIA = {g: {kind.value for kind in MediaType if g in genre_names(kind) and g not in vocab.noise_genres(kind)}
         for g in GENRE_LABELS}
GENRE_CODES = frozenset(map(str, MEDIA))


def conflict(group):
    settings = group["settings"]
    if group.get("standalone") or group_intent(settings).kind not in ("for_you", "discover"):
        return "Shelf mix is available for For You and Discover groups."
    if settings["fixed_interests"]:
        return "Remove recurring interests to set exact shelf counts by genre."
    if settings["policy"] == "static" or not settings["rotate_names"] or settings["behavior"] != "dynamic":
        return "Choose automatic themes and allow theme changes to use a shelf mix."
    if settings["engine"] != "standard" or settings["ai_editorial"] or settings["instruction"]:
        return "Shelf mix needs Standard Discovery without instructions."
    return ""


def flexible(row, settings):
    opts = settings | row["overrides"]
    return (row["mode"] in ("inherit", "dynamic", "auto") and row["recipe"] == "composed"
            and not any(row.get(k) for k in ("name", "theme", "subject", "items", "pool", "instruction"))
            and row.get("schedule", {}).get("policy") != "static"
            and not {"genres", "exclude_genres"} & row["overrides"].keys()
            and opts["rotate_names"] and opts["engine"] == "standard"
            and not (opts["ai_editorial"] or opts["instruction"] or opts["fixed_interests"]))


def available(group):
    return [r for r in group["rows"] if flexible(r, group["settings"])] if not conflict(group) else []


def allowed(group):
    opts = group["settings"]
    return {g: kinds for g, kinds in MEDIA.items() if kinds and g not in opts["exclude_genres"]
            and (not opts["genres"] or g in opts["genres"])}


def media_choices(group, mix):
    """A missing choice leaves the genre free to use either compatible format."""
    media = group.get("theme_media", {})
    if not isinstance(media, dict) or not isinstance(mix, dict) or not media.keys() <= mix.keys():
        raise InputError("Choose media only for genres in your custom shelf mix.")
    for code, kind in media.items():
        if (code not in GENRE_CODES or kind not in ("movie", "series")
                or kind not in group["settings"]["media"] or kind not in MEDIA[int(code)]):
            raise InputError("Choose a media type supported by the genre and the group.")
    return media


def assign(group, mix):
    if reason := conflict(group):
        raise InputError(reason)
    rows = available(group)
    if not isinstance(mix, dict) or any(k not in GENRE_CODES or type(n) is not int
                                       or not 1 <= n <= 16 for k, n in mix.items()):
        raise InputError("Choose a genre and a whole number of shelves from 1 to 16.")
    if sum(mix.values()) > len(rows):
        raise InputError(f"Only {len(rows)} automatic shelves are available. Reduce the mix or add a shelf.")
    choices = allowed(group)
    counts = {int(k): n for k, n in mix.items()}
    for g in counts:
        if g not in choices:
            raise InputError(f"{GENRE_LABELS[g]} conflicts with the group’s content filters.")
    for code, kind in media_choices(group, mix).items():
        choices[int(code)] = {kind}
    for kind in ("movie", "series"):
        required = sum(n for g, n in counts.items() if choices[g] == {kind})
        capacity = sum(r["type"] == kind for r in rows)
        if required > capacity:
            raise InputError(f"This mix needs {required} {kind} {'shelf' if required == 1 else 'shelves'}. "
                             f"Only {capacity} available. Choose Auto, lower a count or add a {kind} shelf.")
    # In the reviewed library Westerns and family titles have much more
    # depth as movies. These preferences are stable across cache updates.
    movie_slots = sum(r["type"] == "movie" for r in rows)
    movie_only = sum(n for g, n in counts.items() if choices[g] == {"movie"})
    for g in (37, 10751):
        if g in counts and len(choices[g]) > 1 and movie_only + counts[g] <= movie_slots:
            choices[g] = {"movie"}
            movie_only += counts[g]
    return spread(rows, counts, choices)


def spread(rows, counts, allowed):
    """Take turns across the available slots, keeping enough compatible ones in reserve."""
    remaining = Counter(counts)
    remaining[0] = len(rows) - sum(counts.values())
    weights = remaining.copy()
    media = {**allowed, 0: {"movie", "series"}}
    result = {}
    previous = None
    for pos, row in enumerate(rows):
        available = Counter(r["type"] for r in rows[pos + 1:])

        def possible(g):
            if not remaining[g] or row["type"] not in media[g]:
                return False
            for kind in ("movie", "series"):
                needed = sum(n - (g == k) for k, n in remaining.items() if media[k] == {kind})
                if needed > available[kind]:
                    return False
            return True

        def priority(g):
            due = (pos + 1) * weights[g] - (weights[g] - remaining[g]) * len(rows)
            return (g == previous, -due, g == 0, g)

        chosen = min((g for g in remaining if possible(g)), key=priority, default=None)
        if chosen is None:
            raise InputError("This mix needs a different number of movie or series shelves. Adjust the genre counts.")
        if chosen:
            result[row["id"]] = chosen
        remaining[chosen] -= 1
        previous = chosen
    return result


def project(group):
    if "theme_mix" not in group:
        return group, {}
    plan = assign(group, group["theme_mix"])
    rows = [row | {"overrides": row["overrides"] | {"genres": [plan[row["id"]]]}}
            if row["id"] in plan else row for row in group["rows"]]
    return group | {"rows": rows}, plan


def interests(snapshot, model=None):
    scores = Counter()
    for entry in (snapshot or {}).get("affinities", {}).get("long_term", {}).get("genres", ()):
        kind, _, code = entry["key"].partition("/")
        if (code.isdigit() and kind in MEDIA.get(int(code), ()) and entry["score"] > 0
                and entry["titles"] >= 2):
            scores[int(code)] += entry["score"]
    if model and model.scope in ("themes", "both"):
        for g, feature in GENRES.items():
            # A single quiz option shouldn't turn into two genre suggestions.
            if g not in scores and g in (10762, 10759, 10765, 10768):
                continue
            scores[g] += model.score({feature})
    return {g: round(scores[g], 5) for g in sorted(scores, key=lambda g: (-scores[g], g))
            if scores[g] > 0 and g in MEDIA}


def inventory_counts(store, now):
    """An estimate only. Actual acceptance still checks each work on every refresh."""
    from datetime import datetime, timezone
    from discovery.shelf_catalog import Catalog
    catalog = Catalog(store, now, datetime.fromtimestamp(now, timezone.utc).date())
    return Counter((g, key.media_type.value) for key, work in catalog.items.items()
                   for g in set(work.item.genre_ids))


def scarce(group, plan, stock):
    demand = Counter()
    for row in group["rows"]:
        if genre := plan.get(row["id"]):
            opts = group["settings"] | row["overrides"]
            demand[genre, row["type"]] += opts["target"] * max(3, opts["repetition"] + 2)
    return {g for (g, kind), needed in demand.items() if stock[g, kind] < needed}


def suggest(group, snapshot, model: ChoiceModel | None, stock=None):
    scores = interests(snapshot, model)
    budget = len(available(group))
    counts = Counter()
    for _ in range(budget - round(budget / 4)):
        for genre in sorted(scores, key=lambda g: (-scores[g] / (1 + counts[str(g)]), g)):
            if counts[str(genre)] >= ceil(budget / 4):
                continue
            proposed = counts + Counter({str(genre): 1})
            try:
                # Keep the user's choices for any genres included in the new suggestion.
                media = {g: kind for g, kind in group.get("theme_media", {}).items() if g in proposed}
                plan = assign(group | {"theme_media": media}, proposed)
            except InputError:
                continue
            if stock and scarce(group, plan, stock):
                continue
            counts = proposed
            break
        else:
            break
    return dict(counts)


def simple(pool, genre, size):
    """Make a literal option from a requested classification and known release dates."""
    try:
        name = vocab.genre_phrase(pool.kind, genre)
    except KeyError:
        return
    works = {k: w.item for k, w in pool.items.items() if genre in w.item.genre_ids}
    tags = (f"genre:{genre}",)
    yield Premise(name, tags, "Matches the genre you chose.", .08,
                  {k: name for k in works})
    if genre == 37 and pool.kind.value == "movie":
        for code, title in ((12, "Western Adventures"), (35, "Western Comedies"), (18, "Western Dramas")):
            yield Premise(title, (*tags, f"genre:{code}"), "Each movie combines both genres.", .21,
                          {k: title for k, i in works.items() if code in i.genre_ids})
        for earliest, latest, title in ((1900, 1970, "Westerns Before 1970"), (1990, 2100, "Westerns Since 1990")):
            yield Premise(title, (*tags, f"era:{earliest}-{latest-1}"), "Westerns from this period.", .16,
                          {k: f"{name} · {i.year}" for k, i in works.items() if i.year and earliest <= i.year < latest})
    years = Counter(i.year // 10 * 10 for i in works.values() if i.year)
    for era in sorted(years, reverse=True):
        if years[era] >= size:
            title = f"{name} of the {era}s"
            yield Premise(title, (*tags, f"era:{era}"), "Matches your genre and this release decade.", .18,
                          {k: f"{name} · {i.year}" for k, i in works.items() if i.year and era <= i.year < era+10})



def settle(group, plan, generated, cards, slots, signals, history, refs, generation, now,
           inventory, profile, peers, upcoming, models):
    """Check the final row, including native fallbacks, against current verified genre evidence."""
    from dataclasses import replace
    from datetime import datetime, timezone
    from hashlib import sha256
    from discovery import direct_shelves
    from discovery.dynamic_shelves import Pool
    from discovery.model import RowResult, RowStatus
    from . import dynamic_shelves as ds
    from .comparison import _candidate, _conflicts
    from .preview import fill_summary, _plain_headings

    today = datetime.fromtimestamp(now, timezone.utc).date()
    catalog = inventory.catalog(now, today)
    pools = {}
    live = {r.row_key: r for r in generated}
    for key, genre in plan.items():
        if key not in slots:
            continue
        slot, tracked, opts = slots[key]
        old = live.get(key)
        card = cards[key]
        name = card["name"]
        valid = (old is not None and old.items and
                 [i.stremio_id for i in old.items] == [i["id"] for i in card["items"]] and
                 all((work := catalog.items.get(i.key)) and genre in work.item.genre_ids and
                     i.stremio_id in {work.identity.imdb_id, f"tmdb:{i.key.tmdb_id}"} for i in old.items))
        repeated = any(c["id"] != key and c["name"].casefold() == name.casefold()
                       for c in (*peers, *cards.values()))
        vague = name in {"Top Picks for You", "Dramas", "Drama Series"} or name.startswith("More ")
        if valid and (old.status is RowStatus.LAST_GOOD or
                      (len(old.items) >= slot.size and not repeated and not vague)):
            continue
        # Provider-specific restrictions must stay on their normal verification path.
        local = (not signals.avoid_keywords and not (slot.source_params or slot.constraints or slot.instruction)
                 and not (opts["providers"] or opts["availability"] or opts["keywords"])
                 and (inventory.required_snapshot is None or inventory.required_snapshot is catalog.snapshot))
        if local and (not old or old.status is not RowStatus.LAST_GOOD):
            model = models.get(key)
            pair = slot.media_type, tracked, model
            if pair not in pools:
                taste = signals if tracked else replace(signals.exclusions_only(), avoid_genres=signals.avoid_genres,
                                                        avoid_languages=signals.avoid_languages)
                pools[pair] = Pool(catalog, slot.media_type, taste, use_tracker=tracked, model=model, stories=True)
            pool = pools[pair]
            page = ds._page(group, key, cards, live, history, refs, generation, opts["repetition"], peers, upcoming)
            seed = sha256(f"{profile}|{group['id']}|{generation}|{key}".encode()).hexdigest()[:16]
            base = old or RowResult(profile, group["id"], key, generation, slot.media_type,
                                    "composed", 1, {}, "", (), now, seed)
            choices = []
            args = slot, opts, today, page, base, {}
            pool._choose(*args, collect=choices, ideas=True)
            if literal := list(simple(pool, genre, slot.size)):
                pool._choose(*args, extra=literal, collect=choices)
            others = [c for c in (*cards.values(), *peers, *upcoming) if c["id"] != key]
            for _, proposal, items in sorted(choices, key=lambda entry: (-entry[0], entry[1].title)):
                if ("seed" in proposal.tags or len(items) != slot.size or
                        len({i.stremio_id for i in items}) != slot.size or
                        any(not direct_shelves._verified(i, pool) or not proposal.members.get(i.key)
                            or genre not in pool.items[i.key].item.genre_ids for i in items)):
                    continue
                result = ds._composed(base, proposal, items)
                if _conflicts({key: result}, others):
                    continue
                revised = _candidate(card, result)
                revised["fill"] = fill_summary(result, slot.size)
                revised.update(why=proposal.why, message="Matches your shelf mix.")
                card.update(revised)
                card.pop("keep_theme", None)
                live[key] = result
                valid = True
                break
        if not valid:
            live.pop(key, None)
            for field in ("explanation", "why", "keep_theme", "fill"):
                card.pop(field, None)
            card.update(status="unavailable", name=GENRE_LABELS[genre], items=[],
                        message="No verified matches for this genre. Change the mix or check your filters.")
        elif len(card["items"]) < slot.size:
            card["message"] = (f"Only {len(card['items'])} verified matches for {GENRE_LABELS[genre]}. "
                               "Try fewer shelves for this genre or check your filters.")
    generated[:] = live.values()
    _plain_headings(generated, cards, set(plan))
