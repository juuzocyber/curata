"""Read-only observations tied to the current checked library record.

A tone is a positive genre description. It is neither an age rating nor an
inference about a viewer. An entry describes publication, not accessibility.
"""
from dataclasses import dataclass
from functools import lru_cache
import gzip
import hashlib
import json
from pathlib import Path
import re

from .model import IdentityStatus, IMDB_ID

_LEADS = Path(__file__).with_name("title_evidence.json.gz")
_DIGEST = "c9378077e5a8e6beb8450e810d54d2c12587fc263ff9fe994f69b7626026b4b8"


@dataclass(frozen=True, slots=True)
class Source:
    kind: str
    qid: str
    tones: frozenset[str]
    roles: frozenset[str]
    page: str = ""
    revision: int = 0


def binding(record):
    """Invalidate a lead when either the mapping or its exact source changes."""
    fields = ("qid", "media", "tmdb", "imdb", "year", "source_page", "source_rev")
    raw = json.dumps([record.get(k) for k in fields], separators=(",", ":"))
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


@lru_cache(maxsize=1)
def _index():
    # The optional index accompanies this code. Never read unpinned observations.
    try:
        payload = _LEADS.read_bytes()
    except OSError:
        return {}
    if hashlib.sha256(payload).hexdigest() != _DIGEST:
        return {}
    return json.loads(gzip.decompress(payload))


_TONES = {
    "comedy": r"comedy|sitcom",
    "horror": r"horror|slasher",
    "thriller": r"thriller",
    "horror-comedy": r"comedy horror|horror comedy",
    "zombie-comedy": r"zombie comedy",
    "dark-comedy": r"(?:black|dark) comedy",
    "parody": r"parody|spoof",
    "satire": r"satire|satirical",
    "slapstick": r"slapstick",
}
_PATTERNS = {tag: re.compile(r"\b(?:" + pattern + r")\b") for tag, pattern in _TONES.items()}


@lru_cache(maxsize=2048)
def descriptions(genre):
    """Use only structured genres or the genre phrase of an article definition."""
    text = genre.casefold().replace("-", " ")
    return frozenset(name for name, pattern in _PATTERNS.items() if pattern.search(text))


_ENTRIES = {"prequel film": "prequel", "sequel film": "sequel", "spin-off": "spin-off"}


def _sources(record):
    qid = record["qid"]
    genres = (record.get("facts") or {}).get("genre")
    if isinstance(genres, (list, tuple)):
        labels = [g.casefold() for g in genres if isinstance(g, str)]
        tones = frozenset().union(*(descriptions(g) for g in labels))
        roles = frozenset(_ENTRIES[g] for g in labels if g in _ENTRIES)
        if tones or roles:
            yield Source("genre", qid, tones, roles)

    if record.get("source_rev") and record.get("source_page"):
        hit = _index().get(binding(record))
        if hit:
            tones, roles = hit
            yield Source("lead", qid, frozenset(tones), frozenset(roles),
                         record["source_page"], record["source_rev"])


def role(roles):
    """A sequel can start another trilogy. Abstain on competing entry claims."""
    if len(roles) == 1:
        return next(iter(roles))
    if "first" in roles or {"prequel", "sequel"} <= roles or "reboot" in roles:
        return ""
    # An ordinal is less informative than an explicit relationship.
    for label in ("prequel", "sequel", "spin-off"):
        if label in roles:
            return label
    return ""


def verified_work(work, record):
    """Require the same verified work in the provider, identity and library."""
    item, identity = work.item, work.identity
    if (identity.status is not IdentityStatus.VERIFIED or item.key != identity.key
            or record.get("media") != item.key.media_type.tmdb_path
            or type(record.get("tmdb")) is not int or record["tmdb"] != item.key.tmdb_id
            or not IMDB_ID.fullmatch(identity.imdb_id or "") or record.get("imdb") != identity.imdb_id
            or not item.year or item.year != record.get("year") or item.year != identity.year
            or not re.fullmatch(r"Q[1-9]\d*", record.get("qid") or "")):
        return False
    return True


def observe(work, record):
    """Only augment a verified and unambiguous Catalog work. Never repair identity."""
    if not verified_work(work, record):
        return frozenset(), "", ()
    sources = tuple(_sources(record))
    tones = frozenset().union(*(s.tones for s in sources))
    roles = frozenset().union(*(s.roles for s in sources))
    return tones, role(roles), sources
