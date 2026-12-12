"""The orchestrated finder: several harnesses review the PR in parallel on the concerns a `Plan` assigns them."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from sift.config import SiftConfig
from sift.domain import PullRequestFacts
from sift.harness import DiffSource, FinderResult
from sift.plan import Plan

Orchestrator = Callable[[PullRequestFacts, SiftConfig, Plan, DiffSource, str], Awaitable[FinderResult]]
"""(pr, config, plan, where the diff comes from, GitHub token). Its charges are not yet on the review's budget."""
