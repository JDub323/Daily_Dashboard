"""Typed contracts for the dashboard: persisted models and API bodies.

`domain` defines the SQLite tables. `api` defines what crosses HTTP. They are
kept separate on purpose -- state.json's storage format *was* the API payload,
which is what allowed a stale browser tab to full-replace the whole file.
"""

from . import api, common, domain
from .common import (
    Base,
    ChessOutcome,
    ChessStatus,
    EntrySource,
    HealthMetric,
    MathOutcome,
    MathStatus,
    Provenance,
    Rating,
    Score,
    SessionKind,
    Track,
    Url,
)
from .domain import (
    ChessAttempt,
    ChessPuzzle,
    DayCompletion,
    HealthEntry,
    Link,
    MathAttempt,
    MathProblem,
    PlanGroup,
    PrescribedBlock,
    RatingEvent,
    Readiness,
    SentenceGrade,
    TheoremCard,
    TheoremDraw,
    TopicInfo,
    TrainingSession,
    WordGrade,
    WordOfDay,
)

__all__ = [
    # scalars + enums
    "Base",
    # tables
    "ChessAttempt",
    "ChessOutcome",
    "ChessPuzzle",
    "ChessStatus",
    "DayCompletion",
    "EntrySource",
    "HealthEntry",
    "HealthMetric",
    "Link",
    "MathAttempt",
    "MathOutcome",
    "MathProblem",
    "MathStatus",
    "PlanGroup",
    "PrescribedBlock",
    "Provenance",
    "Rating",
    "RatingEvent",
    "Readiness",
    "Score",
    "SentenceGrade",
    "SessionKind",
    "TheoremCard",
    "TheoremDraw",
    "TopicInfo",
    "Track",
    "TrainingSession",
    "Url",
    "WordGrade",
    "WordOfDay",
    "api",
    "common",
    "domain",
]
