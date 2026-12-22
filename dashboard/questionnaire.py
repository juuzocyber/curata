"""Owner-declared, general choices. Separate from tracker evidence and review experiments."""
import json

from . import adaptive_model, adaptive_questions, questions
from .draft import InputError
from .state import Conflict, encode


KEY = "taste-questionnaire"
STALE = "Your answers changed in another tab. Reopen the questionnaire to continue."
UNSUPPORTED = "These answers use an unsupported questionnaire version. Keep the original backup."
IDS = tuple(str(i) for i in range(len(questions.QUESTIONS)))


def _empty(revision=0):
    return {"version": questions.VERSION, "revision": revision, "size": 0, "enabled": False, "answers": {}}


def _valid_answers(values, size, *, patch=False):
    return (isinstance(values, dict) and len(values) <= size
            and all(key in IDS[:size] and (choice in questions.OPTIONS or (patch and choice is None))
                    for key, choice in values.items()))


def _valid(record):
    if (not isinstance(record, dict) or not _empty().keys() <= record.keys()
            or type(record["version"]) is not int
            or type(record["revision"]) is not int or record["revision"] <= 0
            or type(record["enabled"]) is not bool
            or type(record["size"]) is not int or record["size"] not in questions.QUESTIONNAIRE_SIZES):
        return False
    if record["version"] == questions.VERSION:
        return record.keys() == _empty().keys() and _valid_answers(record["answers"], len(IDS))
    if record["version"] != adaptive_questions.VERSION or record.keys() != _empty().keys() | {"slots"}:
        return False
    # A sealed slot is bound to one immutable bank ID, including paused answers.
    slots, answers = record["slots"], record["answers"]
    active = set(IDS[:record["size"]])
    if (not isinstance(slots, dict) or not isinstance(answers, dict)
            or not active <= slots.keys() <= set(IDS)
            or not all(isinstance(key, str) and key in adaptive_questions.QUESTIONS for key in slots.values())
            or len(set(slots.values())) != len(slots)
            or not answers.keys() <= set(slots.values())
            or not all(value in questions.OPTIONS for value in answers.values())):
        return False
    for slot, key in slots.items():
        if key.startswith("v1-") and (key != "v1-" + slot or key not in answers):
            return False
        if slot not in active and key not in answers:
            return False
    return True


def _read(state, db, profile):
    # Read the revision and the sealed value from one snapshot. A deletion keeps only its
    # revision so a tab that was left open cannot silently recreate the previous answers.
    row = db.execute("""SELECT p.settings, s.sealed FROM profiles p
        LEFT JOIN secrets s ON s.profile=p.id AND s.name=? WHERE p.id=?""", (KEY, profile)).fetchone()
    if not row:
        raise InputError("Sign in again to view this profile.")
    options = json.loads(row["settings"])
    revision = options.get("questionnaire_revision", 0)
    if type(revision) is not int or revision < 0:
        raise Conflict(UNSUPPORTED)
    if row["sealed"] is None:
        return options, _empty(revision)
    record = state.vault.open(profile, KEY, row["sealed"])
    if not _valid(record) or record["revision"] != revision:
        raise Conflict(UNSUPPORTED)
    return options, record


def _directions(record):
    # Canonical IDs keep an unchanged migration from invalidating published work.
    if record["version"] == questions.VERSION:
        return {"v1-" + key: record["answers"][key] for key in IDS[:record["size"]]
                if record["answers"].get(key) in ("left", "right")}
    result = {}
    for slot in IDS[:record["size"]]:
        key = record["slots"][slot]
        value = record["answers"].get(key)
        if value in ("left", "right") or (value in ("both", "neither") and not key.startswith("v1-")):
            result[key] = value
    return result


def _effective(record):
    return _directions(record) if record["enabled"] else {}


def active_model(state, profile):
    """Build once per generation. Frozen review branches supply their own independent models."""
    if not callable(getattr(state, "secret", None)):
        return None
    from .taste_adjustments import apply, saved
    with state.db() as db:
        _, record = _read(state, db, profile)
        _, choices = saved(state, db, profile)
    directions = _effective(record)
    model = adaptive_model.model(directions, record["size"]) if directions else None
    return apply(model, choices)


def _response(record, *, locked=False, full=False):
    slots = record.get("slots")
    answers = record["answers"]
    if slots is not None:
        answers = {slot: answers[key] for slot, key in slots.items() if key in answers}
    choices = [answers[k] for k in IDS[:record["size"]] if k in answers]
    directional = len(_directions(record))
    skipped = choices.count("skip")
    answered = len(choices) - skipped
    result = {k: record[k] for k in ("version", "revision", "size", "enabled")}
    result.update(answered=answered, directional=directional, skipped=skipped, neutral=answered-directional,
                  retained=len(record["answers"])-len(choices), active=record["enabled"] and directional > 0,
                  locked=locked)
    if full:
        prompts = questions.QUESTIONS if slots is None else [
            adaptive_questions.QUESTIONS[key] | {"id": key} for key in (slots[i] for i in IDS[:record["size"]])]
        result.update(questions=prompts, answers=answers)
    return result


def read(state, profile, *, full=False):
    try:
        with state.db() as db:
            _, record = _read(state, db, profile)
    except Conflict:
        if full:
            raise
        return _response(_empty(), locked=True)
    return _response(record, locked=state.recovery_pending(), full=full)


def _plan(record, size, enabled, changes, hints, *, replace=None):
    """Translate the submitted slots using the old plan before choosing any new IDs."""
    upgrading = record["version"] == questions.VERSION
    if upgrading:
        slots = {slot: "v1-" + slot for slot in record["answers"]}
        answers = {"v1-" + slot: value for slot, value in record["answers"].items()}
    else:
        slots, answers = record["slots"], dict(record["answers"])
    excluded = set()
    if replace is not None:
        old = slots[str(replace)]
        excluded.add(old)
        answers.pop(old, None)
    for slot, value in changes.items():
        key = slots[slot]
        if value is None:
            answers.pop(key, None)
        else:
            answers[key] = value
    result = dict(version=adaptive_questions.VERSION, revision=record["revision"] + 1,
                  size=size, enabled=enabled, answers=answers)
    if not upgrading and not excluded and size == record["size"] and answers == record["answers"]:
        return result | {"slots": slots}
    # A paused answer reserves its ID, but only active responses inform the planner.
    # A replacement leaves every other prompt, answered or otherwise, in place.
    pinned = {int(i): key for i, key in slots.items() if key not in excluded and
              (key in answers or replace is not None)}
    active = {key: answers[key] for i, key in pinned.items() if i < size and key in answers}
    plan = adaptive_questions.select(pinned, active, size, signals=hints(), exclude=excluded)
    if (len(plan) != size or excluded.intersection(plan)
            or any(plan[i] != key for i, key in pinned.items() if i < size)):
        raise Conflict("Could not update the question list safely. Your answers were kept.")
    result["slots"] = {str(i): key for i, key in pinned.items() if i >= size}
    result["slots"].update(zip(IDS, plan))
    if not _valid(result):
        raise Conflict(UNSUPPORTED)
    return result


def _apply(record, form, hints):
    if (not isinstance(form, dict) or type(form.get("version")) is not int
            or form["version"] not in (questions.VERSION, adaptive_questions.VERSION)):
        raise InputError("Use the current questionnaire version.")
    if type(form.get("revision")) is not int or form["revision"] < 0:
        raise InputError("Use a valid questionnaire revision.")
    if form["revision"] != record["revision"]:
        raise Conflict(STALE)
    if form["version"] != record["version"]:
        raise InputError("Use the current questionnaire version.")
    revision = record["revision"] + 1
    if form.keys() == {"version", "revision", "delete"} and form["delete"] is True:
        return _empty(revision)
    adaptive = record["version"] == adaptive_questions.VERSION
    if adaptive and form.keys() == {"version", "revision", "replace"}:
        index = form["replace"]
        if type(index) is not int or not 0 <= index < record["size"]:
            raise InputError("Choose a question from the current set.")
        return _plan(record, record["size"], record["enabled"], {}, hints, replace=index)
    size, enabled, changes = form.get("size"), form.get("enabled"), form.get("answers", {})
    if type(size) is not int or size not in questions.QUESTIONNAIRE_SIZES or type(enabled) is not bool:
        raise InputError("Choose a questionnaire size and one of the listed responses.")
    if (not adaptive and form.keys() == {"version", "revision", "size", "enabled", "adaptive"}
            and form["adaptive"] is True):
        return _plan(record, size, enabled, {}, hints)
    assigned = min(record["size"], size) if adaptive else size
    if not form.keys() <= _empty().keys() or not _valid_answers(changes, assigned, patch=True):
        raise InputError("Choose a questionnaire size and one of the listed responses.")
    if adaptive:
        return _plan(record, size, enabled, changes, hints)
    # Smaller sets pause the tail. Explicit null clears a response, unlike a recorded skip.
    answers = dict(record["answers"])
    for key, value in changes.items():
        if value is None:
            answers.pop(key, None)
        else:
            answers[key] = value
    return record | dict(revision=revision, size=size, enabled=enabled, answers=answers)


def save(app, profile, form):
    state = app.state
    with app.connections.guard, state.db(write=True) as db:
        if state.recovery_pending():
            raise Conflict("Complete recovery before editing your questionnaire.")
        options, before = _read(state, db, profile)
        after = _apply(before, form, lambda: adaptive_model.hints(app, profile, options))
        if (before | {"revision": after["revision"]}) == after:
            return _response(before, full=True) | {"changed": False}
        blob = state.vault.seal(profile, KEY, after) if after["size"] else None
        changed = _effective(before) != _effective(after)
        db.execute("PRAGMA secure_delete=ON")
        if changed:
            # Job registration and preference changes share the guard. A blocked publication
            # or failed preparation cleanup must leave answers and the last preview intact.
            app.connections._change_source(profile, questionnaire=True)
            state.invalidate_preferences(db, profile, options)
        if blob is None:
            db.execute("DELETE FROM secrets WHERE profile=? AND name=?", (profile, KEY))
        else:
            db.execute("INSERT OR REPLACE INTO secrets VALUES (?,?,?)", (profile, KEY, blob))
        options["questionnaire_revision"] = after["revision"]
        db.execute("UPDATE profiles SET settings=? WHERE id=?", (encode(options), profile))
    return _response(after, full=True) | {"changed": changed}
