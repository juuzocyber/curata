"""Local planning hints and the separate owner-declared scoring model."""
from contextlib import closing
import json
import sqlite3

from discovery.choice_model import ChoiceModel, GENRES
from . import adaptive_questions, questions
from .draft import InputError
from .integrations import ISOLATED_TRACKERS, TRACKERS


def hints(app, profile, settings):
    """Project two aggregate fields only. No member titles, provider calls or raw records."""
    provider = settings.get("active_tracker", "trakt")
    if provider not in TRACKERS:
        return {}
    tracker = settings.get(provider, {})
    synced = tracker.get("synced_at")
    digest = tracker.get("account_digest")
    if (not synced or tracker.get("reauthorize") or tracker.get("pending_store")
            or not (tracker.get("connected") or tracker.get("cached"))
            or (provider in ISOLATED_TRACKERS and not digest)):
        return {}
    try:
        # Resolve the provider's own store. Check the active account and sync time
        # in the query itself, avoiding binding() which reads the entire snapshot.
        store = app.connections.tracker_store(profile, provider=provider)
        if not store.path.is_file():
            return {}
        with closing(sqlite3.connect(store.path.as_uri() + "?mode=ro", timeout=.1, uri=True)) as db:
            row = db.execute("""SELECT json_extract(preferences, '$.signals.genre_affinity'),
                                       json_extract(preferences, '$.signals.decade_affinity')
                FROM tracker_profiles WHERE profile=? AND provider=? AND updated_at=?
                AND (? IS NULL OR account_digest=?) AND json_extract(preferences, '$.provider')=provider
                AND json_extract(preferences, '$.as_of')=updated_at""",
                             (profile, provider, synced, digest, digest)).fetchone()
        if not row:
            return {}
        genres, decades = (json.loads(field or "{}") for field in row)
    except (InputError, OSError, sqlite3.Error, ValueError, TypeError):
        # Hints are optional, including while a tracker is being refreshed.
        return {}
    if not isinstance(genres, dict) or not isinstance(decades, dict):
        return {}
    scores = {}

    def add(tag, value):
        if type(value) in (int, float) and -1 <= value <= 1 and value:
            scores.setdefault(tag, []).append(value)

    for genre, tag in GENRES.items():
        for kind in ("movie", "series"):
            add(tag, genres.get(f"{kind}/{genre}"))
    for year in range(1880, 2110, 10):
        add("classic" if year < 1990 else "modern" if year >= 2010 else "nineties", decades.get(str(year)))
    return {tag: sum(values) / len(values) for tag, values in scores.items()}


def model(answers, size):
    """Only explicit responses in the active set may influence recommendation scores."""
    legacy = {key[3:]: value for key, value in answers.items() if key.startswith("v1-")}
    original = questions.model(legacy, size, "both")
    votes = []
    for key, value in answers.items():
        if key.startswith("v1-"):
            continue
        left, right = adaptive_questions.PAIRS[key]
        if value in ("left", "both", "neither"):
            votes.append((left, -1 if value == "neither" else 1))
        if value in ("right", "both", "neither"):
            votes.append((right, -1 if value == "neither" else 1))
    if not votes:
        return original
    return ChoiceModel(original.pairs if original else [], votes=votes)
