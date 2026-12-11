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


def make_candidate(path: str = "app/db.py", start: int = 10, end: int | None = None, *, title: str = "Bug",
                   body: str = "The query is built from user input.", lens: str = "logic",
                   suggestion: str | None = None, confidence: int | None = 8) -> Candidate:
    return Candidate(Span(path, start, end or start), title, body, lens, confidence, suggestion)


def make_confirmed(severity: Severity = Severity.MAJOR, category: Category = Category.LOGIC, *,
                   evidence: str = "cursor.execute(query)", confidence: float = 0.9) -> Confirmed:
    return Confirmed(severity, category, confidence, evidence, "it is reachable")


def make_verified(*, severity: Severity = Severity.MAJOR, category: Category = Category.LOGIC,
                  evidence: str = "cursor.execute(query)", confidence: float = 0.9, **candidate_args) -> Verified:
    return Verified(make_candidate(**candidate_args), make_confirmed(severity, category, evidence=evidence,
                                                                     confidence=confidence))


def make_rejected(kind: RejectKind = "refuted", **candidate_args) -> Verified:
    return Verified(make_candidate(**candidate_args), Rejected(kind, "no"))


def make_finding(severity: Severity = Severity.MAJOR, *, path: str = "app/db.py", start: int = 10,
                 fingerprint: str = "abc123def456", **candidate_args) -> Finding:
    return Finding(make_candidate(path, start, **candidate_args), make_confirmed(severity), fingerprint,
                   float(severity), ())


def make_triage(*, inline=(), summary=(), carried=(), dismissed: int = 0, rejected: int = 0) -> Triage:
    return Triage(tuple(inline), tuple(summary), tuple(carried), dismissed, rejected)


def make_pr(**overrides) -> PullRequestFacts:
    fields = dict(number=7, author="alice", author_is_bot=False, draft=False,
                  base_repo="acme/widgets", head_repo="acme/widgets", base_sha="b" * 40, head_sha="e" * 40,
                  labels=(), additions=10, deletions=2, url="https://github.com/acme/widgets/pull/7")
    return PullRequestFacts(**{**fields, **overrides})


def make_file(path: str, patch: str | None = "@@ -1,3 +1,4 @@\n a\n+b\n c\n d", status: str = "modified",
              previous_path: str | None = None) -> ChangedFile:
    return ChangedFile(path, status, 1, 0, patch, previous_path)


def sync(test):
    """Run an async test function to completion, so the suite needs no async plugin."""
    @functools.wraps(test)
    def wrapper(*args, **kwargs):
        return asyncio.run(test(*args, **kwargs))
    return wrapper
