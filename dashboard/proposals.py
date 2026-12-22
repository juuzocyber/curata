"""Validate a private configuration proposal from a deployment-supplied proposer."""

from copy import deepcopy

from discovery import guided

from .draft import GENRE_LABELS, GENRE_LIMIT, InputError, SCHEMA, blank_row, choice, normalize, number, obj, sequence, setting, string
from .themes import group_intent


PROPOSAL_SETTINGS = ("intent", "balance", "source", "hours", "policy", "behavior", "rotate_names", "genres",
                     "exclude_genres", "fixed_interests", "language", "country", "keywords", "year_from", "year_to", "runtime_min",
                     "runtime_max", "exclude_watched", "rating", "rating_max", "strategy_preferences")
SHELF_BEHAVIORS = ("dynamic", "guided", "fixed", "pool", "seed")
PROPOSAL_CHOICES = ("discovery", "balance", "rotation", "personalization", "ai_freedom")
REVIEW_TEXT = 120


def review_details(raw):
    """The proposer's validated reading, kept beside the editable proposal (never applied on its own):

    ``requested``: settings read from the owner's words, each with the field, its value, ``source`` (ai or local)
    and the quoted ``excerpt``; ``ambiguous``: readings that had to choose; ``unsupported``: requirements no setting
    can enforce. Every value is validated like a proposal setting."""
    review = obj(raw)
    if not review.keys() <= {"requested", "ambiguous", "unsupported"}:
        raise InputError("The configuration proposal contains an unsupported review.")
    requested = []
    for item in sequence(review.get("requested", []), 12, "reviewed settings"):
        mark = obj(item)
        if not mark.keys() <= {"field", "value", "source", "excerpt"}:
            raise InputError("The configuration proposal contains an unsupported review.")
        field = string(mark.get("field"), "reviewed setting", 64)
        parts = field.split(".")
        if parts[0] == "settings" and len(parts) == 2 and parts[1] in PROPOSAL_SETTINGS:
            value = setting(parts[1], mark.get("value"))
        elif parts[:2] == ["settings", "strategy_preferences"] and len(parts) == 3:
            value = setting("strategy_preferences", {parts[2]: mark.get("value")}).get(parts[2], "balanced")
        elif parts[0] == "choices" and len(parts) == 2 and parts[1] in PROPOSAL_CHOICES:
            value = mark.get("value")
            if not isinstance(value, (str, bool)):
                raise InputError("The configuration proposal contains an invalid review.")
        elif field == "media":
            value = setting("media", mark.get("value"))
        else:
            raise InputError("The configuration proposal contains an unsupported review.")
        requested.append({"field": field, "value": value, "source": choice(mark.get("source"), ("ai", "local"), "review source"),
                          "excerpt": string(mark.get("excerpt"), "review excerpt", REVIEW_TEXT, minimum=1)})
    notes = {key: [string(note, "review note", REVIEW_TEXT, minimum=1) for note in sequence(review.get(key, []), 4, "review notes")]
             for key in ("ambiguous", "unsupported")}
    return {"requested": requested, **notes}


def proposal_configuration(proposal):
    """Compare effective settings independently of the fresh shelf IDs assigned to a proposal."""
    group = proposal["group"]
    return (group | {"rows": [{key: value for key, value in row.items() if key != "id"} for row in group["rows"]]},
            proposal["suggestions"])


def review_suggestions(raw, group, row):
    result = []
    settings = group["settings"] | (row["overrides"] if row else {})
    media = [row["type"]] if row else settings["media"]
    for proposal in sequence(raw, 6, "optional suggestions"):
        card = obj(proposal)
        identity = string(card.get("id"), "suggestion identifier", 40)
        changes = obj(card.get("settings"))
        if identity == "family-horror" and changes == {"exclude_genres": [27]}:
            if "movie" not in media or 27 in settings["exclude_genres"]:
                continue
        elif identity.startswith("strategy-") and tuple(changes) == ("strategy_preferences",):
            prefs = setting("strategy_preferences", changes["strategy_preferences"])
            if list(prefs) != [identity.removeprefix("strategy-")]:
                raise InputError("The proposal contains an invalid strategy suggestion.")
            if (row and not group.get("standalone")) or group_intent(settings).kind != "for_you":
                continue
        else:
            raise InputError("The proposal contains an unsupported suggestion.")
        result.append({"id": identity, "label": string(card.get("label"), "suggestion label", 60, minimum=1),
                       "reason": string(card.get("reason"), "suggestion explanation", 120, minimum=1), "settings": changes})
    return result


def _instruct(row, text, notes):
    """Give a shelf its written instruction; a shelf whose theme cannot follow one becomes an automatic shelf."""
    from .preview import INSTRUCTION_MODES
    row["overrides"]["instruction"] = text
    if row["mode"] not in INSTRUCTION_MODES:
        row["mode"] = "dynamic"
        note = "Shelves with an instruction use automatic themes, so they can follow it."
        if note not in notes:
            notes.append(note)


def build_proposal(proposer, form):
    """The proposer returns allowed configuration fields only. The prompt stays transient."""
    prompt = string(form.get("prompt"), "description", 1200, minimum=8)
    usage = choice(form.get("usage"), ("build", "evolve"), "AI usage")
    group = normalize({"schema": SCHEMA, "groups": [form.get("group")]})["groups"][0]
    row_id = form.get("row")
    row = next((item for item in group["rows"] if item["id"] == row_id), None) if row_id is not None else None
    if row_id is not None and row is None:
        raise InputError("Choose the shelf you want to build.")
    context = {"kind": "shelf" if row is not None else "group", "media": group["settings"]["media"],
               "standalone": bool(group.get("standalone")), "type": row["type"] if row else None}
    response = obj(proposer(prompt, deepcopy(context)))
    if not response.keys() <= {"name", "media", "count", "settings", "choices", "mode", "notes", "suggestions", "review",
                               "instruction", "instructions"}:
        raise InputError("The configuration proposal contains an unsupported setting.")
    current = group["settings"] if row is None else group["settings"] | row["overrides"]
    specified = obj(response.get("settings", {}))
    if not specified.keys() <= set(PROPOSAL_SETTINGS):
        raise InputError("The configuration proposal contains an unsupported discovery setting.")
    choices = obj(response.get("choices", {}))
    if not choices.keys() <= set(PROPOSAL_CHOICES):
        raise InputError("The configuration proposal contains an unsupported Guided choice.")
    if ("personalization" in choices and type(choices["personalization"]) is not bool or
            any(not isinstance(value, str) for key, value in choices.items() if key != "personalization")):
        raise InputError("The configuration proposal contains an invalid Guided choice.")
    engine = "ai" if usage == "evolve" else "standard"
    try:
        discovery_choices = {key: value for key, value in choices.items() if key not in {"personalization", "ai_freedom"}}
        proposed = guided.apply(current, discovery_choices)
        if usage == "evolve":
            ai_choices = {key: choices[key] for key in ("personalization", "ai_freedom") if key in choices}
            proposed = guided.apply(proposed | {"engine": engine}, ai_choices)
    except (guided.GuidedError, TypeError) as error:
        raise InputError("The configuration proposal contains an invalid Guided choice.") from error
    local_notes = []
    changes = {key: setting(key, value) for key, value in proposed.items() if current.get(key) != value}
    changes.update({key: setting(key, value) for key, value in specified.items()})
    if "exclude_genres" in changes:
        exclusions = list(dict.fromkeys(current["exclude_genres"] + changes["exclude_genres"]))
        changes["exclude_genres"] = exclusions[:GENRE_LIMIT]
        if len(exclusions) > GENRE_LIMIT:
            omitted = ", ".join(GENRE_LABELS[genre] for genre in exclusions[GENRE_LIMIT:])
            local_notes.append(f"Only {GENRE_LIMIT} genres can be excluded. The existing selections were kept. "
                               f"Review these additional genres in settings: {omitted}.")
    changes["engine"] = engine
    if choices.get("rotation") == "none":
        changes["policy"] = "static"
    name = string(response.get("name", row["name"] if row else group["name"]), "name", 100)
    notes = [string(note, "proposal note", 200, minimum=1) for note in sequence(response.get("notes", []), 3, "proposal notes")]
    if row is None:
        if "mode" in response:
            raise InputError("A group proposal configures defaults for its shelves.")
        media = setting("media", response.get("media", group["settings"]["media"]))
        count = number(response.get("count", max(1, len(group["rows"]))), "Shelf count", 1, 16)
        rows = group["rows"]
        same_media = media == group["settings"]["media"]
        group["name"] = name or group["name"]
        group["settings"].update(changes | {"media": media})
        group["rows"] = [rows[i] if i < len(rows) and (same_media or rows[i]["type"] == media[i % len(media)]) else
                         blank_row(media[i % len(media)], mode="inherit", recipe="composed") for i in range(count)]
        if "instructions" in response:      # P12.3: one written instruction per listed shelf, in order
            texts = [string(t, "shelf instruction", 1200, minimum=1)
                     for t in sequence(response["instructions"], 16, "shelf instructions")]
            if len(texts) != count:
                raise InputError("The proposal lists a different number of shelves than it creates.")
            for shelf, text in zip(group["rows"], texts):
                _instruct(shelf, text, local_notes)
    else:
        group_keys = ("policy", "hours", "intent", "behavior", "strategy_preferences")
        if "count" in response:
            raise InputError("A shelf proposal configures one shelf.")
        if not group.get("standalone"):
            if "media" in response and response["media"] != [row["type"]] or changes.keys() & {"policy", "hours"}:
                local_notes.append("This shelf keeps its media type and follows the group refresh schedule.")
            if "strategy_preferences" in changes:
                local_notes.append("Recommendation strategy preferences apply to the whole For You group.")
            for key in group_keys:
                changes.pop(key, None)
        if group.get("standalone"):
            media = setting("media", response.get("media", [row["type"]]))
            if len(media) != 1:
                raise InputError("Choose a single media type for a shelf.")
            if row["type"] != media[0]:
                index = group["rows"].index(row)
                row = group["rows"][index] = blank_row(media[0], mode="dynamic", recipe="composed")
            group["settings"].update({key: changes.pop(key) for key in group_keys if key in changes})
            group["settings"]["media"] = media
        mode = choice(response["mode"], SHELF_BEHAVIORS, "theme behavior") if "mode" in response else row["mode"]
        if mode == "pool" and not row.get("pool"):
            mode = "dynamic"
            local_notes.append("Choose a theme pool in settings if you want to rotate through specific themes.")
        row.update(name=name, mode=mode, overrides=row["overrides"] | changes)
        if "instruction" in response:       # P12.3: the shelf's subject in the owner's words
            _instruct(row, string(response["instruction"], "shelf instruction", 1200, minimum=1), local_notes)
        if "mode" in response and mode != "pool":
            row.pop("pool", None)
        if group.get("standalone") and name:
            group["name"] = name
    normalized = normalize({"schema": SCHEMA, "groups": [group]})["groups"][0]
    result = {"group": normalized, "row": row["id"] if row else None, "notes": notes + local_notes,
              "suggestions": review_suggestions(response.get("suggestions", []), normalized, row)}
    if "review" in response:
        review = review_details(response["review"])
        if any(review.values()):
            result["review"] = review
    return result
