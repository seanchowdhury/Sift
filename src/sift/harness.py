"""The seam between Sift and the reviewers that find candidate issues.

A `Harness` runs one `ReviewTask` and reports a `HarnessResult` that carries its own `Charge`. `plan_tasks`
turns the config into tasks. `orchestrate` takes (harness, tasks) pairs, prepares one `Workspace` for the harnesses
that need it, runs every task in parallel and folds the results into the `FinderResult` that `run` consumes.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import AbstractContextManager, ExitStack, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from sift.config import SiftConfig
from sift.domain import Candidate, PullRequestFacts
from sift.usage import Billing
from sift.workspace import CheckoutError

log = logging.getLogger("sift")

TASK_TIMEOUT_S = 900.0


@dataclass(frozen=True)
class Concern:
    name: str
    instructions: str


@dataclass(frozen=True)
class ReviewTask:
    concerns: tuple[Concern, ...]
    guidance: str
    timeout_s: float
    hidden: tuple[str, ...] = ()
    area: str = ""  # an orchestrated task's slice of the PR, such as `src`; empty reviews every file
    context: str = ""  # the fenced, untrusted outside context block, or empty
    budget_usd: float | None = None  # the spend the task may use, set only when the harness can be capped

    @property
    def name(self) -> str:
        names = "+".join(c.name for c in self.concerns)
        return f"{names}@{self.area}" if self.area else names


@dataclass(frozen=True)
class Charge:
    """What one pass cost. `usd` is None when the model has no known price. A `subscription` charge is notional."""

    harness: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    usd: float | None
    billing: Billing

    @property
    def spent(self) -> bool:
        return bool(self.prompt_tokens or self.completion_tokens or self.usd)


@dataclass(frozen=True)
class HarnessResult:
    task: str
    candidates: tuple[Candidate, ...]
    charge: Charge
    completed: bool = True
    failed_chunks: bool = False
    unreviewed_files: frozenset[str] = frozenset()
    skipped: bool = False  # not started: its share of the budget was below the minimum

    @classmethod
    def failed(cls, task: str, charge: Charge) -> HarnessResult:
        return cls(task, (), charge, completed=False)

    @classmethod
    def skip(cls, task: str, charge: Charge) -> HarnessResult:
        return cls(task, (), charge, completed=False, skipped=True)


@dataclass(frozen=True)
class Workspace:
    """The PR head checked out in `root`, and the PR's unified diff. One per run, shared by its harnesses."""

    root: Path
    diff: str


class Harness(Protocol):
    @property
    def name(self) -> str: ...
    @property
    def model(self) -> str: ...
    @property
    def billing(self) -> Billing: ...
    @property
    def needs_workspace(self) -> bool: ...

    async def review(self, task: ReviewTask, pr: PullRequestFacts, workspace: Workspace | None) -> HarnessResult:
        """`workspace` is set for a harness with `needs_workspace`, None for the others."""
        ...


class DiffSource(Protocol):
    def compare_diff(self, base: str, head: str) -> str | None: ...


Finder = Callable[
    [PullRequestFacts, SiftConfig, tuple[str, ...], DiffSource, str], Awaitable["FinderResult"]
]  # (pr, config, hidden files, where the diff comes from, GitHub token)
CheckOut = Callable[[str, str, str], AbstractContextManager[Path]]


CONCERNS = {
    c.name: c
    for c in (
        Concern(
            "logic",
            "Focus only on logic errors: wrong conditions, off-by-one, wrong variable, broken control "
            "flow, unhandled None or null, error handling that changes behavior.",
        ),
        Concern(
            "security",
            "Focus only on security: injection, authn and authz gaps, secrets in code, unsafe "
            "deserialization, path traversal, SSRF, missing input validation at trust boundaries.",
        ),
        Concern(
            "concurrency",
            "Focus only on concurrency and state: races, missing locks or awaits, shared mutable "
            "state, non-idempotent retries, ordering assumptions.",
        ),
        Concern(
            "api_contract",
            "Focus only on contracts: breaking changes to public APIs, schemas or CLIs, callers "
            "left inconsistent with a changed signature, changed return types or error semantics.",
        ),
        Concern(
            "tests",
            "Focus only on tests: changed behavior this PR leaves untested, tests it changes that no longer "
            "check what their name says, assertions that cannot fail, and mocks that hide the code under test. "
            "Report a missing test only when the untested path is where a bug would likely be.",
        ),
        Concern(
            "rules",
            "Check the changed code only against the team's rules in REVIEW.md below. Report a finding "
            "only where code this PR adds or changes breaks a specific rule. Start each issue's content "
            "with the rule's name exactly as REVIEW.md writes it, then say what breaks it. Rules may "
            "cover design, structure or style; report those too. Do not report bugs or anything no rule "
            "asks for. An empty list is a good answer.",
        ),
    )
}


PAIRED = (("logic", "api_contract"), ("security", "concurrency"))  # the passes of a `standard` review


def lens_groups(level: str, focus: tuple[str, ...]) -> list[tuple[str, ...]]:
    """One pass at `quick`, one per concern at `deep`. At `standard`, two paired passes, and its own pass for each
    concern outside the pairs, such as `tests`."""
    if level == "quick":
        groups = [focus]
    elif level == "deep":
        groups = [(concern,) for concern in focus]
    else:
        paired = {concern for pair in PAIRED for concern in pair}
        groups = [tuple(c for c in focus if c in pair) for pair in PAIRED]
        groups += [(c,) for c in focus if c not in paired]
    return [g for g in groups if g]


def guidance_text(config: SiftConfig) -> str:
    return (
        "Repository review guidance (from REVIEW.md on the base branch):\n" + config.guidance if config.guidance else ""
    )


def plan_tasks(config: SiftConfig, hidden: tuple[str, ...] = (), timeout_s: float = TASK_TIMEOUT_S) -> list[ReviewTask]:
    """The lens tasks, plus one task that checks REVIEW.md's rules when the base branch has one.

    `hidden` are changed files the finder must not read: ignored, generated and mechanical ones."""
    guidance = guidance_text(config)
    groups = [
        tuple(CONCERNS[lens] for lens in group) for group in lens_groups(config.review.level, config.review.concerns)
    ]
    if config.guidance:
        groups.append((CONCERNS["rules"],))
    return [ReviewTask(group, guidance, timeout_s, hidden) for group in groups]


@dataclass(frozen=True)
class FinderResult:
    candidates: tuple[Candidate, ...] = ()
    failed_passes: int = 0
    completed_passes: int = 0
    skipped_passes: int = 0
    unreviewed_files: frozenset[str] = frozenset()
    charges: tuple[Charge, ...] = ()  # one per pass that spent anything

    @classmethod
    def of(cls, results: Sequence[HarnessResult]) -> FinderResult:
        return cls(
            candidates=tuple(c for r in results for c in r.candidates),
            failed_passes=sum((not r.completed and not r.skipped) or r.failed_chunks for r in results),
            completed_passes=sum(r.completed for r in results),
            skipped_passes=sum(r.skipped for r in results),
            unreviewed_files=frozenset().union(*(r.unreviewed_files for r in results)),
            charges=tuple(r.charge for r in results if r.charge.spent),
        )


class WorkspaceError(RuntimeError):
    pass


@asynccontextmanager
async def prepared(
    pr: PullRequestFacts, source: DiffSource, github_token: str, check_out: CheckOut
) -> AsyncIterator[Workspace]:
    """The PR's diff and a checkout of its head, deleted on exit. Git and GitHub run off the event loop."""
    diff = await asyncio.to_thread(source.compare_diff, pr.base_sha, pr.head_sha)
    if diff is None:
        raise WorkspaceError(f"GitHub could not give the diff of {pr.base_sha[:7]}...{pr.head_sha[:7]}")
    stack = ExitStack()
    try:
        try:
            root = await asyncio.to_thread(stack.enter_context, check_out(pr.base_repo, pr.head_sha, github_token))
        except CheckoutError as error:
            raise WorkspaceError(f"could not check out {pr.head_sha[:7]}: {error}") from error
        yield Workspace(root, diff)
    finally:
        await asyncio.to_thread(stack.close)


async def orchestrate(
    plan: Sequence[tuple[Harness, Sequence[ReviewTask]]],
    pr: PullRequestFacts,
    source: DiffSource,
    github_token: str,
    check_out: CheckOut,
) -> FinderResult:
    """Run every harness's tasks in parallel and fold the results. The workspace is prepared once, and only if
    some harness needs it. When it cannot be, those harnesses' passes fail and the others still run."""
    async with prepared_if_needed(plan, pr, source, github_token, check_out) as workspace:

        async def review(harness: Harness, task: ReviewTask) -> HarnessResult:
            if not harness.needs_workspace:
                return await harness.review(task, pr, None)
            if workspace is None:
                return HarnessResult.failed(task.name, Charge(harness.name, harness.model, 0, 0, 0.0, harness.billing))
            return await harness.review(task, pr, workspace)

        return FinderResult.of(await asyncio.gather(*(review(h, t) for h, tasks in plan for t in tasks)))


@asynccontextmanager
async def prepared_if_needed(
    plan: Sequence[tuple[Harness, Sequence[ReviewTask]]],
    pr: PullRequestFacts,
    source: DiffSource,
    github_token: str,
    check_out: CheckOut,
) -> AsyncIterator[Workspace | None]:
    if not any(harness.needs_workspace for harness, _ in plan):
        yield None
        return
    try:
        async with prepared(pr, source, github_token, check_out) as workspace:
            yield workspace
    except WorkspaceError as error:
        log.error("%s", error)
        yield None
