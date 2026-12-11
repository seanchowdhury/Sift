"""Find candidate issues by running PR-Agent's `review`.

PR-Agent runs as a subprocess with publishing off and writes its structured review to
a JSON file. Sift reads `review.key_issues_to_review`, `usage` and `coverage` from it.
No PR-Agent internals are imported, so the pinned version's JSON shape is the only contract.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import tempfile
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from sift.config import SiftConfig
from sift.domain import Candidate, Span

log = logging.getLogger("sift")

LENS_INSTRUCTIONS = {
    "logic": "Focus only on logic errors: wrong conditions, off-by-one, wrong variable, broken control flow, "
             "unhandled None or null, error handling that changes behavior.",
    "security": "Focus only on security: injection, authn and authz gaps, secrets in code, unsafe "
                "deserialization, path traversal, SSRF, missing input validation at trust boundaries.",
    "concurrency": "Focus only on concurrency and state: races, missing locks or awaits, shared mutable "
                   "state, non-idempotent retries, ordering assumptions.",
    "api_contract": "Focus only on contracts: breaking changes to public APIs, schemas or CLIs, callers left "
                    "inconsistent with a changed signature, changed return types or error semantics.",
}

NOISE_RULES = (
    "Report only concrete defects introduced by this PR that have a realistic trigger. "
    "Do not report style, formatting, naming, missing comments or docs, or 'consider adding tests'. "
    "Do not report speculative risks without a specific failing input. An empty list is a good answer."
)

MAX_FINDINGS_PER_PASS = {"quick": 6, "standard": 6, "deep": 5}


@dataclass(frozen=True)
class FinderPass:
    lenses: tuple[str, ...]
    instructions: str

    @property
    def name(self) -> str:
        return "+".join(self.lenses)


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


RULES_INSTRUCTIONS = (
    "Check the changed code only against the team's rules in REVIEW.md below. Report a finding only where code "
    "this PR adds or changes breaks a specific rule. Start each issue's content with the rule's name exactly as "
    "REVIEW.md writes it, then say what breaks it. Rules may cover design, structure or style; report those too. "
    "Do not report bugs or anything no rule asks for. An empty list is a good answer."
)


def plan_passes(config: SiftConfig) -> list[FinderPass]:
    """The lens passes, plus one pass that checks REVIEW.md's rules when the base branch has one."""
    guidance = "Repository review guidance (from REVIEW.md on the base branch):\n" + config.guidance
    passes = []
    for group in lens_groups(config.review.level, config.review.lenses):
        parts = [NOISE_RULES, *(LENS_INSTRUCTIONS[lens] for lens in group)]
        if config.guidance:
            parts.append(guidance)
        passes.append(FinderPass(lenses=group, instructions="\n\n".join(parts)))
    if config.guidance:
        passes.append(FinderPass(lenses=("rules",), instructions=RULES_INSTRUCTIONS + "\n\n" + guidance))
    return passes


def finder_env(config: SiftConfig, finder_pass: FinderPass, github_token: str,
               base: Mapping[str, str]) -> dict[str, str]:
    """PR-Agent settings for one run, as `SECTION__KEY` environment variables."""
    env = dict(base)
    env.update({
        "CONFIG__GIT_PROVIDER": "github",
        "CONFIG__MODEL": config.roles.finder,
        "CONFIG__FALLBACK_MODELS": "[]",
        "CONFIG__PUBLISH_OUTPUT": "false",
        "CONFIG__PUBLISH_OUTPUT_PROGRESS": "false",
        "CONFIG__USE_REPO_SETTINGS_FILE": "false",
        "CONFIG__USE_GLOBAL_SETTINGS_FILE": "false",
        "CONFIG__ENABLE_AUTO_APPROVAL": "false",
        "GITHUB__DEPLOYMENT_TYPE": "user",
        "GITHUB__USER_TOKEN": github_token,
        "PR_REVIEWER__PERSISTENT_FINDING_STATE": "false",
        "PR_REVIEWER__MIN_FINDING_CONFIDENCE": "1",
        "PR_REVIEWER__EXTRA_INSTRUCTIONS": finder_pass.instructions,
        "PR_REVIEWER__NUM_MAX_FINDINGS": str(MAX_FINDINGS_PER_PASS[config.review.level]),
        "PR_REVIEWER__INLINE_KEY_ISSUES": "false",
        "PR_REVIEWER__REQUIRE_TESTS_REVIEW": "false",
        "PR_REVIEWER__REQUIRE_ESTIMATE_EFFORT_TO_REVIEW": "false",
        "PR_REVIEWER__REQUIRE_SECURITY_REVIEW": "false",
        "PR_REVIEWER__REQUIRE_TICKET_ANALYSIS_REVIEW": "false",
        "PR_REVIEWER__ENABLE_REVIEW_LABELS_EFFORT": "false",
        "PR_REVIEWER__ENABLE_REVIEW_LABELS_SECURITY": "false",
    })
    if base.get("ANTHROPIC_API_KEY"):
        env["ANTHROPIC__KEY"] = base["ANTHROPIC_API_KEY"]
    if base.get("GEMINI_API_KEY"):
        env["GOOGLE_AI_STUDIO__GEMINI_API_KEY"] = base["GEMINI_API_KEY"]
    return env


def _mapping(value: object) -> Mapping:
    return value if isinstance(value, dict) else {}


def _list(value: object) -> list:
    return value if isinstance(value, list) else []


def _int_or_none(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def parse_candidates(data: object, lens: str) -> list[Candidate]:
    """Read candidates from PR-Agent's review JSON. Malformed entries are skipped."""
    review = data.get("review") if isinstance(data, dict) else None
    issues = review.get("key_issues_to_review") if isinstance(review, dict) else None
    if not isinstance(issues, list):
        return []
    candidates = []
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        path = str(issue.get("relevant_file") or "").strip().lstrip("/")
        body = str(issue.get("issue_content") or "").strip()
        start, end = _int_or_none(issue.get("start_line")), _int_or_none(issue.get("end_line"))
        if not path or not body or start is None:
            continue
        try:
            span = Span(path, start, end if end is not None and end >= start else start)
        except ValueError:
            continue
        suggestion = issue.get("improved_code")
        candidates.append(Candidate(
            span=span,
            title=str(issue.get("issue_header") or "Issue").strip(),
            body=body,
            lens=lens,
            finder_confidence=_int_or_none(issue.get("confidence")),
            suggestion=suggestion.strip("\n") if isinstance(suggestion, str) and suggestion.strip() else None,
        ))
    return candidates


@dataclass
class FinderResult:
    candidates: list[Candidate] = field(default_factory=list)
    failed_passes: int = 0
    completed_passes: int = 0
    unreviewed_files: set[str] = field(default_factory=set)
    prompt_tokens: int = 0
    completion_tokens: int = 0


Runner = Callable[[list[str], dict[str, str]], Awaitable[int]]


async def subprocess_runner(argv: list[str], env: dict[str, str]) -> int:
    process = await asyncio.create_subprocess_exec(*argv, env=env)
    return await process.wait()


async def find(pr_url: str, config: SiftConfig, github_token: str, *, runner: Runner = subprocess_runner,
               base_env: Mapping[str, str] | None = None, timeout: float = 900.0) -> FinderResult:
    """Run every planned pass in parallel and collect what they found."""
    base = os.environ if base_env is None else base_env
    result = FinderResult()

    async def one(finder_pass: FinderPass) -> None:
        with tempfile.TemporaryDirectory(prefix="sift-") as tmp:
            out = Path(tmp) / "review.json"
            argv = [sys.executable, "-m", "pr_agent.cli", "--pr_url", pr_url, "--json-output", str(out), "review"]
            try:
                code = await asyncio.wait_for(runner(argv, finder_env(config, finder_pass, github_token, base)),
                                              timeout)
            except TimeoutError:
                log.error("finder pass %s timed out", finder_pass.name)
                result.failed_passes += 1
                return
            if code != 0 or not out.exists():
                log.error("finder pass %s failed with exit code %s", finder_pass.name, code)
                result.failed_passes += 1
                return
            try:
                data = json.loads(out.read_text(encoding="utf-8"))
            except ValueError:
                data = None
            if not isinstance(data, dict):
                log.error("finder pass %s wrote unreadable JSON", finder_pass.name)
                result.failed_passes += 1
                return
        result.completed_passes += 1
        result.candidates.extend(parse_candidates(data, finder_pass.name))
        usage = _mapping(data.get("usage"))
        result.prompt_tokens += _int_or_none(usage.get("prompt_tokens")) or 0
        result.completion_tokens += _int_or_none(usage.get("completion_tokens")) or 0
        coverage = _mapping(data.get("coverage"))
        if _int_or_none(coverage.get("failed_chunks")):
            result.failed_passes += 1
        for key in ("files_not_reviewed", "files_partially_reviewed"):
            result.unreviewed_files.update(p for p in _list(coverage.get(key)) if isinstance(p, str))

    await asyncio.gather(*(one(p) for p in plan_passes(config)))
    return result
