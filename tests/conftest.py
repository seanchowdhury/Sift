from __future__ import annotations

import asyncio
import functools

from sift.domain import (
    Candidate,
    Category,
    ChangedFile,
    Confirmed,
    Finding,
    PullRequestFacts,
    Rejected,
    RejectKind,
    Severity,
    Span,
    Triage,
    Verified,
)
from sift.usage import SCHEMA_VERSION, RoleUsage, RunRecord


def make_candidate(
    path: str = "app/db.py",
    start: int = 10,
    end: int | None = None,
    *,
    title: str = "Bug",
    body: str = "The query is built from user input.",
    lens: str = "logic",
    suggestion: str | None = None,
    confidence: int | None = 8,
) -> Candidate:
    return Candidate(Span(path, start, end or start), title, body, lens, confidence, suggestion)


def make_confirmed(
    severity: Severity = Severity.MAJOR,
    category: Category = Category.LOGIC,
    *,
    evidence: str = "cursor.execute(query)",
    confidence: float = 0.9,
    rule: str | None = None,
) -> Confirmed:
    return Confirmed(severity, category, confidence, evidence, "it is reachable", rule)


def make_verified(
    *,
    severity: Severity = Severity.MAJOR,
    category: Category = Category.LOGIC,
    evidence: str = "cursor.execute(query)",
    confidence: float = 0.9,
    rule: str | None = None,
    **candidate_args,
) -> Verified:
    return Verified(
        make_candidate(**candidate_args),
        make_confirmed(severity, category, evidence=evidence, confidence=confidence, rule=rule),
    )


def make_rejected(kind: RejectKind = "refuted", **candidate_args) -> Verified:
    return Verified(make_candidate(**candidate_args), Rejected(kind, "no"))


def make_finding(
    severity: Severity = Severity.MAJOR,
    *,
    path: str = "app/db.py",
    start: int = 10,
    fingerprint: str = "abc123def456",
    rule: str | None = None,
    **candidate_args,
) -> Finding:
    category = Category.RULE if rule else Category.LOGIC
    return Finding(
        make_candidate(path, start, **candidate_args),
        make_confirmed(severity, category, rule=rule),
        fingerprint,
        float(severity),
        (),
    )


def make_triage(*, inline=(), summary=(), carried=(), dismissed: int = 0, rejected: int = 0) -> Triage:
    return Triage(tuple(inline), tuple(summary), tuple(carried), dismissed, rejected)


def make_pr(**overrides) -> PullRequestFacts:
    fields = dict(
        number=7,
        author="alice",
        author_is_bot=False,
        draft=False,
        base_repo="acme/widgets",
        head_repo="acme/widgets",
        base_sha="b" * 40,
        head_sha="e" * 40,
        labels=(),
        additions=10,
        deletions=2,
        url="https://github.com/acme/widgets/pull/7",
    )
    return PullRequestFacts(**{**fields, **overrides})


def make_file(
    path: str,
    patch: str | None = "@@ -1,3 +1,4 @@\n a\n+b\n c\n d",
    status: str = "modified",
    previous_path: str | None = None,
) -> ChangedFile:
    return ChangedFile(path, status, 1, 0, patch, previous_path)


def sync(test):
    """Run an async test function to completion, so the suite needs no async plugin."""

    @functools.wraps(test)
    def wrapper(*args, **kwargs):
        return asyncio.run(test(*args, **kwargs))

    return wrapper


def make_record(**overrides) -> RunRecord:
    fields = dict(
        schema_version=SCHEMA_VERSION,
        sift_version="0.1.0",
        repository="acme/widgets",
        pr_number=7,
        head_sha="e" * 40,
        trigger="pull_request",
        started_at="2026-01-05T10:00:00+00:00",
        finished_at="2026-01-05T10:01:00+00:00",
        outcome="reviewed",
        skip_reason=None,
        files_reviewed=3,
        candidates=4,
        confirmed=2,
        posted_inline=1,
        in_summary=1,
        repeats=0,
        dismissed=0,
        rejected={"refuted": 2},
        incomplete=(),
        usage={"finder": RoleUsage("fm", 2, 1000, 200, 0.05), "verifier": RoleUsage("vm", 4, 800, 40, 0.01)},
        total_usd=0.06,
        approval_mode="off",
        approval_action="none",
        approval_reason=None,
        check_conclusion="success",
        dry_run=False,
    )
    return RunRecord(**{**fields, **overrides})
