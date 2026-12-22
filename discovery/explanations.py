"""What each configuration choice actually does, in plain language (P7.11 visual configuration contract).

Static data only: importing this module runs no engine, no provider and no network request. The Homepage
Studio (Agent 1) renders these explanations and illustrative examples; the engine (Agent 2) keeps them true.
Every sentence describes current engine and dashboard behaviour (docs/VISUAL_CONFIGURATION.md has the
references). Example shelf names show the *kind* of shelf a choice produces; they are not promises, and real
shelves depend on the user's history and on the metadata found at refresh.

Shape: ``CHOICES[choice][value] = {"label", "summary", "details": [...], "examples": [...]}``.
"""
from __future__ import annotations

from typing import Any

CHOICES: dict[str, dict[str, dict[str, Any]]] = {
    "discovery": {
        "standard": {
            "label": "Standard",
            "summary": "General discovery from TMDB metadata, without personalization.",
            "details": [
                "Shelves come from broadly loved themes: microgenres, world cinema, decades, hidden gems.",
                "Curata filters completed titles locally using synced watch history. Completed titles are hidden by default.",
                "Started series can appear by default. Hide started series also excludes shows with watch history or in-progress episodes.",
                "Your explicit exclusions still apply. Manual and pinned collections keep the titles you chose.",
            ],
            "examples": ["Coming-of-Age Stories", "French Cinema Worth Discovering", "Highest-Rated Films of the 1970s"],
        },
        "personalized": {
            "label": "Personalized",
            "summary": "Uses your synced tracker preferences to choose and rank shelves.",
            "details": [
                "Because You Watched shelves use viewing history and personal ratings when available. "
                "Because You Loved requires favourite titles or personal ratings of 8/10 or higher.",
                "Curata can read personal ratings from Trakt, MDBList and SIMKL. Only Trakt supplies favourites.",
                "Shelves feature your favourite directors and actors, and your genres, languages and eras seen from "
                "new angles.",
                "Synced watch history hides completed titles by default. Started series can appear unless you enable Hide started series.",
                "Your explicit exclusions still apply. Manual and pinned collections keep the titles you chose.",
                "Without synced tracker preferences it falls back to Standard discovery.",
            ],
            "examples": ["Because You Watched Arrival", "Explore the Worlds of Hayao Miyazaki",
                         "Underrated Sci-Fi Movies"],
        },
        "ai": {
            "label": "AI-enhanced",
            "summary": "An AI plans this group's themes; Standard planning is the fallback.",
            "details": [
                "It runs only when AI is enabled for this deployment and within budget. Otherwise the Standard planner "
                "runs and nothing is sent.",
                "Every AI theme is validated against the same filters and naming rules before use.",
                "Personalization is a separate choice. Tracker context can be shared only when it is on, and only "
                "at the privacy level saved for AI.",
            ],
            "examples": ["Korean Revenge Thrillers", "Secrets in Small Towns"],   # titles the P8b rules allow
        },
    },
    "balance": {
        "familiar": {
            "label": "Familiar",
            "summary": "Stay close to your tastes and the themes you choose.",
            "details": [
                "Curata favors close matches to your interests when choosing themes and titles.",
                "Your shelf rules and filters still apply.",
            ],
            "examples": ["Sci-Fi Adventures", "Thrillers of the 2010s"],
        },
        "balanced": {
            "label": "Balanced",
            "summary": "Mix close matches with related themes and ideas.",
            "details": ["Curata can explore different sides of your interests while keeping each shelf on theme."],
            "examples": ["Revenge Thrillers", "Highly Rated Crime Series"],
        },
        "exploratory": {
            "label": "Exploratory",
            "summary": "Branch out into related genres and less obvious themes.",
            "details": [
                "Curata can reach further from your usual tastes while staying within each shelf’s rules and filters.",
            ],
            "examples": ["Sci-Fi Mysteries", "Psychological Horror Movies"],
        },
    },
    "rotation": {
        "new_themes": {
            "label": "New themes",
            "summary": "Every refresh gives each automatic shelf a new theme and new titles.",
            "details": [
                "Themes are chosen for the whole group at once, so shelves complement each other.",
                "A theme shown in the last rotations (Repetition setting, 3 by default) is not repeated unless "
                "nothing else fills the shelf.",
            ],
            "examples": ["Rotation 1: Conspiracy Thrillers", "Rotation 2: Thrillers of the 1980s"],
        },
        "fixed_themes": {
            "label": "Fixed themes",
            "summary": "Each shelf keeps its theme; its titles refresh.",
            "details": ["The shelf name and rules stay the same. Each refresh prefers titles not shown recently."],
            "examples": ["Trending Movies This Week", "Highly Rated Westerns"],
        },
        "none": {
            "label": "No automatic changes",
            "summary": "Shelves change only when you edit them.",
            "details": ["Nothing is regenerated on a schedule."],
            "examples": [],
        },
    },
    "theme_source": {
        "dynamic": {
            "label": "Dynamic theme",
            "summary": "The planner picks this shelf's theme each rotation from your interests and the group.",
            "details": [
                "It avoids themes and people already on the page and steers away from repeating a subject or "
                "approach, so the group stays varied.",
                "Shelves you configured yourself are never replaced. They count towards that variety.",
            ],
            "examples": ["Explore the Worlds of Hayao Miyazaki", "Anime Films That Keep You Guessing"],
        },
        "fixed": {
            "label": "Fixed theme",
            "summary": "You choose the theme. Only its titles refresh.",
            "details": ["The same rules run every refresh; only the titles change."],
            "examples": ["Highly Rated Korean Films"],
        },
        "pool": {
            "label": "Theme pool",
            "summary": "The shelf rotates only among the themes you selected.",
            "details": [
                "Each rotation the planner picks one of your themes, with the same variety rules as dynamic "
                "shelves.",
                "A pool theme without enough matching titles is skipped for that rotation.",
                "Your avoid lists still apply to every pool theme.",
            ],
            "examples": ["Heist Movies", "Whodunit Mysteries", "Cyberpunk Worlds"],
        },
    },
    "strategy_preferences": {
        "watched": {
            "label": "Recently watched",
            "summary": "Because You Watched shelves, Top Picks, and shelves about genres you have been watching lately.",
            "details": ["More also allows a second Because You Watched shelf on the page. It still has to beat the "
                        "alternatives."],
            "examples": ["Because You Watched Arrival", "Because You've Been Watching Horror"],
        },
        "genres": {
            "label": "Favourite genres",
            "summary": "Genre collections, eras, new releases, shorter picks and highly rated titles. "
                       "Story and mood collections are considered separately.",
            "details": [],
            "examples": ["Thrillers of the 1990s", "Mind-Bending Sci-Fi", "Highly Rated Thrillers"],
        },
        "creators": {
            "label": "Favourite creators",
            "summary": "Directors and actors you return to.",
            "details": ["A person already featured elsewhere on the homepage is not featured again."],
            "examples": ["From Directors You Love", "Starring Song Kang-ho"],
        },
        "hidden_gems": {
            "label": "Hidden gems",
            "summary": "Well-rated titles that fewer people have seen.",
            "details": ["\"Underrated\" needs a minimum number of audience ratings and at least a year since release, "
                        "so it rests on settled evidence."],
            "examples": ["Underrated Thrillers", "Underrated Thrillers of the 1990s"],
        },
        "exploration": {
            "label": "Exploration",
            "summary": "Genres next to yours, interests you see less of, and international cinema.",
            "details": [],
            "examples": ["Highly Rated Horror Movies", "Korean Cinema Worth Discovering"],
        },
    },
}

LEVELS = {
    "less": "Less: these shelves appear less often.",
    "balanced": "Balanced: no preference.",
    "more": "More: these shelves appear more often.",
}
STRATEGY_NOTE = ("Strategy preferences apply to For You groups only. They shift how often each kind of shelf is "
                 "chosen; they never guarantee or forbid one, and they never override your filters.")
RATINGS_NOTE = ("Ratings are TMDB audience ratings. Names say \"Highly Rated\" or \"Underrated\", never "
                "\"Acclaimed\", because no critic or award data is used.")


def explain(choice: str, value: str) -> dict[str, Any]:
    """The explanation for one choice value (KeyError for an unknown choice or value)."""
    return dict(CHOICES[choice][value])
