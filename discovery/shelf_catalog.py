"""Read-only candidate inventory for the Studio comparison. No hydration or model calls."""
from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass, field, replace
from datetime import date
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sqlite3
import zlib

from . import concept_evidence, direct_evidence, narrative, shelf_evidence, story_themes, title_evidence
from .model import Candidate, Identity, IdentityStatus, IMDB_ID, MediaKey, MediaType
from .semantic.franchise import franchise_key
from .semantic.hybrid import YEAR_TOLERANCE, trim_details
from .tmdb import candidate_from

# These are factual equivalences, independent of both the user and the available titles.
# The other dimensions (setting, language, decade, genre, format) come from records at runtime.
_SUBJECTS = {
    f.heading: f.facts for name, f in concept_evidence.FACETS.items()
    if name not in {"dark_fantasy", "noir", "psychological", "procedural", "machine", "politics"}
}
_SUBJECTS.update({
    "Film Noir and Neo-Noir": concept_evidence.FACETS["noir"].facts,
    "Psychological Thrillers": concept_evidence.FACETS["psychological"].facts,
    "Political Thrillers": concept_evidence.FACETS["politics"].facts,
    "Artificial Intelligence": concept_evidence.FACETS["machine"].facts,
    "Psychological Horror": ("psychological horror film", "psychological horror fiction", "psychological horror"),
    "Heists and Capers": ("heist film", "caper film", "heist", "caper story"),
    "Detectives on the Case": ("detective television series", "detective film", "detective fiction"),
    "Police Procedurals": ("police procedural", "police procedural film"),
    "Courtroom Dramas": ("courtroom drama", "trial film"),
    "Star-Crossed Lovers": ("forbidden love", "star-crossed lovers"),
    "Coming of Age": ("coming-of-age film", "coming-of-age anime and manga", "coming-of-age television program"),
    "Dark Comedies": ("black comedy", "black comedy film", "black comedy television series"),
    "Dark Fantasy": ("dark fantasy", "dark fantasy anime and manga"),
    "Romantic Comedies": ("romantic comedy", "romantic comedy film", "romantic comedy television series"),
    "Space Opera": ("space opera",),
    "Martial Arts": ("martial arts film", "martial arts television series"),
    "Serial Killers": ("serial killer", "serial killer film"),
    "Vampires": ("vampire film", "vampire", "vampire television series"),
    "Alien Invasions": ("alien invasion", "alien invasion film"),
    "Sitcoms": ("sitcom", "animated sitcom"),
    "Second World War": ("world war ii",),
})
_BY_FACT = {term: label for label, terms in _SUBJECTS.items() for term in terms}
# A disaster, a virus, or even a zombie is insufficient evidence of living in the aftermath.
_CUES = {
    "Life After the Apocalypse": r"post[- ]apocalyptic (?:world|future|society|wasteland|earth|america|landscape)"
                                r"|(?:years|decades) after (?:the )?(?:apocalypse|collapse of civili[sz]ation)",
    "Heists and Capers": r"(?:plan\w*|stage\w*|pull off) (?:a |the )?(?:bank |diamond )?(?:robbery|heist)",
    "Time Travel and Time Loops": r"time loop|time travel(?:ler|er|s|ling|ing)?|travels? back in time",
    "Ghosts and Hauntings": r"haunted (?:house|mansion|hotel)|haunted by (?:a|the) ghost",
    "Tales of Revenge": r"(?:seek\w*|take\w*|exact\w*) (?:his |her )?(?:revenge|vengeance)",
    "Artificial Intelligence": r"artificial intelligence|sentient (?:robot|computer)",
    "Serial Killers": r"serial killers?",
    "Inside Organized Crime": r"crime family|crime syndicate|drug cartel|mafia boss",
    "Alien Invasions": r"alien invasion|extraterrestrial invasion",
    "Star-Crossed Lovers": r"forbidden (?:romance|love)|star-crossed lovers",
}
_STORY = re.compile(r"\b(?:" + "|".join(f"(?P<c{i}>{p})" for i, p in enumerate(_CUES.values())) + r")\b", re.I)
_DETAIL = re.compile(r"/(movie|tv)/(\d+)$")
_LIST = re.compile(r"/(?:discover|trending|search)/(movie|tv)(?:/day|/week)?$")
_EDGES = re.compile(r"/(movie|tv)/(\d+)/(?:similar|recommendations)$")
_CREDITS = re.compile(r"/person/\d+/(movie|tv)_credits$")
_SETTING = re.compile(r"\b(?:set|takes place|lives?|living|grow(?:s|ing)? up|grew up|based) in ", re.I)


def story_subjects(text):
    """Only named cues in the synopsis. No raw article text reaches the viewer."""
    names = tuple(_CUES)
    return {names[int(m.lastgroup[1:])] for m in _STORY.finditer(text or "")}


def confirmed_settings(record, synopsis):
    """A listed location can be a brief visit. Require the synopsis to place the story there."""
    settings = (record.get("facts") or {}).get("setting", ())
    if len(settings) != 1:
        return ()
    place = settings[0]
    if not re.fullmatch(r"[A-Z][\w .,'-]{2,23}", place) or place == "Earth":
        return ()
    # Avoid compiling a separate pattern per location for summaries without any setting cue.
    if _SETTING.search(synopsis) and re.search(_SETTING.pattern + re.escape(place) + r"(?=[.,; ]|$)", synopsis, re.I):
        return (place,)
    return ()


@dataclass
class Work:
    item: Candidate
    identity: Identity
    subjects: dict[str, str] = field(default_factory=dict)
    settings: tuple[str, ...] = ()
    devices: frozenset[str] = frozenset()
    franchise: str | None = None
    vector: object = None
    facts: frozenset[str] = frozenset()
    cues: frozenset[str] = frozenset()
    direct: frozenset[str] = frozenset()
    tones: frozenset[str] = frozenset()
    entry: str = ""
    evidence: tuple[title_evidence.Source, ...] = ()
    series_label: str = ""
    story_cues: frozenset[str] = frozenset()
    classifications: frozenset[str] = frozenset()
    exact_story_identity: bool = False


def _lists(pages):
    for endpoint, body in pages:
        path = endpoint.partition("?")[0]
        detail, edge, credits = _DETAIL.fullmatch(path), _EDGES.fullmatch(path), _CREDITS.fullmatch(path)
        source = detail or edge or credits or _LIST.fullmatch(path)
        if not source:
            continue
        data = json.loads(zlib.decompress(body))
        medium = MediaType.parse(source[1])
        if detail:
            if data.get("id") != int(detail[2]):
                continue
            row = trim_details(data) if data.get("genres") else data
            if row is not data:
                # Retain even empty or malformed identity assertions until the join checks them.
                row.update({k: data[k] for k in ("imdb_id", "external_ids", "year", "media_type") if k in data})
            rows = [row]
        elif credits:
            rows = [*data.get("cast", ()), *data.get("crew", ())]
        else:
            rows = data.get("results", ())
        yield medium, rows, MediaKey(medium, int(edge[2])) if edge else None


def _page_digest(pages):
    """Include order, endpoint and compressed bytes without retaining any provider bodies."""
    digest = sha256()
    for endpoint, body in pages:
        for value in (endpoint.encode(), body):
            digest.update(len(value).to_bytes(8, "big"))
            digest.update(value)
    return digest.digest()


def _usable(item, identity, today):
    if (not item or item.adult or not item.has_artwork or not item.poster_path or not item.release_date
            or not item.genre_ids or not item.original_language or not item.title.strip()
            or not 0 <= item.vote_average <= 10 or item.vote_count < 0 or not math.isfinite(item.popularity)
            or item.key.tmdb_id <= 0 or item.release_date > today.isoformat()
            or (identity.year and abs(identity.year - item.year) > YEAR_TOLERANCE)):
        return False
    try:
        date.fromisoformat(item.release_date)
    except ValueError:
        return False
    return True


def _consistent(item, raw, identity):
    external = raw.get("external_ids", {})
    if (not isinstance(external, dict) or ("external_ids" in raw and not external)
            or ("id" in external and (type(external["id"]) is not int or external["id"] != item.key.tmdb_id))
            or raw.get("imdb_id", identity.imdb_id) != identity.imdb_id
            or external.get("imdb_id", identity.imdb_id) != identity.imdb_id
            or raw.get("year", item.year) != item.year):
        return False
    return True


def _record(snap, key, year, imdb=None):
    media = key.media_type.tmdb_path
    loc = snap.locate(media, key.tmdb_id)
    if loc is None or snap.key_of(loc) != (media, key.tmdb_id):
        return {}, None
    record = snap.record(loc)
    if (year and record.get("year") and abs(year - record["year"]) > YEAR_TOLERANCE
            or imdb and record.get("imdb") and imdb != record["imdb"]):
        return {}, None
    return record, loc


def _from_facts(facts):
    return {_BY_FACT[f]: f for f in sorted(facts) if f in _BY_FACT}


def subjects(record):
    return _from_facts(concept_evidence.facts(record))


class Catalog:
    """Start with every verified local provider identity, including titles absent from vector search."""

    def __init__(self, store, now, today, *, previous=None):
        identities, pages = store.inventory(now)
        checked = [i for i in identities if i.status is IdentityStatus.VERIFIED and IMDB_ID.fullmatch(i.imdb_id or "")]
        counts = Counter(i.imdb_id for i in checked)
        self.verified = {i.key: i for i in checked if counts[i.imdb_id] == 1}
        self.items = {}
        self.edges = defaultdict(set)
        self.snapshot = None
        self.text = set()
        self.observed = defaultdict(set)
        # The store has just rechecked age, expiry and future timestamps in one transaction.
        # Reuse the decoded inventory only until the next possible release, for an identical
        # set of verified identities and byte-identical ordered pages. Clock rewinds rebuild.
        self._day = today.isoformat() if today is not None else None
        pages = tuple(pages)
        self._pages = _page_digest(pages)
        self._next_release = None
        if (previous is not None
                and self._day and previous._day and previous._day <= self._day
                and (not previous._next_release or self._day < previous._next_release)
                and previous._pages == self._pages and previous.verified == self.verified):
            self._next_release = previous._next_release
            self.items, self.text = previous.items, previous.text
            self.edges, self.observed = previous.edges.copy(), previous.observed.copy()
            return
        seen = set()
        for kind, rows, seed in _lists(pages):
            for raw in rows:
                if type(raw.get("id")) is not int:
                    continue
                key = MediaKey(kind, raw["id"])
                if raw.get("media_type", kind.tmdb_path) != kind.tmdb_path:
                    seen.add(key)  # A conflicting newer observation blocks older rows.
                    continue
                self.observed[kind].add(key)
                if seed:
                    self.edges[seed].add(key)
                if key in seen or key not in self.verified:
                    continue
                # Newest record wins, including a newly ineligible title.
                seen.add(key)
                identity = self.verified[key]
                item = candidate_from(raw, kind)
                if (item and item.release_date and item.release_date > self._day
                        and (not self._next_release or item.release_date < self._next_release)):
                    self._next_release = item.release_date
                if not _usable(item, identity, today) or not _consistent(item, raw, identity):
                    continue
                item = replace(item, countries=identity.countries or item.countries,
                               title=identity.title or item.title)
                self.items[key] = Work(item, identity, franchise=franchise_key(None, item.title, item.original_title))

    def enrich(self, snap, stories_path):
        """Attach public facts even to records with no vector. Join stories only by checked library QID."""
        records = {}
        for key, work in self.items.items():
            work.tones, work.entry, work.evidence, work.series_label = frozenset(), "", (), ""
            work.story_cues = frozenset()
            work.classifications = frozenset()
            work.exact_story_identity = False
            record, loc = _record(snap, key, work.item.year, work.identity.imdb_id)
            if record:
                records[key] = (record, loc)
        self.snapshot = snap
        by_qid = {}
        counts = Counter(record["qid"] for record, _ in records.values())
        for key, (record, loc) in records.items():
            work = self.items[key]
            work.facts = concept_evidence.facts(record)
            work.subjects = _from_facts(work.facts)
            work.cues = frozenset()
            work.direct = frozenset()
            shelf_evidence.propose(work)
            work.devices = narrative.DEVICES & work.facts
            work.franchise = franchise_key(snap.franchise_of(loc), work.item.title, work.item.original_title)
            if counts[record["qid"]] == 1:
                work.tones, work.entry, work.evidence = title_evidence.observe(work, record)
                work.exact_story_identity = title_evidence.verified_work(work, record)
                work.classifications = story_themes.classifications(work, record)
                labels = (record.get("facts") or {}).get("series")
                if (work.franchise == "wd:" + str(record.get("franchise"))
                        and isinstance(labels, list) and labels and isinstance(labels[0], str)):
                    work.series_label = labels[0]
            if snap.searchable_at(loc):
                work.vector = snap.vector(loc)
            by_qid[record["qid"]] = work
        if by_qid and stories_path and Path(stories_path).is_file():
            uri = Path(stories_path).resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as db:
                # Read all checked QIDs from one snapshot with one acquisition of the SQLite read lock.
                db.execute("BEGIN")
                columns = {col[1] for col in db.execute("PRAGMA table_info(stories)")}
                query = ("SELECT compact, narrative FROM stories WHERE qid=?" if "narrative" in columns
                         else "SELECT compact, NULL FROM stories WHERE qid=?")
                for qid, work in by_qid.items():
                    row = db.execute(query, (qid,)).fetchone()
                    if row and row[0]:
                        self.text.add(work.item.key)
                        work.cues = shelf_evidence.corroboration(row[1] or row[0], work.subjects)
                        work.direct = direct_evidence.story_cues(row[0], row[1])
                        if counts[qid] == 1:
                            work.story_cues = story_themes.extract(row[1] or row[0], work.item.genre_ids)
                        work.settings = confirmed_settings(records[work.item.key][0], row[0])
                        for name in sorted(story_subjects(row[0])):
                            work.subjects.setdefault(name, "synopsis")
        for key in records:
            shelf_evidence.refine(self.items[key])

    def seed(self, key, year):
        work = self.items.get(key)
        if work and (not year or abs(work.item.year - year) <= YEAR_TOLERANCE):
            return work.subjects, work.vector
        if self.snapshot:
            record, loc = _record(self.snapshot, key, year)
            if record:
                return subjects(record), self.snapshot.vector(loc) if self.snapshot.searchable_at(loc) else None
        return {}, None

    def neighbors(self, medium, seeds):
        """Search the installed catalog before intersecting the hits with verified local inventory."""
        vectors = [(key, v) for key, v in seeds if v is not None][:6]
        if not vectors or self.snapshot is None:
            return {}
        hits = self.snapshot.search_many([v for _, v in vectors], k=300, media=medium.tmdb_path)
        found = defaultdict(dict)
        for (seed, _), group in zip(vectors, hits):
            for hit in group:
                media, tid = self.snapshot.key_of((hit.shard, hit.row))
                if media == medium.tmdb_path and tid > 0:
                    key = MediaKey(medium, tid)
                    if key != seed and (key not in self.items or self.items[key].vector is not None):
                        found[key][seed] = round(float(hit.score), 5)
        return found
