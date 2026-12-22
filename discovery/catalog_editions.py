"""Reviewed intersections of an independent story or classification with a genre.

The offline editor can propose any intersection. Only the entries below can
ever produce a shelf. Membership comes from the current verified work.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Edition:
    title: str
    genres: tuple[int, ...]
    parent: str = ""
    labels: tuple[str, ...] = ()
    related: tuple[str, ...] = ()
    kind: str = ""


# A parent is an existing editorial premise. Each work must pass its full
# evidence rule, including genre qualifications. A classification must be
# attached directly to the work, never to a book or other source material.
EDITIONS = (
    Edition("Love on Borrowed Time", (10749,), parent="When the Timeline Breaks",
            related=("Love That Defies the Laws of Nature",)),
    Edition("A Heist With a Punchline", (35,), parent="Pulling Off the Big Heist",
            related=("Crooks, Cops and Punchlines",)),
    Edition("Laughing at the Undead", (35,), parent="The Dead Won't Stay Buried",
            related=("Screams and Punchlines", "The Funny Side of the Afterlife")),
    Edition("Real Lives on Both Sides of the Law", (80,), parent="A Life Worth Filming"),
    Edition("A Case for the Impossible", (10765,), parent="Working the Case",
            related=("When the Supernatural Moves In",)),
    Edition("Mysteries in the School Halls", (9648,), parent="School Days and Growing Pains",
            related=("What the Yearbook Left Out",)),
    Edition("No Ordinary School Days", (10765,), parent="School Days and Growing Pains",
            related=("What the Yearbook Left Out",)),
    Edition("Mysteries Under Cover", (9648,), parent="Spies, Moles and Double Lives"),
    Edition("Adventures at the End of the World", (12,), parent="Who Survives the End of the World?",
            related=("The World Comes Undone",)),
    Edition("Fighting the Future", (28,), parent="Cyberpunk Futures",
            related=("The Future Belongs to Machines",)),
    Edition("Romance With a Sci-Fi or Fantasy Twist", (10765,), labels=("romance television series",),
            related=("Love That Defies the Laws of Nature", "Catching Feelings"), kind="series"),
    Edition("Mysteries Best Left Alone", (9648,), labels=("horror television series",),
            related=("Supernatural Horror",), kind="series"),
    Edition("Anthologies to Get Lost In", (18, 9648), labels=("anthology series",), kind="series"),
    Edition("Told in Flashbacks", (18, 80, 9648, 53), labels=("flashback film",), kind="movie"),
    Edition("Just Make It Out Alive", (12, 18, 53, 878), labels=("survival film",),
            related=("Stranded Far From Help",), kind="movie"),
    Edition("A Little Magic in Everyday Life", (14, 18), labels=("magic realist film",), kind="movie"),
    Edition("The Long Shadows of Crime", (80, 53, 9648), labels=("film noir",),
            related=("Film Noir and Neo-Noir", "The Shadows of Neo-Noir"), kind="movie"),
    Edition("Telenovelas", (18,), labels=("telenovela",), kind="series"),
)


def index(stories, collections):
    """Make duplicate promises and accidental recursive rules build errors."""
    by_title = {s.title: s for s in stories}
    used = set(by_title) | set(collections)
    relations, lookup = {}, {}
    for entry in EDITIONS:
        if (entry.title in used or not entry.title.strip() or not entry.genres
                or bool(entry.parent) == bool(entry.labels)
                or entry.kind not in ("", "movie", "series")):
            raise ValueError(f"Invalid catalog entry {entry.title!r}")
        used.add(entry.title)
        related = entry.related
        if entry.parent:
            origin = by_title[entry.parent]
            if set(entry.genres).intersection(origin.genres + origin.require):
                raise ValueError(f"Redundant combination for {entry.title}")
            related = (origin.title, *origin.related, *related)
        relations[entry.title] = tuple(dict.fromkeys(related))
        for value in entry.labels or (entry.parent,):
            signal = ("story" if entry.parent else "classification", value)
            lookup.setdefault(signal, []).append(entry)
    return relations, lookup


def matches(work, originals, lookup):
    """The caller has already verified a unique exact work, year and catalog ID."""
    signals = {("story", title): proof for _, title, proof in originals}
    for label in getattr(work, "classifications", ()):
        signals["classification", label] = "Catalog classification · " + label
    seen = set()
    for signal in sorted(signals):
        for entry in lookup.get(signal, ()):
            if entry.kind and work.item.key.media_type.value != entry.kind:
                continue
            for genre in entry.genres:
                if genre in work.item.genre_ids and (entry.title, genre) not in seen:
                    seen.add((entry.title, genre))
                    yield genre, entry.title, signals[signal]
