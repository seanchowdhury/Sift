"""Review every case under every role mapping, in dry-run mode, and save one Outcome file per pair.

Sift runs unchanged except for two things the benchmark controls: the config comes from the mapping
instead of the PR's base branch, and earlier reviews on the PR are hidden so every mapping starts clean.
Nothing is posted. A pair whose file already exists is not run again, so an interrupted run resumes. A pair
Sift skipped is run again, because a skip did no work and a raised budget can change the answer.

    python -m benchmark.runner --cases benchmark/cases.jsonl --mappings benchmark/mappings.yml --output results/
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml

from benchmark.cases import read_cases
from benchmark.model import CandidateOut, Case, Location, Outcome, PostedOut, RoleCost, RoleMap
from sift.approval import Mode
from sift.config import CONFIG_PATH, GUIDANCE_PATH
from sift.domain import Confirmed, Finding, Verified
from sift.github import GitHub
from sift.llm import LiteLLMClient
from sift.run import RunResult, Settings, Trigger, run

log = logging.getLogger("benchmark")

PR_URL = re.compile(r"github\.com/(?P<repo>[^/]+/[^/]+)/pull/(?P<number>\d+)")
DEFAULT_BUDGET_USD = 2.0


class BenchGitHub(GitHub):
    """The real GitHub client, reading only: the mapping's config, no REVIEW.md, no earlier reviews."""

    def __init__(self, token: str, repository: str, config_text: str):
        super().__init__(token, repository)
        self._config_text = config_text

    def file_text(self, path: str, ref: str) -> str | None:
        if path == CONFIG_PATH:
            return self._config_text
        if path == GUIDANCE_PATH:
            return None
        return super().file_text(path, ref)

    def reviews(self, number: int) -> list[dict]:
        return []

    def review_comments(self, number: int) -> list[dict]:
        return []

    def review_threads(self, number: int) -> list[dict]:
        return []

    def _request(self, method: str, path: str, **kwargs):
        if method != "GET":
            raise RuntimeError(f"the benchmark never writes to GitHub ({method} {path})")
        return super()._request(method, path, **kwargs)


def read_mappings(path: Path) -> tuple[list[RoleMap], float]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    mappings = [RoleMap(name=name, **roles) for name, roles in raw["mappings"].items()]
    return mappings, float(raw.get("budget_usd_per_review", DEFAULT_BUDGET_USD))


def config_text(mapping: RoleMap, budget_usd: float) -> str:
    return yaml.safe_dump(
        {
            "version": 1,
            "roles": {"finder": mapping.finder, "verifier": mapping.verifier, "summarizer": mapping.summarizer},
            "budget": {"max_usd_per_review": budget_usd},
        }
    )


def _location(v: Verified | Finding) -> Location:
    span = v.candidate.span
    return Location(span.path, span.start, span.end)


def to_outcome(mapping: RoleMap, case: Case, seconds: float, result: RunResult) -> Outcome:
    record = result.record
    candidates = tuple(
        CandidateOut(
            _location(v),
            v.candidate.title,
            v.candidate.body,
            "confirmed" if isinstance(v.verdict, Confirmed) else v.verdict.kind,
        )
        for v in result.verified
    )
    posted: tuple[PostedOut, ...] = ()
    if result.triage is not None:
        posted = tuple(
            PostedOut(_location(f), f.candidate.title, f.candidate.body, f.severity.label, inline)
            for inline, group in ((True, result.triage.inline), (False, result.triage.summary))
            for f in group
        )
    return Outcome(
        mapping=mapping.name,
        case=case.id,
        seconds=round(seconds, 1),
        error=None,
        skipped=result.skipped,
        incomplete=tuple(record.incomplete),
        cost={
            role: RoleCost(u.model, u.calls, u.prompt_tokens, u.completion_tokens, round(u.usd, 6))
            for role, u in record.usage.items()
        },
        candidates=candidates,
        posted=posted,
    )


async def review(mapping: RoleMap, case: Case, token: str, budget_usd: float) -> Outcome:
    m = PR_URL.search(case.pr_url)
    if not m:
        raise ValueError(f"not a PR URL: {case.pr_url}")
    gh = BenchGitHub(token, m["repo"], config_text(mapping, budget_usd))
    settings = Settings(mode=Mode.OFF, bot_login="sift-benchmark[bot]", github_token=token, dry_run=True)
    started = time.monotonic()
    try:
        result = await run(
            gh,
            Trigger(pr_number=int(m["number"]), manual=True),
            settings,
            model_factory=lambda budget: LiteLLMClient(budget),
        )
    except Exception as error:  # a crash is a result: it counts as every issue missed
        log.exception("%s on %s failed", mapping.name, case.id)
        return Outcome(
            mapping.name,
            case.id,
            round(time.monotonic() - started, 1),
            f"{type(error).__name__}: {error}",
            None,
            (),
            {},
            (),
            (),
        )
    return to_outcome(mapping, case, time.monotonic() - started, result)


def outcome_path(output: Path, mapping: RoleMap, case: Case) -> Path:
    return output / mapping.name / (re.sub(r"[^\w.-]+", "_", case.id) + ".json")


def unpriced(models: set[str]) -> set[str]:
    """Models LiteLLM cannot price. Their calls would cost nothing as far as the spend cap knows."""
    import litellm

    def priced(model: str) -> bool:
        try:
            return sum(litellm.cost_per_token(model=model, prompt_tokens=1000, completion_tokens=1000)) > 0
        except Exception:
            return False

    return {m for m in models if not priced(m)}


@dataclass
class SpendCap:
    """A limit on what one run spends on reviews.

    Each review reserves its per-review budget before it starts and settles at its real cost, so the
    run stops starting reviews before reserved plus spent could pass the limit. A review can still pass
    its own budget by the cost of its last finder pass, which is checked only after it returns.
    """

    limit_usd: float
    spent_usd: float = 0.0
    reserved_usd: float = 0.0
    refused: int = 0

    def reserve(self, usd: float) -> bool:
        if self.spent_usd + self.reserved_usd + usd > self.limit_usd:
            self.refused += 1
            return False
        self.reserved_usd += usd
        return True

    def settle(self, reserved_usd: float, actual_usd: float) -> None:
        self.reserved_usd -= reserved_usd
        self.spent_usd += actual_usd


async def run_all(
    mappings: Sequence[RoleMap],
    cases: Sequence[Case],
    output: Path,
    token: str,
    budget_usd: float,
    jobs: int,
    cap: SpendCap,
) -> None:
    gate = asyncio.Semaphore(jobs)

    async def one(mapping: RoleMap, case: Case) -> None:
        path = outcome_path(output, mapping, case)
        if path.exists() and not Outcome.from_json(path.read_text(encoding="utf-8")).skipped:
            return
        async with gate:
            if not cap.reserve(budget_usd):
                return
            outcome = await review(mapping, case, token, budget_usd)
            cap.settle(budget_usd, outcome.usd)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(outcome.to_json(), encoding="utf-8")
        status = outcome.error or outcome.skipped or f"{len(outcome.posted)} posted"
        print(f"{mapping.name} {case.id}: {status}, ${outcome.usd:.3f}, {outcome.seconds:.0f}s", flush=True)

    await asyncio.gather(*(one(m, c) for m in mappings for c in cases))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m benchmark.runner", description=__doc__.split("\n\n")[0])
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--mappings", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--only", action="append", help="run only this mapping (repeatable)")
    parser.add_argument("--limit", type=int, help="run only the first N cases")
    parser.add_argument("--jobs", type=int, default=3, help="reviews running at once")
    parser.add_argument(
        "--max-usd",
        type=float,
        required=True,
        help="stop starting reviews before this run's review spend could pass this many USD",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s %(message)s")

    mappings, budget_usd = read_mappings(args.mappings)
    if args.only:
        unknown = set(args.only) - {m.name for m in mappings}
        if unknown:
            parser.error(f"unknown mapping(s): {', '.join(sorted(unknown))}")
        mappings = [m for m in mappings if m.name in args.only]
    if missing := unpriced({model for m in mappings for model in (m.finder, m.verifier, m.summarizer)}):
        parser.error(f"LiteLLM has no price for {', '.join(sorted(missing))}, so the spend cap cannot see its cost")
    cases = read_cases(args.cases)[: args.limit]
    cap = SpendCap(args.max_usd)
    asyncio.run(run_all(mappings, cases, args.output, os.environ["GITHUB_TOKEN"], budget_usd, args.jobs, cap))
    print(f"review spend this run: ${cap.spent_usd:.2f} of ${args.max_usd:.2f}", flush=True)
    if cap.refused:
        print(f"the spend cap stopped {cap.refused} review(s); rerun with a higher --max-usd to finish", flush=True)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
