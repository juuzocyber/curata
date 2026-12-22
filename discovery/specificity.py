"""Editorial checks on verified automatic rows, including replacement titles."""
from dataclasses import replace
import re

from .alternatives import _INSTALLMENT
from .semantic.concepts import LANG_ADJ
from .shelf_catalog import _record


def _town(session, candidate, identity):
    """Similarity to an isolated community is insufficient evidence of a setting."""
    try:
        record, _ = _record(session.snapshot, candidate.key, identity.year or candidate.year, identity.imdb_id)
        places = (record.get("facts") or {}).get("setting") or ()
        return len(places) == 1 and places[0].strip().casefold() == "small town"
    except Exception:
        return False


def mysteries(accepted, session, params, heading):
    """Keep the original semantic floor. Require a literal mystery classification even for close hits."""
    matches = [row for row in accepted if 9648 in row[0].candidate.genre_ids]
    if matches and all(_town(session, item.candidate, identity) for item, identity, _ in matches):
        return matches, heading
    adjective = LANG_ADJ.get(params.get("lang"), "Unsettling")
    return matches, f"{adjective} Mysteries"


_SPECIAL = re.compile(r"\b(?:OVA|OAD|TV special|special episode|recap|compilation film|final chapter)\b"
                      r"|\b(?:special|special edition)$", re.I)


def film_entries(accepted, franchises, session, signals):
    """Prefer accessible anime films. A franchise or subtitle is only a ranking cue.

    The ordinary diversity cap controls repetition *within* a franchise. A row can still
    start with five sequels from different series. Keep all eligible alternatives.
    """
    franchises = franchises or {}
    familiar = set()
    if session and any(f.startswith("wd:") for f in franchises.values()):
        for seed in signals.seeds[:32]:
            if (seed.key in signals.watched and seed.key not in signals.excluded
                    and signals.ratings.get(seed.key, 1) > .5):
                family = session.franchise_of(seed.key)
                if family:
                    familiar.add("wd:" + family)
    result = []
    for scored, identity, sid in accepted:
        candidate = scored.candidate
        names = {candidate.title, identity.title or "", candidate.original_title or ""}
        family = franchises.get(candidate.key)
        if family and family in familiar:
            penalty = 0.
        elif 10770 in candidate.genre_ids or any(_INSTALLMENT.search(t) or _SPECIAL.search(t) for t in names):
            penalty = .30
        elif family:
            penalty = .18 if family.startswith("wd:") else .08
        else:
            penalty = 0.
        if penalty:
            scored = replace(scored, score=scored.score - penalty,
                             components={**scored.components, "continuation": -penalty})
        result.append((scored, identity, sid))
    return sorted(result, key=lambda entry: -entry[0].score)
