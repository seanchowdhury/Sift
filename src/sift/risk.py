"""How risky a PR is, which decides who must review it.

A PR carries at most one `sift:risk:<level>` label. Sift sets it, and a person with write access can set it by
hand to override Sift. `read_risk` is the one place the rest of Sift learns a PR's level from.
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import IntEnum

from sift.domain import PullRequestFacts
from sift.globs import matches

LABEL_PREFIX = "sift:risk:"


class RiskLevel(IntEnum):
    """Ordered, so `max()` gives the higher of two levels."""

    LOW = 1  # needs no human eyes, such as a docs-only change
    NORMAL = 2  # reviewed as usual
    HIGH = 3  # needs a human review even when Sift finds nothing

    @classmethod
    def parse(cls, value: object) -> RiskLevel | None:
        if isinstance(value, str):
            return cls.__members__.get(value.strip().upper())
        return None

    @property
    def label(self) -> str:
        return LABEL_PREFIX + self.name.lower()


RISK_LABELS = frozenset(level.label for level in RiskLevel)


def level_of_label(label: str) -> RiskLevel | None:
    """The level a `sift:risk:<level>` label names, case ignored. None for any other label."""
    name = label.strip().casefold()
    if not name.startswith(LABEL_PREFIX):
        return None
    return RiskLevel.parse(name.removeprefix(LABEL_PREFIX))


def read_risk(pr: PullRequestFacts) -> RiskLevel:
    """The PR's level from its label; NORMAL when it has none. Should it carry two, the higher one wins."""
    levels = [level for label in pr.labels if (level := level_of_label(label)) is not None]
    return max(levels, default=RiskLevel.NORMAL)


def path_risk(paths: Iterable[str], low: Iterable[str], high: Iterable[str]) -> RiskLevel:
    """The level `risk:` path rules give a set of changed files.

    HIGH when any file matches a `high` pattern, LOW when every file matches a `low` pattern, else NORMAL. A PR
    that changes no files is NORMAL, so an empty diff never earns the low level.
    """
    paths, low, high = list(paths), tuple(low), tuple(high)
    if any(matches(path, high) for path in paths):
        return RiskLevel.HIGH
    if paths and low and all(matches(path, low) for path in paths):
        return RiskLevel.LOW
    return RiskLevel.NORMAL
