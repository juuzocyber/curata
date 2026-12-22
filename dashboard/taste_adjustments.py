"""Private, explicit adjustments. Tracker snapshots and questionnaire answers stay intact."""
from collections import defaultdict
import json

from discovery.choice_model import ChoiceModel, GENRES
from tracker.preferences import snapshot_signals
from . import adaptive_questions, questionnaire
from .draft import InputError
from .state import Conflict, encode

KEY = "taste-adjustments-v1"
# The same vocabulary and bounds as the questionnaire. These numbers only rank
# eligible choices. A negative preference is never a content filter.
WEIGHTS = {"more": .95, "explore": .4, "less": -.55, "rarely": -1.}
GENRE_NAMES = {tag: tag.capitalize() for tag in GENRES.values()} | {
    "science": "Science fiction", "anime": "Anime",
    "family": "Kids & family", "war": "War & politics", "western": "Westerns"}
STORIES = {"theft": "Heists", "underworld": "Organized crime", "investigation": "Detective stories",
           "time": "Time travel & time loops", "obsession": "Psychological suspense",
           "vendetta": "Revenge", "frontier": "Space exploration", "growing": "Coming of age",
           "collapse": "Life after a disaster", "control": "Dystopian worlds",
           "perception": "Dreams & distorted reality"}
LABELS = GENRE_NAMES | STORIES


def apply(model, choices):
    if not choices:
        return model
    model = model or ChoiceModel([])
    model.adjustments = {k: WEIGHTS[v] for k, v in choices.items()}
    return model


def _valid(values):
    return (isinstance(values, dict) and values.keys() <= LABELS.keys()
            and all(isinstance(v, str) and v in WEIGHTS for v in values.values()))


def saved(state, db, profile):
    row = db.execute("""SELECT p.settings,s.sealed FROM profiles p LEFT JOIN secrets s
                        ON s.profile=p.id AND s.name=? WHERE p.id=?""", (KEY, profile)).fetchone()
    if not row:
        raise InputError("Sign in again.")
    choices = {} if row["sealed"] is None else state.vault.open(profile, KEY, row["sealed"])
    if not _valid(choices):
        raise Conflict("Your saved interests could not be verified. Check your local backup.")
    return json.loads(row["settings"]), choices


def save(app, profile, form):
    if (not isinstance(form, dict) or form.keys() != {"revision", "choices"}
            or type(form["revision"]) is not int or not _valid(form["choices"])):
        raise InputError("Choose a listed interest and how often to recommend it.")
    state = app.state
    with app.connections.guard, state.db(write=True) as db:
        if state.recovery_pending():
            raise Conflict("Finish recovery before changing your interests.")
        options, before = saved(state, db, profile)
        if options.get("tracker_revision", 0) != form["revision"]:
            raise Conflict("Your preferences changed. Reopen interests to see the latest choices.")
        choices = form["choices"]
        if before == choices:
            return {"changed": False}
        try:
            app.connections._change_source(profile, questionnaire=True)
        except Conflict:
            raise Conflict("Finish the current preview or resolve any pending publication before saving your interests.") from None
        db.execute("PRAGMA secure_delete=ON")
        state.invalidate_preferences(db, profile, options)
        if choices:
            blob = state.vault.seal(profile, KEY, choices)
            db.execute("INSERT OR REPLACE INTO secrets VALUES (?,?,?)", (profile, KEY, blob))
        else:
            db.execute("DELETE FROM secrets WHERE profile=? AND name=?", (profile, KEY))
        db.execute("UPDATE profiles SET settings=? WHERE id=?", (encode(options), profile))
    return {"changed": True}


def _quiz(record):
    """Show the actual chosen wording, including the other half of a combination."""
    evidence = defaultdict(list)
    for key, answer in questionnaire._effective(record).items():
        for side, features in zip(("left", "right"), adaptive_questions.PAIRS[key]):
            if answer in (side, "both", "neither"):
                label = adaptive_questions.QUESTIONS[key][side]
                for tag in features:
                    evidence[tag].append({"answer": label, "negative": answer == "neither"})
    return evidence


def interests(data, record, choices):
    quiz = _quiz(record)
    sources = defaultdict(set)
    recent = defaultdict(set)
    newest = {}
    rated = defaultdict(set)
    examples = defaultdict(list)
    if data:
        signals = snapshot_signals(data)
        # A watchlist entry, paused video or a single negatively rated work
        # should never trigger a prompt about a new enthusiasm.
        def tags(key):
            if (key in signals.excluded or signals.ratings.get(key, 1) < .7
                    or signals.title_evidence.get(key, 1) <= .18):
                return ()
            return {GENRES[g] for g in signals.genres_of(key) if g in GENRES}
        candidates = signals.title_genres.keys() | {s.key for s in signals.recent}
        for key in candidates:
            if key not in signals.watched and key not in signals.ratings:
                continue
            for tag in tags(key):
                sources[tag].add(key)
                if key in signals.ratings:
                    rated[tag].add(key)
        for entry in signals.recent:
            if entry.weight > 0:
                for tag in tags(entry.key):
                    if entry.key in sources[tag]:
                        recent[tag].add(entry.key)
                        if entry.title:
                            newest.setdefault(tag, entry.title)
        for seed in signals.seeds:
            for tag in tags(seed.key):
                if seed.key in sources[tag] and seed.title and seed.title not in examples[tag] and len(examples[tag]) < 3:
                    examples[tag].append(seed.title)

    rows = []
    total = len(set().union(*sources.values()))
    for tag, label in LABELS.items():
        count = len(sources[tag])
        # Describe frequency in the actual sample, not a confidence percentage.
        pattern = ("Frequent" if count >= 5 and 4 * count >= total else
                   "Recent" if len(recent[tag]) >= 2 and 2 * len(recent[tag]) >= count else
                   "Recurring" if count >= 2 else "")
        rows.append(dict(key=tag, label=label, story=tag in STORIES, titles=count, pattern=pattern,
                         recent=len(recent[tag]), rated=len(rated[tag]), examples=examples[tag],
                         answers=quiz[tag][:3]))
    rows.sort(key=lambda x: (x["key"] not in choices, -x["titles"], not x["answers"], x["label"]))
    # Ask only about a recent concentration rather than the largest lifetime category.
    emerging = [r for r in rows if r["key"] not in choices and r["recent"] >= 2
                and 2 * r["recent"] >= r["titles"] and not r["answers"]]
    prompt = max(emerging, key=lambda r: r["recent"])["key"] if emerging else None
    if prompt:
        prompt = {"key": prompt, "example": newest.get(prompt)}
    return rows, prompt


def describe(app, profile):
    state = app.state
    with app.connections.guard:
        with state.db() as db:
            options, choices = saved(state, db, profile)
            _, record = questionnaire._read(state, db, profile)
        status = app.connections.status(profile)
        source = status["active_tracker"]
        tracker = status.get(source, {})
        data = None
        if not tracker.get("pending_store") and app.connections.has_synced_tracker(profile):
            snapshot = app.connections.tracker_store(profile).snapshot(profile)
            if snapshot and snapshot.get("provider") == source and snapshot.get("as_of") == tracker.get("synced_at"):
                data = snapshot
    rows, prompt = interests(data, record, choices)
    return dict(revision=options.get("tracker_revision", 0), choices=choices, rows=rows, synced=data["as_of"] if data else None,
                prompt=prompt, source=source if data else None, locked=state.recovery_pending() or bool(app.evaluation))
