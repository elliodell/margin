"""Achievements for Margin: definitions and per-reader unlock state.

The package is built in small increments: ``models`` (this increment)
holds the definition catalog and unlock-state data model. Event-driven
unlock detection, persistence, and API/UI hooks will build on it.
"""
from .models import (
    DEFINITIONS,
    DEFINITIONS_BY_ID,
    METRICS,
    AchievementDefinition,
    AchievementState,
    get_definition,
)

__all__ = [
    "DEFINITIONS",
    "DEFINITIONS_BY_ID",
    "METRICS",
    "AchievementDefinition",
    "AchievementState",
    "get_definition",
]
