"""Replay a verified story rule, without persisting a single recommended title."""
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256

from discovery import direct_shelves, media_mix, story_themes, vocab
from discovery.dynamic_shelves import Pool, Premise
from discovery.model import MediaType, RowResult, RowStatus
from discovery.ranking import popularity_adjustments
from discovery.shelf_names import plain_heading
from .draft import InputError, KEY, string
from . import dynamic_shelves as ds


def supported(title, genre, kind):
    return (type(genre) is int and genre in vocab.genre_names(MediaType(kind))
            and any(title == story.title and genre in story.genres
                    and (not getattr(story, "kind", "") or story.kind == kind)
                    for story in story_themes.KEEPABLE))


def validate(row, opts, rule):
    title, genre = rule.get("title"), rule.get("genre")
    if (row["mode"] != "fixed" or row["recipe"] != "composed" or row.get("pool") or row["items"]
            or not supported(title, genre, row["type"]) or row["theme"] != plain_heading(title)
            or rule.get("previous") not in ("inherit", "dynamic", "auto")):
        raise InputError("Release the saved theme before changing the subject or media type.")
    if (opts["engine"] != "standard" or opts["ai_editorial"] or opts["instruction"]
            or opts["keywords"] or opts["availability"] or opts["providers"]):
        raise InputError("Saved themes need Standard Discovery without instructions, keywords or streaming filters.")
    if genre in opts["exclude_genres"] or (opts["genres"] and genre not in opts["genres"]):
        raise InputError("The genre filters conflict with a saved theme. Change the filters or release the theme.")
    saved = {"title": title, "genre": genre, "previous": rule["previous"]}
    if "return_to" in rule:
        saved["return_to"] = string(rule["return_to"], "original group", 64, minimum=1, pattern=KEY)
        if rule.get("return_media") == row["type"]:
            saved["return_media"] = row["type"]
    return saved


def offer(result, card):
    proof = result.provenance.get("dynamic_shelf", {})
    tags = proof.get("requires") or []
    title = proof.get("premise")
    if (result.recipe_id != "composed" or result.status != RowStatus.FRESH or not result.items
            or len(tags) != 3 or not str(tags[0]).startswith("genre:") or not tags[0][6:].isdigit()
            or tags[1:] != ["focus:" + str(title), "story"] or title != result.title
            or card["name"] != plain_heading(title)):
        return
    genre = int(tags[0][6:])
    if supported(title, genre, card["type"]) and card.get("mix_genre", genre) == genre:
        card["keep_theme"] = {"title": title, "genre": genre}


def refresh(profile, group, slots, cards, preferences, inventory, history, refs, generation, now, peers, upcoming):
    """Fixed stories get first choice. A shortage never becomes an unrelated automatic row."""
    kept = [r for r in group["rows"] if r.get("kept_theme") and r["id"] in slots]
    if not kept:
        return {}
    today = datetime.fromtimestamp(now, timezone.utc).date()
    catalog = inventory.catalog(now, today)
    pools, results = {}, {}
    for row in kept:
        key, rule = row["id"], row["kept_theme"]
        title, genre = rule["title"], rule["genre"]
        slot, tracked, opts = slots[key]
        card = cards[key]
        card.update(status="unavailable", message="No fresh matches for this saved theme. Try a shorter repeat window or update title details.")
        if (preferences.avoid_keywords or slot.source_params or slot.constraints
                or inventory.required_snapshot is not None and catalog.snapshot is not inventory.required_snapshot):
            card["message"] = "Curata couldn’t verify the saved theme with these settings."
            continue
        pair = slot.media_type, tracked
        if pair not in pools:
            taste = preferences if tracked else replace(preferences.exclusions_only(),
                avoid_genres=preferences.avoid_genres, avoid_languages=preferences.avoid_languages)
            pools[pair] = Pool(catalog, slot.media_type, taste, use_tracker=tracked, stories=True)
        pool = pools[pair]
        page = ds._page(group, key, cards, results, history, refs, generation, opts["repetition"], peers, upcoming)
        proofs = {}
        for k in pool.eligible(slot, today, page, opts):
            work = pool.items[k]
            if genre not in work.item.genre_ids or work.item.vote_count < 25 or work.item.vote_average < 6.4:
                continue
            for g, subject, proof in story_themes.matches(work):
                if g == genre and subject == title:
                    proofs[k] = proof
                    break
        if not proofs:
            continue
        seed = sha256(f"{profile}|{group['id']}|{generation}|{key}".encode()).hexdigest()[:16]
        reach = popularity_adjustments((pool.items[k].item for k in proofs), opts["title_popularity"] / 100)
        def score(k):
            work = pool.items[k]
            jitter = int(sha256(f"{seed}:{k}".encode()).hexdigest()[:4], 16) / 65535
            return ((1 + .35 * (1 - opts["balance"] / 50)) * pool.affinity[k]
                    + .115 * (work.item.vote_average - 6.3) + reach.get(k, 0.)
                    + .08 * opts["variation"] / 100 * jitter - .22 * page.displayed[work.identity.imdb_id])
        scores = {k: score(k) for k in proofs}
        members = sorted(proofs, key=lambda k: (-scores[k], str(k)))
        if not (opts["language"] or opts["country"] or genre == 16):
            members = media_mix.arrange(members, lambda k: media_mix.of_candidate(pool.items[k].item),
                                        slot.media_balance, slot.size)
        items = pool._row_items(members[:slot.size], scores)
        if len({i.stremio_id for i in items}) != len(items) or not all(direct_shelves._verified(i, pool) for i in items):
            continue
        base = RowResult(profile, group["id"], key, generation, slot.media_type, "composed", 1, {}, title, (), now, seed)
        rule = Premise(title, (f"genre:{genre}", "focus:" + title, "story"),
                       "You kept this theme. Titles refresh on the shelf’s schedule.", .32, proofs)
        result = ds._composed(base, rule, items)
        result.provenance["theme"]["mode"] = "fixed"
        result.provenance["display_title"] = row["theme"]
        results[key] = result
    return results
