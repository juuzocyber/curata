"""Hand-edited collections of closely related, individually proven premises."""
from collections import Counter, defaultdict

# Each label must describe every branch. No membership by title similarity,
# shared cast or proximity in the recommendation library.
COLLECTIONS = {
    "A Life in Show Business": (
        "The People Who Make the Movies", "The People Behind the Camera",
        "The Show Must Go On", "Life in the Spotlight", "Life in a Band"),
    "On Stage and on the Road": (
        "Life in a Band", "On Tour and On Stage", "A Life in Music"),
    "The Stories Behind the News": (
        "Chasing the Story", "The Story Behind the Headlines", "Reporting From the Front"),
    "The Fight for Power": (
        "The Price of Power", "Who Gets the Crown?", "Inside the White House", "All Eyes on the Election"),
    "In the Line of Fire": (
        "Fighter Pilots and Air Battles", "Battles at Sea", "Behind Enemy Lines", "On the Front Lines"),
    "A Country Divided": (
        "Lives Divided by Civil War", "The Road to the Revolution"),
    "Making a Living in the Old West": (
        "Gold Fever", "Life on the Range", "Lawmen, Outlaws and Hired Guns"),
    "On Both Sides of the Law": (
        "Badges and Broken Trust", "Working the Case", "In the Company of Mobsters"),
    "Crime From New York to L.A.": (
        "Crime in the Five Boroughs", "Crime on the Streets of L.A."),
    "The Long Arm of the Law": (
        "On the Run", "Wrongfully Accused", "Prison Breaks and Hard Time"),
    "Somebody's Missing": (
        "Where Did They Go?", "Taken Hostage", "On a Mission to Bring Them Back"),
    "When Love Gets Complicated": (
        "The Affair", "Three's a Crowd", "It's Complicated With the Ex", "Love With Strings Attached"),
    "Wedding Bells and Married Life": (
        "Will They Make It to the Altar?", "For Better or Worse", "When a Marriage Ends"),
    "A Fresh Start": (
        "Back Where It All Began", "Leaving Home", "Starting Over Somewhere New"),
    "All in the Family": (
        "Like Father, Like Son", "Mothers and Daughters", "Brothers and Sisters", "Raising Kids on Your Own"),
    "School Life": (
        "After the Last School Bell", "School Days and Growing Pains", "Stories From the Classroom"),
    "Lost in Another World": (
        "A Second Life in Another World", "Trapped in the Game", "Through the Door to Another World"),
    "When Reality Slips": (
        "Living Through Someone Else's Eyes", "Which World Is Real?", "There's Another You", "Can You Trust Your Memories?"),
    "The World We Made": (
        "When Science Rewrites Nature", "The Future Belongs to Machines", "Robots, Cyborgs and Artificial Minds"),
    "Curses and Dark Magic": (
        "Dark Magic and Old Curses", "A Spell That Needs Breaking", "Evil Has a Hold on Them"),
    "On the Hunt for Adventure": (
        "The Quest Begins", "Trouble on the High Seas", "In Search of Lost Treasure"),
}

# Longer automatic shelves can open on one recurring story and explore
# neighbouring stories afterwards. Reserve every branch on the page, even
# when the original collection is being held over from an earlier visit.
LONG = {
    "The Case Files": ("A Murder to Solve", "Working the Case", "FBI Cases"),
    "A Life of Crime": ("In the Company of Mobsters", "Inside the Drug Trade",
                        "Killing for a Living", "Pulling Off the Big Heist"),
    "When the Law Isn't Enough": ("Justice in Their Own Hands", "The Price of Getting Even"),
    "Growing Up Is Hard to Do": ("School Days and Growing Pains", "Growing Up and Falling in Love",
                                "Nobody Warned Me About Growing Up"),
    "Love and Other Complications": ("Catching Feelings", "Three's a Crowd", "Love With Strings Attached",
                                     "It's Complicated With the Ex", "The Affair"),
    "The End of Life as We Know It": ("Who Survives the End of the World?", "The World Comes Undone",
                                      "An Outbreak Begins", "Earth Under Attack"),
    "Visitors From Beyond": ("The Ghosts Are Still Here", "Evil Has a Hold on Them",
                              "When the Supernatural Moves In"),
    "Beyond Our Planet": ("A Long Way From Earth", "The Battle Beyond Earth", "We're Not Alone in the Universe"),
    "A Glitch in Reality": ("When the Timeline Breaks", "Which World Is Real?",
                             "Caught Between Parallel Worlds", "Here We Go Again"),
}
COLLECTIONS.update(LONG)

_BY_TITLE = defaultdict(list)
for _label, _parts in COLLECTIONS.items():
    for _part in _parts:
        _BY_TITLE[_part].append(_label)


def options(records, supporters, names, anchors, premise):
    """The genre, audience and quality checks are shared with single stories."""
    groups = defaultdict(dict)
    for (context, genre, story), evidence in records.items():
        if len(supporters[context, genre]) < 2:
            continue
        for title in _BY_TITLE.get(story, ()):
            groups[context, genre, title][story] = evidence

    for (context, genre, title), parts in groups.items():
        if title in LONG or len(parts) < 2:
            continue
        support = supporters[context, genre]
        witnessed = {t for t, part in parts.items() if part.keys() & support.keys()}
        if not witnessed:
            continue
        members = {}
        signals = defaultdict(set)
        for t in sorted(parts, key=lambda t: (t not in witnessed, t)):
            for key, proof in parts[t].items():
                if key not in anchors:
                    signals[key].add(t)
                    members.setdefault(key, f"{names[genre]} · {t} · {proof}" if "classification" in proof
                                       else f"{names[genre]} · {proof}")
        if len(members) < 5:
            continue
        links = {k: (frozenset(v), bool(witnessed & v)) for k, v in signals.items()}
        yield premise(title, (f"genre:{genre}", "focus:" + title, "story", "collection"),
                      "This collection explores related stories in a genre you watch.", .30, members, links=links)


def extended(records, supporters, names, anchors, premise):
    """Join individually proven branches across genres within one audience."""
    groups = defaultdict(dict)
    for (context, genre, story), evidence in records.items():
        support = supporters[context, genre]
        if len(support) < 2:
            continue
        witnessed = bool(support.keys() & evidence.keys())
        if genre in {16, 18, 99} and not witnessed:
            continue
        for title in _BY_TITLE.get(story, ()):
            group = groups[context, title]
            for key, proof in evidence.items():
                if key in anchors:
                    continue
                parts, personal = group.setdefault(key, ({}, set()))
                parts.setdefault(story, f"{names[genre]} · {story} · {proof}")
                if witnessed:
                    personal.add(story)
    for (_, title), group in groups.items():
        if len(group) < 20:
            continue
        hits = Counter(t for _, personal in group.values() for t in personal)
        if max(hits.values(), default=0) < 10:
            continue
        links, members = {}, {}
        for key, (parts, personal) in group.items():
            # A crossover may belong to two stories. Count it towards an
            # opening only for the story backed by its displayed evidence.
            lead = min(personal or parts, key=lambda t: (-hits[t], t))
            links[key] = (frozenset(parts), (lead,) if personal else ())
            members[key] = parts[lead]
        yield premise(title, ("story", "focus:" + title, "collection", "shared-premise", "spotlight"),
                      "The first ten share a theme from your watch history. The rest explore related stories.",
                      .29, members, links=links)


def opening(proposal, ranked, size):
    """Choose ten distinct eligible works on a single witnessed branch."""
    if size < 20 or len(ranked) < size:
        return
    branches = defaultdict(list)
    for pos, key in enumerate(ranked):
        for part in proposal.links[key][1]:
            branches[part].append(pos)
    choices = [(sum(positions[:10]), part, positions[:10]) for part, positions in branches.items()
               if len(positions) >= 10]
    for _, _, positions in sorted(choices):
        first = [ranked[pos] for pos in positions]
        used = set(first)
        members = first + [k for k in ranked if k not in used][:size - 10]
        if complete(proposal, members):
            return members


def complete(proposal, members):
    """Enforce both variety and a direct connection after final ordering."""
    if not members:
        return False
    counts = Counter()
    hits = 0
    for key in members:
        parts, connected = proposal.links[key]
        counts.update(parts)
        hits += bool(connected)
    return 3 * hits >= len(members) and 3 * max(counts.values()) <= 2 * len(members)
