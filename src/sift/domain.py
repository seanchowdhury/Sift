"""Types shared by the pipeline stages.

Each stage returns a new type instead of filling optional fields on one record,
so a value that has not been verified cannot be ranked or posted.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum, StrEnum, auto
from typing import Literal


class Severity(IntEnum):
    NIT = 1
    MINOR = 2
    MAJOR = 3
    BLOCKER = 4

    @classmethod
    def parse(cls, value: object) -> Severity | None:
        if isinstance(value, str):
            return cls.__members__.get(value.strip().upper())
        return None

    @property
    def label(self) -> str:
        return self.name.lower()


class Category(StrEnum):
    LOGIC = auto()
    SECURITY = auto()
    CONCURRENCY = auto()
    API_CONTRACT = auto()
    PERFORMANCE = auto()
    DATA_LOSS = auto()
    ERROR_HANDLING = auto()
    STYLE = auto()
    NAMING = auto()
    DOCS = auto()
    TESTS = auto()
    SPECULATIVE = auto()
    RULE = auto()

    @classmethod
    def parse(cls, value: object) -> Category | None:
        if isinstance(value, str):
            try:
                return cls(value.strip().lower())
            except ValueError:
                return None
        return None


DEFAULT_OFF: frozenset[Category] = frozenset(
    {Category.STYLE, Category.NAMING, Category.DOCS, Category.TESTS, Category.SPECULATIVE}
)


@dataclass(frozen=True)
class Span:
    path: str
    start: int
    end: int

    def __post_init__(self) -> None:
        if not self.path or self.start < 1 or self.end < self.start:
            raise ValueError(f"invalid span {self.path}:{self.start}-{self.end}")

    def __str__(self) -> str:
        if self.start == self.end:
            return f"{self.path}:{self.start}"
        return f"{self.path}:{self.start}-{self.end}"


@dataclass(frozen=True)
class Candidate:
    span: Span
    title: str
    body: str
    lens: str
    finder_confidence: int | None
    suggestion: str | None
    found_by: tuple[str, ...] = ()  # `harness/task` of each reviewer that reported it; set only when orchestrated
    related: tuple[Span, ...] = ()  # other places the same defect shows up

    @property
    def from_rules_pass(self) -> bool:
        """Whether the finder's REVIEW.md rules pass raised it (lens `rules` or `rules@<area>`). Only those may
        become rule findings, so a verifier steered by the diff cannot turn a bug into advisory rule text."""
        return self.lens.partition("@")[0] == "rules"


@dataclass(frozen=True)
class Explanation:
    """A finding in everyday words, for a reader who doesn't know the code: the problem, a concrete
    "what would happen", and why it matters to users or the business."""

    problem: str
    scenario: str
    impact: str


@dataclass(frozen=True)
class PrSummary:
    """A PR in everyday words: what it does, why, and where to look. `why` and `look` may be empty."""

    does: str
    why: str = ""
    look: str = ""


@dataclass(frozen=True)
class Confirmed:
    severity: Severity
    category: Category
    confidence: float
    evidence: str
    reason: str
    rule: str | None = None
    explanation: Explanation | None = None


RejectKind = Literal["refuted", "unsure", "out_of_scope", "error", "budget"]


@dataclass(frozen=True)
class Rejected:
    kind: RejectKind
    reason: str


Verdict = Confirmed | Rejected


@dataclass(frozen=True)
class Verified:
    candidate: Candidate
    verdict: Verdict


@dataclass(frozen=True)
class Finding:
    candidate: Candidate
    confirmed: Confirmed
    fingerprint: str
    score: float
    also_found_by: tuple[str, ...]

    @property
    def severity(self) -> Severity:
        return self.confirmed.severity

    @property
    def span(self) -> Span:
        return self.candidate.span

    @property
    def rule(self) -> str | None:
        return self.confirmed.rule

    def blocks(self, rules_block: bool) -> bool:
        """Whether this finding may count against approval and the check at all."""
        return rules_block or self.rule is None


@dataclass(frozen=True)
class Triage:
    inline: tuple[Finding, ...]
    summary: tuple[Finding, ...]
    carried: tuple[Finding, ...]
    dismissed: int
    rejected: int

    @property
    def repeats(self) -> int:
        return len(self.carried)

    @property
    def survivors(self) -> tuple[Finding, ...]:
        return self.inline + self.summary + self.carried


@dataclass(frozen=True)
class ChangedFile:
    path: str
    status: str
    additions: int
    deletions: int
    patch: str | None
    previous_path: str | None = None


@dataclass(frozen=True)
class PullRequestFacts:
    number: int
    author: str
    author_is_bot: bool
    draft: bool
    base_repo: str
    head_repo: str | None
    base_sha: str
    head_sha: str
    labels: tuple[str, ...]
    additions: int
    deletions: int
    url: str
    title: str = ""
    body: str = ""
    head_ref: str = ""  # the PR's branch name
    merged_at: str | None = None
    created_at: str | None = None

    @property
    def is_fork(self) -> bool:
        return self.head_repo is None or self.head_repo.lower() != self.base_repo.lower()

    @property
    def lines_changed(self) -> int:
        return self.additions + self.deletions


@dataclass(frozen=True)
class Coverage:
    failed_passes: int = 0
    no_pass_completed: bool = False
    unreviewed_files: tuple[str, ...] = ()
    budget_exhausted: bool = False
    verifier_errors: int = 0
    threads_unreadable: bool = False
    skipped_tasks: int = 0

    @property
    def problems(self) -> tuple[str, ...]:
        found = []
        if self.no_pass_completed:
            found.append("no finder pass completed")
        elif self.failed_passes:
            found.append(f"{self.failed_passes} finder pass(es) failed")
        if self.skipped_tasks:
            found.append(f"{self.skipped_tasks} finder task(s) skipped: the budget left each under the minimum")
        if self.unreviewed_files:
            found.append(f"{len(self.unreviewed_files)} file(s) not fully reviewed")
        if self.budget_exhausted:
            found.append("the review budget ran out")
        if self.verifier_errors:
            found.append(f"{self.verifier_errors} finding(s) could not be verified")
        if self.threads_unreadable:
            found.append("earlier review threads could not be read")
        return tuple(found)

    @property
    def complete(self) -> bool:
        return not self.problems
