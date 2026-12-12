"""Decide whether to review a PR at all, and which files count."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from sift import globs
from sift.config import ScopeConfig
from sift.domain import ChangedFile, PullRequestFacts
from sift.mechanical import mechanical


@dataclass(frozen=True)
class ScopeDecision:
    """`files` are reviewed. `mechanical` were left out because only whitespace changed or they were only renamed.
    The finder reads `files` and the deleted files, and nothing else."""

    review: bool
    reason: str
    files: tuple[ChangedFile, ...] = ()
    mechanical: tuple[ChangedFile, ...] = ()
    deleted: tuple[ChangedFile, ...] = ()

    @property
    def finder_files(self) -> tuple[ChangedFile, ...]:
        return self.files + self.deleted


def decide_scope(
    pr: PullRequestFacts, files: Sequence[ChangedFile], scope: ScopeConfig, *, manual: bool = False
) -> ScopeDecision:
    """`manual` is a `/sift review` comment: it overrides the draft and author skips, not the fork skip."""
    if pr.is_fork:
        return ScopeDecision(False, "fork PRs are skipped: repository secrets are not available to them")
    if not manual:
        if scope.skip_drafts and pr.draft:
            return ScopeDecision(False, "draft PR; comment `/sift review` to review it now")
        if scope.skip_bots and pr.author_is_bot:
            return ScopeDecision(False, f"{pr.author} is a bot (scope.skip_bots)")
        if pr.author.lower() in {a.lower() for a in scope.skip_authors}:
            return ScopeDecision(False, f"{pr.author} is in scope.skip_authors")

    wanted = [f for f in files if not globs.matches(f.path, scope.all_ignores)]
    deleted = tuple(f for f in wanted if f.status == "removed")
    mechanical_files = tuple(f for f in wanted if f.status != "removed" and mechanical(f))
    kept = tuple(f for f in wanted if f.status != "removed" and f not in mechanical_files)
    if not kept:
        return ScopeDecision(
            False, "every changed file is ignored, generated, deleted, renamed only or changed only in whitespace"
        )
    if len(kept) > scope.max_files:
        return ScopeDecision(
            False,
            f"{len(kept)} reviewable files is over scope.max_files ({scope.max_files}); "
            "split the PR or raise the limit",
        )
    return ScopeDecision(True, "ok", kept, mechanical_files, deleted)
