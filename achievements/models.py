"""Data model for Margin achievements.

An achievement is defined once (``AchievementDefinition``) in terms of a
single metric measured from real app activity -- books finished, seconds
listened, or consecutive reading days -- and a threshold on that metric.
A reader's progress toward, and unlocking of, a definition is tracked
separately as ``AchievementState``, so definitions stay immutable and
shared while state is per-reader and serializable to plain JSON data
(for the persistence layer that will store it under ``data/``).

This module is pure data and validation: it does not read app events,
persist anything, or decide when a metric changes. Those are later
increments built on top of these types.
"""
from dataclasses import dataclass


# Metrics are the only quantities achievements may be defined over. They
# name values the app already tracks conceptually (finished books,
# listening time, reading streaks) without coupling this package to how
# server.py happens to store them today.
METRICS = frozenset({"books_finished", "listening_seconds", "streak_days"})


@dataclass(frozen=True)
class AchievementDefinition:
    """One unlockable achievement: a threshold on a single metric."""

    id: str
    title: str
    description: str
    metric: str
    threshold: int

    def __post_init__(self):
        if not self.id or not self.id.strip():
            raise ValueError("achievement id must be non-empty")
        if self.id != self.id.strip() or any(c.isspace() for c in self.id):
            raise ValueError("achievement id must not contain whitespace")
        if not self.title:
            raise ValueError("achievement title must be non-empty")
        if self.metric not in METRICS:
            raise ValueError(f"unknown achievement metric: {self.metric!r}")
        if not isinstance(self.threshold, int) or self.threshold <= 0:
            raise ValueError("achievement threshold must be a positive int")


@dataclass
class AchievementState:
    """A reader's progress toward one achievement.

    ``progress`` is the reader's current value of the definition's metric
    (for example, books finished so far). ``unlocked_at`` is an ISO 8601
    timestamp string set once when the threshold is first reached, or
    ``None`` while the achievement is still locked. Keeping the timestamp
    as a string makes the state trivially JSON-serializable, matching
    Margin's other on-disk JSON sidecars.
    """

    achievement_id: str
    progress: int = 0
    unlocked_at: str | None = None

    def __post_init__(self):
        if not self.achievement_id:
            raise ValueError("achievement_id must be non-empty")
        if self.progress < 0:
            raise ValueError("achievement progress must not be negative")

    @property
    def is_unlocked(self):
        return self.unlocked_at is not None

    def to_dict(self):
        return {
            "achievement_id": self.achievement_id,
            "progress": self.progress,
            "unlocked_at": self.unlocked_at,
        }

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            raise ValueError("achievement state must be a mapping")
        return cls(
            achievement_id=data["achievement_id"],
            progress=data.get("progress", 0),
            unlocked_at=data.get("unlocked_at"),
        )


# The initial catalog. Thresholds within each metric are strictly
# increasing so later unlock-detection can report the next tier cleanly.
DEFINITIONS = (
    AchievementDefinition(
        id="first_book_finished",
        title="First Book Finished",
        description="Finish your first book in Margin.",
        metric="books_finished",
        threshold=1,
    ),
    AchievementDefinition(
        id="five_books_finished",
        title="Five Books Finished",
        description="Finish five books in Margin.",
        metric="books_finished",
        threshold=5,
    ),
    AchievementDefinition(
        id="ten_books_finished",
        title="Ten Books Finished",
        description="Finish ten books in Margin.",
        metric="books_finished",
        threshold=10,
    ),
    AchievementDefinition(
        id="first_hour_listened",
        title="First Hour Listened",
        description="Listen to one hour of narration.",
        metric="listening_seconds",
        threshold=3600,
    ),
    AchievementDefinition(
        id="ten_hours_listened",
        title="Ten Hours Listened",
        description="Listen to ten hours of narration.",
        metric="listening_seconds",
        threshold=36000,
    ),
    AchievementDefinition(
        id="hundred_hours_listened",
        title="One Hundred Hours Listened",
        description="Listen to one hundred hours of narration.",
        metric="listening_seconds",
        threshold=360000,
    ),
    AchievementDefinition(
        id="seven_day_streak",
        title="Seven-Day Streak",
        description="Read or listen on seven consecutive days.",
        metric="streak_days",
        threshold=7,
    ),
    AchievementDefinition(
        id="thirty_day_streak",
        title="Thirty-Day Streak",
        description="Read or listen on thirty consecutive days.",
        metric="streak_days",
        threshold=30,
    ),
)

DEFINITIONS_BY_ID = {definition.id: definition for definition in DEFINITIONS}


def get_definition(achievement_id):
    """Return the definition for ``achievement_id``, or ``None``."""
    return DEFINITIONS_BY_ID.get(achievement_id)
