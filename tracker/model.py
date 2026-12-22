from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Mapping, Protocol

from discovery.model import MediaType


class Feed(StrEnum):
    HISTORY = "history"
    WATCHLIST = "watchlist"
    PLAYBACK = "playback"
    RATINGS = "ratings"


@dataclass(frozen=True, slots=True)
class MediaRef:
    type: MediaType
    title: str
    year: int | None = None
    tmdb: int | None = None
    imdb: str | None = None
    tvdb: int | None = None
    simkl: int | None = None
    simkl_slug: str | None = None
    simkl_section: str | None = None


@dataclass(frozen=True, slots=True)
class Record:
    key: str
    media: MediaRef
    at: float
    rating: float | None = None
    progress: float | None = None
    season: int | None = None
    episode: int | None = None

    def to_json(self) -> dict:
        data = asdict(self)
        if self.media.simkl is None:
            for field in ("simkl", "simkl_slug", "simkl_section"):
                data["media"].pop(field)
        return data

    @classmethod
    def from_json(cls, data: dict) -> Record:
        return cls(**{**data, "media": MediaRef(**{**data["media"], "type": MediaType.parse(data["media"]["type"])})})


class TrackerProvider(Protocol):
    """Turn provider-specific reads into normalized records for a single account."""

    name: str

    def account(self) -> str: ...
    def revisions(self) -> Mapping[Feed, str | None]: ...
    def read(self, feed: Feed, *, start: float | None = None, end: float | None = None) -> list[Record]: ...
