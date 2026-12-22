"""Private owner feedback. Same write fences as a change to the owner's questionnaire."""
import json
import re

from discovery.model import MediaKey
from discovery.title_preferences import TitlePreferences
from .draft import InputError
from .state import Conflict, encode


KEY = "title-feedback-v1"
ACTIONS = {"more", "less", "watched", "hide", "misplaced"}
UNAVAILABLE = "Curata couldn't verify the saved title feedback. Check your local backup."


def _read(state, db, profile):
    row = db.execute("""SELECT p.settings, s.sealed FROM profiles p
        LEFT JOIN secrets s ON s.profile=p.id AND s.name=? WHERE p.id=?""", (KEY, profile)).fetchone()
    if not row:
        raise InputError("Sign in again.")
    options = json.loads(row["settings"])
    if row["sealed"] is None:
        return options, []
    value = state.vault.open(profile, KEY, row["sealed"])
    if not isinstance(value, dict) or value.get("version") != 1 or not isinstance(value.get("items"), list):
        raise Conflict(UNAVAILABLE)
    entries = value["items"]
    try:
        for entry in entries:
            if (entry["action"] not in ACTIONS or not isinstance(entry["title"], str)
                    or not isinstance(entry["shelf"], str) or not isinstance(entry["name"], str)
                    or not isinstance(entry.get("subjects", []), list)
                    or any(not isinstance(s, str) for s in entry.get("subjects", []))
                    or not isinstance(entry["genres"], list) or not isinstance(entry["language"], str)
                    or any(type(g) is not int for g in entry["genres"])
                    or entry["year"] is not None and type(entry["year"]) is not int
                    or not re.fullmatch(r"tt[0-9]{7,10}", entry["imdb"])
                    or str(MediaKey.parse(entry["key"])) != entry["key"]):
                raise ValueError
    except (AttributeError, TypeError, KeyError, ValueError):
        raise Conflict(UNAVAILABLE) from None
    return options, entries


def read(state, profile):
    with state.db() as db:
        options, items = _read(state, db, profile)
    return options.get("tracker_revision", 0), items


def preferences(state, profile):
    if not hasattr(state, "vault"):
        return None
    _, items = read(state, profile)
    return TitlePreferences(items) if items else None


def public(revision, items):
    return {"revision": revision, "items": [
        {k: e[k] for k in ("key", "title", "year", "action", "shelf", "name")} for e in reversed(items)]}


def change(app, profile, revision, action, key, shelf, target=None, *, remove=None):
    """target is an identity-checked server observation. Removal only needs its stored scope."""
    if (type(revision) is not int or not isinstance(action, str) or action not in ACTIONS | {"undo"}
            or not isinstance(key, str) or not isinstance(shelf, str)):
        raise InputError("Choose an available feedback action.")
    state = app.state
    with app.connections.guard, state.db(write=True) as db:
        if state.recovery_pending():
            raise Conflict("Complete recovery before changing title feedback.")
        options, before = _read(state, db, profile)
        if revision != options.get("tracker_revision", 0):
            raise Conflict("Preferences changed. Reopen title feedback and try again.")
        scope = shelf if action in {"misplaced", "undo"} else ""
        # A viewer may want more like a film they already watched. A taste vote,
        # a visibility choice and a shelf correction are independent.
        if action == "undo":
            if not isinstance(remove, str) or remove not in ACTIONS:
                raise InputError("Choose the saved feedback to remove.")
            replaceable = {remove}
        else:
            replaceable = ({"more", "less"} if action in {"more", "less"} else
                           {"watched", "hide"} if action in {"watched", "hide"} else {"misplaced"})
        entries = [e for e in before if (e["key"], e["shelf"]) != (key, scope)
                   or e["action"] not in replaceable]
        if action != "undo":
            if not target or target["key"] != key or not shelf or target["shelf"] != shelf:
                raise InputError("Choose a verified title on this shelf.")
            if any(e["key"] == key and e["imdb"] != target["imdb"] for e in before):
                raise Conflict("Title identity changed. Review your saved feedback first.")
            entries.append(target | {"action": action, "shelf": scope, "name": target["name"] if scope else ""})
        if len(entries) > 5000:
            raise InputError("Review your saved feedback before adding more titles.")
        if before == entries:
            return public(revision, before)
        blob = state.vault.seal(profile, KEY, {"version": 1, "items": entries}) if entries else None
        db.execute("PRAGMA secure_delete=ON")
        try:
            app.connections._change_source(profile, questionnaire=True)
        except Conflict:
            raise Conflict("Finish the current preview or publication before changing title feedback.") from None
        state.invalidate_preferences(db, profile, options)
        if blob is None:
            db.execute("DELETE FROM secrets WHERE profile=? AND name=?", (profile, KEY))
        else:
            db.execute("INSERT OR REPLACE INTO secrets VALUES (?,?,?)", (profile, KEY, blob))
        db.execute("UPDATE profiles SET settings=? WHERE id=?", (encode(options), profile))
        return public(options["tracker_revision"], entries)
