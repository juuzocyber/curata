"""Use shared facts from the final automatic selection, never a tag inferred from the seed."""
from collections import Counter
import re

from . import vocab
from .model import RowStatus
from .recipes import GENRE_BLENDS


# These are complete, automatic shelf headings. Never rewrite substrings in
# a movie name, a viewer's own label, or a classification used as evidence.
_PLAIN = {
    "Film Noir and Neo-Noir": "Trust No One",
    "The Shadows of Neo-Noir": "One Wrong Move",
    "Westerns and Film Noir": "Westerns and Dark Crime Stories",
    "Crime Through a Noir Lens": "Dark Tales of Crime",
    "Police Procedurals": "How the Police Crack the Case",
    "The World of Espionage": "Life as a Spy",
    "Thrillers in the Corridors of Power": "Political Secrets and Power Plays",
    "Crime in the Five Boroughs": "Crime on the Streets of New York",
    "Body Horror and Splatter Films": "Horror for Strong Stomachs",
    "Documentaries and Biopics": "Documentaries and Real-Life Dramas",
    "Adventure Movies and Swashbucklers": "Sword Fights and Daring Adventures",
    "Philosophical Science Fiction": "Sci-Fi That Asks Big Questions",
    "Atmospheric International Cinema": "Moody Films from Around the World",
    "Cyberpunk Worlds": "The Dark Side of High Tech",
    "Cyberpunk Futures": "When Technology Takes Over",
    "Space Opera": "Epic Adventures in Space",
    "Dystopian Futures": "A Future Worth Escaping",
    "Dystopian Worlds": "Worlds Gone Wrong",
}
_ORIGINAL = {label: key for key, label in _PLAIN.items()}


def plain_heading(title):
    return _PLAIN.get(title, title)


def original_heading(title):
    """Recover the matching rule even when a held card carries only its label."""
    return _ORIGINAL.get(title, title)


def idea(title):
    """A cosmetic change of medium, popularity prefix or punctuation is the same idea."""
    title = original_heading(title)
    title = " ".join(re.findall(r"\w+", title.casefold()))
    title = re.sub(r"^(?:popular |highly rated |underrated |new )", "", title)
    if title == "crime through a noir lens":
        # A held row can still carry the old heading. Compare it without renaming it.
        return "film noir and neo noir"
    title = re.sub(r" (?:movies?|films?|series|shows?)(?=$| of the \d{4}s$)", "", title)
    return re.sub(r"\b(dramas|thrillers|adventures|mysteries|comedies)\b",
                  lambda m: m[0][:-3] + "y" if m[0].endswith("ies") else m[0][:-1], title)


def shared(candidates):
    """A small intersection including the spare tail, so settling duplicates can only narrow it."""
    genres = set.intersection(*(set(c.genre_ids) for c in candidates))
    languages = {c.original_language for c in candidates}
    return {"genres": sorted(genres), "language": next(iter(languages)) if len(languages) == 1 else None}


def _represented_decade(items):
    """A broad shelf needs evidence of a period, beyond a cluster of new releases."""
    counts = Counter(i.year for i in items)
    if len(counts) < 3 or any(not year or not 1880 <= year < 2100 for year in counts):
        return None
    first, last = min(counts), max(counts)
    if (last // 10 != first // 10 or last - first < 3
            or max(counts.values()) * 2 > len(items)):
        return None
    return first // 10 * 10


def alternatives(row):
    """Offer natural, literal versions of a broad premise. No provider or raw library text."""
    from .strategist import generic
    facts = row.provenance.get("shared_facets")
    if (not facts or row.status is RowStatus.LAST_GOOD or len(row.items) < 5
            or not generic(row.recipe_id, row.params, row.media_type)
            or row.params.get("language") or row.params.get("country")
            or row.params.get("year_from") or row.params.get("year_to")
            or row.provenance.get("instruction") or row.provenance.get("editorial_snapshot")):
        return
    genres = set(facts["genres"])
    original = set(row.params.get("genres_all") or ())
    if row.params.get("genre"):
        original.add(int(row.params["genre"]))
    if not original <= genres:
        return
    lang = facts["language"]
    adjective = vocab.LANGUAGE_ADJ.get(lang) if lang and lang != "en" else None
    if adjective and not adjective.endswith("-Language"):
        adjective += "-Language"
    # A recent recipe deliberately samples a short window. Preserve that promise
    # even when the whole window happens to fall within one calendar decade.
    recent = row.params.get("mode") == "recent"
    decade = None if recent else _represented_decade(row.items)
    prefix = "New " if recent else ""
    for pair, phrase in GENRE_BLENDS[row.media_type].items():
        if original <= set(pair) <= genres:
            if adjective and len(adjective + phrase) < 37:
                yield f"{prefix}{adjective} {phrase}"
            if decade and len(phrase) <= 26:
                yield f"{phrase} of the {decade}s"
            yield prefix + phrase
    if len(original) == 1 and (decade or adjective):
        phrase = vocab.genre_phrase(row.media_type, next(iter(original)))
        if adjective:
            yield f"{prefix}{adjective} {phrase}"
        if decade:
            yield f"{phrase} of the {decade}s"


def select(rows, reserved):
    """Choose names across a page in its existing order, keeping every title and rank."""
    occupied = {idea(name) for name in reserved if name}
    occupied.update(idea(row.title) for row in rows)
    for row in rows:
        from .review_policy import variant
        titles = list(alternatives(row))
        if (variant() != "legacy" and row.status is not RowStatus.LAST_GOOD
                and row.title.startswith("Underrated ") and not row.provenance.get("instruction")):
            # Vote ceilings measure reach, not what a particular viewer rates too low.
            subject = row.title.removeprefix("Underrated ")
            titles.append(f"{subject} to Explore")
        for title in titles:
            key = idea(title)
            if key and key not in occupied and len(title) <= 40:
                occupied.add(key)
                yield row.row_key, title
                break
