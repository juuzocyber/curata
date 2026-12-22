"""Owner-only loopback comparisons. No preview jobs, credential reads or publication path."""
from dataclasses import dataclass, field
from secrets import randbits, token_hex
from threading import RLock
from types import SimpleNamespace

from discovery.choice_model import fit
from discovery.model import RowResult
from discovery.review_policy import policy
from discovery.storage import DiscoveryStore
from . import preview, questions
from .draft import InputError

KEY = "review-answers"
MODES = {"before": ("legacy", "standard"), "links": ("standard", "focus"),
         "consensus": ("standard", "consensus"),
         "editor": ("standard", "editor"), "lab": ("standard", "combined"),
         "saved": ("standard",), "week": ("standard",),
         "fixed": ("standard",), "themes": ("standard", "standard"),
         "order": ("standard", "standard"), "both": ("standard", "standard")}


def binding(app, profile):
    if app.state.recovery_pending():
        raise InputError("Complete recovery before reviewing recommendations.")
    integrations = app.connections.status(profile)
    selected = integrations["active_tracker"]
    status = integrations.get(selected, {})
    if status.get("pending_store") or status.get("reauthorize"):
        raise InputError("Finish reconnecting your tracker before starting a comparison.")
    if not app.connections.has_synced_tracker(profile):
        return ""
    store = app.connections.tracker_store(profile)
    if store.path.resolve().parent != app.state.private_dir(profile).resolve() or store.path.is_symlink():
        raise InputError("Unexpected history location.")
    record = store.binding(profile)
    if not record or record["provider"] != selected or not record["account_digest"]:
        raise InputError("Check the connected account before reviewing its history.")
    return record["account_digest"]


def schedule(configs, start, saved=()):
    """Interval clocks are independent. Coalesce simultaneous events and leave manual rows alone."""
    current = {g["id"]: g for g in saved}
    times = {}
    for g in configs:
        key, settings = g["id"], g["settings"]
        if settings["policy"] != "interval":
            continue
        hours = settings["hours"]
        period = round(hours * 3600)
        active = current.get(key, {})
        due = active.get("due") if active.get("hours") == hours else None
        if period <= 0:
            raise InputError("Check the group's interval.")
        due = due if due and due > start else start + period
        while due <= start + 7*86400:
            times.setdefault(due, []).append(key)
            due += period
    return [(start, [])] + sorted(times.items())


@dataclass
class Branch:
    variant: str
    level: int
    model: object
    displayed: dict = field(default_factory=dict)
    history: dict = field(default_factory=dict)


def card(row, order=None):
    explanation = row.get("explanation") or {}
    items = row["items"]
    return {"name": row["name"], "status": row["status"],
            "why": explanation.get("reason") or row.get("why") or row.get("message"),
            "details": explanation.get("details", []),
            "items": [dict(name=i["name"], year=i.get("year"), poster=i.get("poster", "")
                           if str(i.get("poster", "")).startswith("https://image.tmdb.org/") else "")
                      for i in (items if order is None else [items[j] for j in order])]}


def fixed(row, result, model):
    """Reorder only the core of a settled automatic row, including no-op and abstention controls."""
    if (not result or not model or result.status.value == "last_good" or len(row["items"]) != len(result.items)
            or result.provenance.get("theme", {}).get("mode") != "auto"
            or result.recipe_id in {"trending", "popular", "new_releases", "upcoming"}):
        return card(row), []
    from discovery.engine import CORE
    items = result.items[:CORE]
    if not items or any(i.key not in model.cache for i in items):
        return card(row), []
    signals = [model.cache[i.key] if result.recipe_id not in ("more_like", "more_like_these")
               or i.components.get("seed_relationship", 0) > 0 else set() for i in items]

    def rank(weights, strength):
        def value(j):
            impact = sum(weights.get(k, 0.) for k in sorted(signals[j]))
            return j - 3 * strength * max(-1, min(1, impact))
        return sorted(range(len(items)), key=value)

    order = rank(model.weights, model.strength)
    decisive = []
    if order != list(range(len(items))):
        for index, _, _ in model.pairs:
            other = fit([(a, b) for n, a, b in model.pairs if n != index])
            if rank(other, min(1., (len(model.pairs)-1)/6)) != order:
                decisive.append(index + 1)
    return card(row, order + list(range(len(items), len(row["items"])))), decisive


class Week:
    def __init__(self, app, profile, account, answers, form):
        mode, levels = form.get("mode"), (form.get("left", 0), form.get("right", 0))
        if not isinstance(mode, str) or mode not in MODES or any(
                type(n) is not int or n not in questions.LEVELS for n in levels):
            raise InputError("Choose the review and answer levels.")
        self.mode, self.key, self.user = mode, token_hex(12), (profile, account)
        self.reverse = bool(randbits(1)) if len(MODES[mode]) == 2 or mode == "fixed" else False
        self.frames = []
        self.source = preview.discovery_source()
        draft = app.state.draft(profile)
        self.configs = draft["draft"]["groups"]
        if not self.configs:
            raise InputError("Create and save a homepage draft first.")
        self.revision = draft["revision"]
        self.start = int(preview.time.time())
        self.branches = []
        if mode not in {"fixed", "themes", "order", "both", "week"}:
            levels = (0, 0)
        if mode == "fixed":
            levels = (0, levels[1])
        if mode == "week":
            levels = (levels[1],)
        for name, level in zip(MODES[mode], levels):
            model = questions.model(answers, levels[1] if mode == "fixed" else level,
                                    "both" if mode == "week" else mode)
            self.branches.append(Branch(name, level, model))
        self.labels = [f"{b.variant.title()} · {b.level} questions" for b in self.branches]
        if mode == "fixed":
            self.labels.append(f"Same titles · {levels[1]} questions")
        saved = []
        if mode == "saved":
            job = app.state.latest(profile, "preview", self.revision, status="done", standard_only=True)
            page = (job or {}).get("payload") or {}
            proposal = page.get("draft") or {}
            saved = proposal.get("groups", [])
            if not saved or {g["id"] for g in saved} != {g["id"] for g in self.configs}:
                raise InputError("Generate a Standard preview for this draft first, or start a new week.")
            branch = self.branches[0]
            branch.displayed = {g["id"]: g for g in saved}
            self.start = proposal["at"]
            for raw in page.get("history", []):
                row = RowResult.from_json(raw)
                current = branch.displayed.get(row.group)
                # The saved job may also contain a future single-event sample.
                if current and row.profile == profile and row.generation <= current["generation"]:
                    branch.history.setdefault(row.group, []).append(row)
        self.events = schedule(self.configs, self.start, saved)
        snapshot = app.connections.tracker_store(profile).snapshot(profile) if account else None
        if account and not snapshot:
            raise InputError("Refresh the connected account before comparing.")
        frozen = SimpleNamespace(snapshot=lambda _: snapshot, watched_titles=lambda _: frozenset())
        self.engine = preview.Preview(None, SimpleNamespace(tracker_store=lambda _: frozen), None)
        self.engine.ai_runtime = lambda *a, **kw: preview.AIRuntime.resolve(None)
        self.engine.semantic_rotations = lambda: True
        path = app.state.private_dir(profile) / "discovery.sqlite3"
        if path.resolve() != path.absolute():
            raise InputError("Unexpected cache location.")
        if app.evaluation == "synthetic" and not path.is_file() and app.preview.cache_source:
            path = app.preview.cache_source
        self.cache = DiscoveryStore.frozen(path)

    def close(self):
        self.cache.close()

    def advance(self):
        index = len(self.frames)
        when, due = self.events[index]
        frames = []
        for b in self.branches:
            with policy(b.variant, b.model):
                if index or self.mode != "saved":
                    self.generate(b, when, set(due) if index else set(g["id"] for g in self.configs))
                rows, fixed_rows = [], []
                refs = preview.page_references(self.configs, b.displayed, b.history)
                for g in self.configs:
                    key = g["id"]
                    results = {r.row_key: r for r in refs.get(key, [])}
                    for row in b.displayed[key]["rows"]:
                        summary = dict(group=g["name"], due=key in due)
                        rows.append(card(row) | summary)
                        if self.mode == "fixed":
                            result = results.get(row["id"])
                            copy, decisive = fixed(row, result, b.model)
                            fixed_rows.append(copy | summary | {"decisive": decisive})
                frames.append(rows)
                if self.mode == "fixed":
                    frames.append(fixed_rows)
        if self.reverse:
            frames.reverse()
        self.frames.append(frames)

    def generate(self, branch, when, targets):
        profile, account = self.user
        history = [r for h in branch.history.values() for r in h]
        refs = preview.page_references(self.configs, branch.displayed, branch.history)
        ordered = sorted(self.configs, key=lambda g: not any(row["mode"] == "seed" or
                         row["recipe"] == "more_like" for row in g["rows"]))
        for g in ordered:
            key = g["id"]
            if key not in targets:
                continue
            current = branch.displayed.get(key)
            generation = current["generation"] + 1 if current else 0
            others = [row for k, group in branch.displayed.items() if k != key for row in group["rows"]]
            cards, generated, _ = self.engine._group(profile, g, generation, None, current, history, refs,
                                                   self.cache, None, bool(account), when, True, [0],
                                                   purpose="draft", peer_cards=others)
            display = preview.group_preview(g, cards, generation, None, source=self.source)
            branch.displayed[key] = display
            archive = [r for r in branch.history.get(key, []) if r.generation >= generation - 11]
            branch.history[key] = [*archive, *generated]
            refs.update(preview.page_references([g], branch.displayed, branch.history))

    def view(self, index, reveal):
        if not 0 <= index <= len(self.frames) or index >= len(self.events):
            raise InputError("Advance one scheduled event at a time.")
        if index == len(self.frames):
            self.advance()
        when, due = self.events[index]
        data = {"key": self.key, "index": index, "hours": round((when-self.start)/3600, 2),
                "next": round((self.events[index+1][0]-self.start)/3600, 2) if index+1 < len(self.events) else None,
                "at": when, "source": self.source, "revision": self.revision,
                "due": [g["name"] for g in self.configs if g["id"] in due], "pages": self.frames[index]}
        if reveal or len(self.frames[index]) == 1:
            data["labels"] = self.labels[::-1] if self.reverse else self.labels
            if index and len(self.frames[index]) == 1:
                data["previous"] = self.frames[index-1][0]
        else:
            data["pages"] = [[{k: v for k, v in r.items() if k not in {"why", "details", "decisive"}}
                              for r in page] for page in data["pages"]]
        return data


class Review:
    def __init__(self):
        self.lock = RLock()
        self.week = None

    def close(self):
        with self.lock:
            if self.week:
                self.week.close()
                self.week = None

    def run(self, app, profile, form):
        with self.lock, app.connections.guard:
            account = binding(app, profile)
            if self.week and self.week.user != (profile, account):
                self.close()
            data = app.state.secret(profile, KEY) or {}
            answers = data.get("answers", {}) if (data.get("version"), data.get("account")) == (
                questions.VERSION, account) else {}
            action = form.get("action")
            if action in ("answer", "delete"):
                if action == "delete":
                    answers = {}
                else:
                    index, value = form.get("index"), form.get("value")
                    if type(index) is not int or not 0 <= index < len(questions.PAIRS) or value not in questions.OPTIONS:
                        raise InputError("Choose one of the listed options.")
                    answers[str(index)] = value
                if answers:
                    blob = app.state.vault.seal(profile, KEY, dict(version=questions.VERSION,
                                                account=account, answers=answers))
                    with app.state.db(write=True) as db:
                        db.execute("INSERT OR REPLACE INTO secrets VALUES (?,?,?)", (profile, KEY, blob))
                else:
                    app.state.delete_secret(profile, KEY)
                self.close()
            if action in ("open", "answer", "delete", "end"):
                if action == "end":
                    self.close()
                return {"answers": answers, "questions": questions.QUESTIONS, "tracker": bool(account)}
            if action == "start":
                self.close()
                self.week = Week(app, profile, account, answers, form)
            elif (action != "view" or not self.week or self.week.key != form.get("key") or
                  self.week.user != (profile, account)):
                raise InputError("Start a fresh comparison for this account.")
            index = form.get("index", 0)
            if type(index) is not int:
                raise InputError("Choose a scheduled event.")
            try:
                result = self.week.view(index, form.get("reveal") is True)
                if preview.discovery_source() != self.week.source:
                    raise InputError("The local library changed. Start a fresh comparison.")
                return result
            except Exception:
                self.close()
                raise
