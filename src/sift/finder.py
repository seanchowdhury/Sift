"""The PR-Agent harness, and the prompt and issue parsing every harness shares.

PR-Agent runs as a subprocess with publishing off and writes its structured review to
a JSON file. Sift reads `review.key_issues_to_review`, `usage` and `coverage` from it.
No PR-Agent internals are imported, so the pinned version's JSON shape is the only contract.
A coding agent (`agent_harness.py`) answers with the same issue fields, so `candidate_from` reads both.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import posixpath
import re
import sys
import tempfile
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from sift.agents import OTHER_SECRETS
from sift.config import SiftConfig
from sift.domain import Candidate, PullRequestFacts, Span
from sift.harness import (
    CONCERNS,
    Charge,
    CheckOut,
    DiffSource,
    FinderResult,
    HarnessResult,
    ReviewTask,
    Workspace,
    orchestrate,
    plan_tasks,
)
from sift.llm import token_price_usd
from sift.usage import Billing

log = logging.getLogger("sift")

NOISE_RULES = (
    "Report only concrete defects introduced by this PR that have a realistic trigger. "
    "Do not report style, formatting, naming, missing comments or docs, or 'consider adding tests'. "
    "Do not report speculative risks without a specific failing input. An empty list is a good answer."
)

MAX_FINDINGS_PER_PASS = {"quick": 6, "standard": 6, "deep": 5}


def _mapping(value: object) -> Mapping:
    return value if isinstance(value, dict) else {}


def _list(value: object) -> list:
    return value if isinstance(value, list) else []


def _int_or_none(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _issues(data: object) -> list:
    """The issue entries of PR-Agent's review JSON."""
    review = data.get("review") if isinstance(data, dict) else None
    return _list(review.get("key_issues_to_review") if isinstance(review, dict) else None)


def _repository_path(path: str, root: Path | None) -> str | None:
    """A path relative to the repository root. Agents answer with absolute paths inside the checkout, and a path
    that climbs out of it is dropped (None)."""
    candidate = Path(path)
    if root is not None and candidate.is_absolute():
        for base in (root, root.resolve()):
            if candidate.is_relative_to(base):
                path = candidate.relative_to(base).as_posix()
                break
    normal = posixpath.normpath(path.strip().lstrip("/"))
    return None if normal in ("", ".") or normal == ".." or normal.startswith("../") else normal


def candidate_from(issue: object, lens: str, *, root: Path | None = None) -> Candidate | None:
    """One issue entry as a candidate, or None when it is malformed. `root` is the checkout the agent explored."""
    if not isinstance(issue, dict):
        return None
    raw_path = str(issue.get("relevant_file") or "").strip()
    body = str(issue.get("issue_content") or "").strip()
    start, end = _int_or_none(issue.get("start_line")), _int_or_none(issue.get("end_line"))
    if not raw_path or not body or start is None:
        return None
    path = _repository_path(raw_path, root)
    if path is None:
        log.warning("dropped an issue in %s: the path is outside the repository", raw_path)
        return None
    try:
        span = Span(path, start, end if end is not None and end >= start else start)
    except ValueError:
        return None
    suggestion = issue.get("improved_code")
    return Candidate(
        span=span,
        title=str(issue.get("issue_header") or "Issue").strip(),
        body=body,
        lens=lens,
        finder_confidence=_int_or_none(issue.get("confidence")),
        suggestion=suggestion.strip("\n") if isinstance(suggestion, str) and suggestion.strip() else None,
        related=_related(issue.get("related"), span, root),
    )


def _related(value: object, own: Span, root: Path | None) -> tuple[Span, ...]:
    """The other locations an agent listed for an issue. A malformed one, or one outside the repository, is skipped."""
    spans: dict[Span, None] = {}
    for entry in _list(value):
        if not isinstance(entry, dict):
            continue
        path = _repository_path(str(entry.get("relevant_file") or ""), root)
        start = _int_or_none(entry.get("start_line"))
        end = _int_or_none(entry.get("end_line"))
        if path is None or start is None:
            continue
        try:
            span = Span(path, start, end if end is not None and end >= start else start)
        except ValueError:
            continue
        if span != own:
            spans[span] = None
    return tuple(spans)


def parse_candidates(data: object, lens: str) -> list[Candidate]:
    """Read candidates from PR-Agent's review JSON. Malformed entries are skipped."""
    return [c for issue in _issues(data) if (c := candidate_from(issue, lens))]


Runner = Callable[[list[str], dict[str, str]], Awaitable[int]]


async def subprocess_runner(argv: list[str], env: dict[str, str]) -> int:
    process = await asyncio.create_subprocess_exec(*argv, env=env)
    return await process.wait()


@dataclass(frozen=True)
class PrAgentHarness:
    """One PR-Agent `review` subprocess per task."""

    model: str
    max_findings: int
    github_token: str
    base_env: Mapping[str, str]
    runner: Runner = subprocess_runner
    name: str = "pr-agent"
    needs_workspace: bool = False
    billing: Billing = "api"

    @classmethod
    def for_config(
        cls,
        config: SiftConfig,
        github_token: str,
        *,
        runner: Runner = subprocess_runner,
        base_env: Mapping[str, str] | None = None,
    ) -> PrAgentHarness:
        return cls(
            config.roles.finder,
            MAX_FINDINGS_PER_PASS[config.review.level],
            github_token,
            os.environ if base_env is None else base_env,
            runner,
        )

    def env(self, task: ReviewTask) -> dict[str, str]:
        """PR-Agent settings for one task, as `SECTION__KEY` environment variables."""
        env = {k: v for k, v in self.base_env.items() if k not in OTHER_SECRETS}
        env.update(
            {
                "CONFIG__GIT_PROVIDER": "github",
                "CONFIG__MODEL": self.model,
                "CONFIG__FALLBACK_MODELS": "[]",
                "LITELLM__DROP_PARAMS": "true",
                "CONFIG__PUBLISH_OUTPUT": "false",
                "CONFIG__PUBLISH_OUTPUT_PROGRESS": "false",
                "CONFIG__USE_REPO_SETTINGS_FILE": "false",
                "CONFIG__USE_GLOBAL_SETTINGS_FILE": "false",
                "CONFIG__ENABLE_AUTO_APPROVAL": "false",
                "GITHUB__DEPLOYMENT_TYPE": "user",
                "GITHUB__USER_TOKEN": self.github_token,
                "PR_REVIEWER__PERSISTENT_FINDING_STATE": "false",
                "PR_REVIEWER__MIN_FINDING_CONFIDENCE": "1",
                "PR_REVIEWER__EXTRA_INSTRUCTIONS": instructions(task),
                "PR_REVIEWER__NUM_MAX_FINDINGS": str(self.max_findings),
                "PR_REVIEWER__INLINE_KEY_ISSUES": "false",
                "PR_REVIEWER__REQUIRE_TESTS_REVIEW": "false",
                "PR_REVIEWER__REQUIRE_ESTIMATE_EFFORT_TO_REVIEW": "false",
                "PR_REVIEWER__REQUIRE_SECURITY_REVIEW": "false",
                "PR_REVIEWER__REQUIRE_TICKET_ANALYSIS_REVIEW": "false",
                "PR_REVIEWER__ENABLE_REVIEW_LABELS_EFFORT": "false",
                "PR_REVIEWER__ENABLE_REVIEW_LABELS_SECURITY": "false",
            }
        )
        if task.hidden:
            env["IGNORE__REGEX"] = hidden_paths(task.hidden)
        if self.base_env.get("ANTHROPIC_API_KEY"):
            env["ANTHROPIC__KEY"] = self.base_env["ANTHROPIC_API_KEY"]
        if self.base_env.get("GEMINI_API_KEY"):
            env["GOOGLE_AI_STUDIO__GEMINI_API_KEY"] = self.base_env["GEMINI_API_KEY"]
        if self.base_env.get("OPENAI_API_KEY"):
            env["OPENAI__KEY"] = self.base_env["OPENAI_API_KEY"]
        return env

    async def review(self, task: ReviewTask, pr: PullRequestFacts, workspace: Workspace | None) -> HarnessResult:
        def failed() -> HarnessResult:
            return HarnessResult.failed(task.name, Charge(self.name, self.model, 0, 0, 0.0, self.billing))

        with tempfile.TemporaryDirectory(prefix="sift-") as tmp:
            out = Path(tmp) / "review.json"
            argv = [sys.executable, "-m", "pr_agent.cli", "--pr_url", pr.url, "--json-output", str(out), "review"]
            try:
                code = await asyncio.wait_for(self.runner(argv, self.env(task)), task.timeout_s)
            except TimeoutError:
                log.error("finder pass %s timed out", task.name)
                return failed()
            if code != 0 or not out.exists():
                log.error("finder pass %s failed with exit code %s", task.name, code)
                return failed()
            try:
                data = json.loads(await asyncio.to_thread(out.read_text, encoding="utf-8"))
            except ValueError:
                data = None
        if not isinstance(data, dict):
            log.error("finder pass %s wrote unreadable JSON", task.name)
            return failed()
        usage = _mapping(data.get("usage"))
        coverage = _mapping(data.get("coverage"))
        prompt_tokens = _int_or_none(usage.get("prompt_tokens")) or 0
        completion_tokens = _int_or_none(usage.get("completion_tokens")) or 0
        return HarnessResult(
            task=task.name,
            candidates=tuple(parse_candidates(data, task.name)),
            charge=Charge(
                self.name,
                self.model,
                prompt_tokens,
                completion_tokens,
                token_price_usd(self.model, prompt_tokens, completion_tokens)
                if prompt_tokens or completion_tokens
                else 0.0,
                self.billing,
            ),
            failed_chunks=bool(_int_or_none(coverage.get("failed_chunks"))),
            unreviewed_files=frozenset(
                p
                for key in ("files_not_reviewed", "files_partially_reviewed")
                for p in _list(coverage.get(key))
                if isinstance(p, str)
            ),
        )


def hidden_paths(paths: tuple[str, ...]) -> str:
    """PR-Agent's `ignore.regex`: one anchored pattern per path, as a list its settings loader parses.

    JSON's string escapes are valid TOML, which is how PR-Agent reads a list from the environment.
    PR-Agent drops a pattern over 1024 characters, so a path that long is still sent."""
    return json.dumps([f"^{re.escape(path)}$" for path in paths])


def instructions(task: ReviewTask) -> str:
    """PR-Agent's extra instructions: noise rules, each concern's text, then REVIEW.md's guidance."""
    parts = [c.instructions for c in task.concerns]
    if task.concerns != (CONCERNS["rules"],):
        parts.insert(0, NOISE_RULES)
    if task.guidance:
        parts.append(task.guidance)
    if task.area:
        parts.append(f"Review only the changed files in this area of the PR: {task.area}.")
    if task.context:
        parts.append(task.context)
    return "\n\n".join(parts)


async def pr_agent_finder(
    pr: PullRequestFacts,
    config: SiftConfig,
    hidden: tuple[str, ...],
    source: DiffSource,
    github_token: str,
    check_out: CheckOut,
    *,
    runner: Runner = subprocess_runner,
    base_env: Mapping[str, str] | None = None,
) -> FinderResult:
    """Run every planned task through PR-Agent in parallel and collect what they found. PR-Agent never reads
    the `hidden` files."""
    harness = PrAgentHarness.for_config(config, github_token, runner=runner, base_env=base_env)
    return await orchestrate([(harness, plan_tasks(config, hidden))], pr, source, github_token, check_out)
