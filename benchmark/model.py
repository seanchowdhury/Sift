"""The benchmark's data: the cases it reviews, the role mappings it compares, and what one review produced.

Every value here round-trips through JSON, so a run and its scoring can happen on different machines.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any, Literal

# What happened to one finder candidate: the verifier's reject kind, or confirmed.
Verdict = Literal["confirmed", "refuted", "unsure", "out_of_scope", "error", "budget"]


@dataclass(frozen=True)
class Issue:
    """A known defect that a reviewer is expected to find. Some have no recorded location (all three None)."""

    id: str
    title: str
    description: str
    path: str | None
    start: int | None
    end: int | None


@dataclass(frozen=True)
class Case:
    """One pull request with known defects."""

    id: str  # "<repo>#<number>", unique in the case set
    pr_url: str
    issues: tuple[Issue, ...]

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Case:
        return cls(data["id"], data["pr_url"], tuple(Issue(**i) for i in data["issues"]))


@dataclass(frozen=True)
class RoleMap:
    """A role mapping under test: a name and the models for each role."""

    name: str
    finder: str
    verifier: str
    summarizer: str
    orchestrate: Mapping[str, Any] | None = None  # the `orchestrate:` section of .sift.yml; its cases count as labeled
    review: Mapping[str, Any] | None = None  # the `review:` section of .sift.yml, such as `level: deep`


@dataclass(frozen=True)
class Location:
    path: str
    start: int
    end: int


@dataclass(frozen=True)
class CandidateOut:
    """A finder candidate and what the verifier said about it."""

    where: Location
    title: str
    body: str
    verdict: Verdict
    found_by: tuple[str, ...] = ()  # `harness/task` of each reviewer that reported it; empty unless orchestrated


@dataclass(frozen=True)
class PostedOut:
    """A finding Sift would post: inline, or in the review's collapsed list."""

    where: Location
    title: str
    body: str
    severity: str
    inline: bool
    found_by: tuple[str, ...] = ()


@dataclass(frozen=True)
class RoleCost:
    model: str
    calls: int
    prompt_tokens: int
    completion_tokens: int
    usd: float


@dataclass(frozen=True)
class Outcome:
    """What one review of one case under one mapping produced."""

    mapping: str
    case: str
    seconds: float
    error: str | None  # set when the review crashed; the lists are then empty
    skipped: str | None  # set when Sift decided not to review
    incomplete: tuple[str, ...]  # Coverage.problems: the review ran but did not cover everything
    cost: Mapping[str, RoleCost]  # by role
    candidates: tuple[CandidateOut, ...]
    posted: tuple[PostedOut, ...]
    merged: int = 0  # candidates folded into another before verification: one verifier call saved each

    @property
    def usd(self) -> float:
        return sum(c.usd for c in self.cost.values())

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)

    @classmethod
    def from_json(cls, text: str) -> Outcome:
        d = json.loads(text)

        def loc(x: Mapping[str, Any]) -> Location:
            return Location(**x)

        return cls(
            mapping=d["mapping"],
            case=d["case"],
            seconds=d["seconds"],
            error=d["error"],
            skipped=d["skipped"],
            incomplete=tuple(d["incomplete"]),
            cost={role: RoleCost(**c) for role, c in d["cost"].items()},
            candidates=tuple(
                CandidateOut(**{**c, "where": loc(c["where"]), "found_by": tuple(c.get("found_by", ()))})
                for c in d["candidates"]
            ),
            posted=tuple(
                PostedOut(**{**p, "where": loc(p["where"]), "found_by": tuple(p.get("found_by", ()))})
                for p in d["posted"]
            ),
            merged=d.get("merged", 0),
        )
