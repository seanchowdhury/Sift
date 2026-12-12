"""The seam between Sift and the reviewers that find candidate issues.

A `Harness` runs one `ReviewTask` and reports a `HarnessResult`. `plan_tasks` turns the config into tasks,
and `orchestrate` runs them in parallel and folds the results into the `FinderResult` that `run` consumes.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from sift.config import SiftConfig
from sift.domain import Candidate

DEFAULT_TIMEOUT_S = 900.0


@dataclass(frozen=True)
class Concern:
    name: str
    instructions: str


@dataclass(frozen=True)
class ReviewTask:
    pr_url: str
    concerns: tuple[Concern, ...]
    guidance: str
    timeout_s: float

    @property
    def name(self) -> str:
        return "+".join(c.name for c in self.concerns)


@dataclass(frozen=True)
class HarnessResult:
    harness: str
    task: str
    candidates: tuple[Candidate, ...]
    completed: bool
    failed_chunks: bool
    unreviewed_files: frozenset[str]
    prompt_tokens: int
    completion_tokens: int
    usd: float | None = None  # what the harness says the pass cost; None prices the tokens with LiteLLM
    model: str | None = None  # the model that really ran, when it is not the finder role's id


class Harness(Protocol):
    name: str

    async def review(self, task: ReviewTask) -> HarnessResult: ...


CONCERNS = {c.name: c for c in (
    Concern("logic", "Focus only on logic errors: wrong conditions, off-by-one, wrong variable, broken control "
                     "flow, unhandled None or null, error handling that changes behavior."),
    Concern("security", "Focus only on security: injection, authn and authz gaps, secrets in code, unsafe "
                        "deserialization, path traversal, SSRF, missing input validation at trust boundaries."),
    Concern("concurrency", "Focus only on concurrency and state: races, missing locks or awaits, shared mutable "
                           "state, non-idempotent retries, ordering assumptions."),
    Concern("api_contract", "Focus only on contracts: breaking changes to public APIs, schemas or CLIs, callers "
                            "left inconsistent with a changed signature, changed return types or error semantics."),
    Concern("rules", "Check the changed code only against the team's rules in REVIEW.md below. Report a finding "
                     "only where code this PR adds or changes breaks a specific rule. Start each issue's content "
                     "with the rule's name exactly as REVIEW.md writes it, then say what breaks it. Rules may "
                     "cover design, structure or style; report those too. Do not report bugs or anything no rule "
                     "asks for. An empty list is a good answer."),
)}


def lens_groups(level: str, lenses: tuple[str, ...]) -> list[tuple[str, ...]]:
    """One pass at `quick`, two paired passes at `standard`, one pass per lens at `deep`."""
    if level == "quick":
        groups = [lenses]
    elif level == "deep":
        groups = [(lens,) for lens in lenses]
    else:
        groups = [tuple(lens for lens in lenses if lens in ("logic", "api_contract")),
                  tuple(lens for lens in lenses if lens in ("security", "concurrency"))]
    return [g for g in groups if g]


def plan_tasks(config: SiftConfig, pr_url: str, timeout_s: float = DEFAULT_TIMEOUT_S) -> list[ReviewTask]:
    """The lens tasks, plus one task that checks REVIEW.md's rules when the base branch has one."""
    guidance = ("Repository review guidance (from REVIEW.md on the base branch):\n" + config.guidance
                if config.guidance else "")
    groups = [tuple(CONCERNS[lens] for lens in group)
              for group in lens_groups(config.review.level, config.review.lenses)]
    if config.guidance:
        groups.append((CONCERNS["rules"],))
    return [ReviewTask(pr_url, group, guidance, timeout_s) for group in groups]


@dataclass(frozen=True)
class FinderResult:
    candidates: tuple[Candidate, ...] = ()
    failed_passes: int = 0
    completed_passes: int = 0
    unreviewed_files: frozenset[str] = frozenset()
    prompt_tokens: int = 0
    completion_tokens: int = 0
    usd: float | None = None
    model: str | None = None

    @classmethod
    def of(cls, results: Sequence[HarnessResult]) -> FinderResult:
        return cls(
            candidates=tuple(c for r in results for c in r.candidates),
            failed_passes=sum(not r.completed or r.failed_chunks for r in results),
            completed_passes=sum(r.completed for r in results),
            unreviewed_files=frozenset().union(*(r.unreviewed_files for r in results)),
            prompt_tokens=sum(r.prompt_tokens for r in results),
            completion_tokens=sum(r.completion_tokens for r in results),
            usd=None if any(r.usd is None for r in results) else sum(r.usd or 0.0 for r in results),
            model=next((r.model for r in results if r.model), None),
        )


async def orchestrate(tasks: Sequence[ReviewTask], harness: Harness) -> FinderResult:
    """Run every task in parallel and fold the results."""
    return FinderResult.of(await asyncio.gather(*(harness.review(t) for t in tasks)))
