"""The orchestrated finder: several harnesses review the PR in parallel on the concerns a `Plan` assigns them.

Each assignment becomes one harness, and every task runs behind a `MeteredHarness` that grants it a share of the
finder pool, caps it where the harness can be capped, charges it afterwards where it cannot, and tags its
candidates with who found them. The candidates are merged and verified by `run`, as for any finder.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace

from sift.agent_harness import CodingAgentHarness
from sift.agents import HARNESS_SPECS, AgentRunner, AgentSpec, subprocess_agent
from sift.budget import FinderPool, verifier_reserve
from sift.config import AgentConfig, SiftConfig
from sift.domain import PullRequestFacts
from sift.finder import MAX_FINDINGS_PER_PASS, PrAgentHarness, Runner, subprocess_runner
from sift.harness import (
    Charge,
    CheckOut,
    DiffSource,
    FinderResult,
    Harness,
    HarnessResult,
    ReviewTask,
    Workspace,
    orchestrate,
)
from sift.plan import Plan
from sift.usage import Billing

log = logging.getLogger("sift")

MAX_PARALLEL_TASKS = 6
CAPPED_HARNESSES = frozenset({"claude-code"})  # the harnesses that take a spend limit for one run

HarnessBuilder = Callable[[AgentConfig, SiftConfig, str], Harness]
"""(one agent of the plan, the config, GitHub token) -> the harness that runs its tasks."""

Orchestrator = Callable[[PullRequestFacts, SiftConfig, Plan, DiffSource, str, float], Awaitable[FinderResult]]
"""(pr, config, plan, where the diff comes from, GitHub token, the review's spend limit in USD). Its charges are
not yet on the review's budget; `run` puts them there."""


@dataclass(frozen=True)
class MeteredHarness:
    """A harness whose tasks are paid from the finder pool. A harness billed to a subscription is not metered."""

    inner: Harness
    pool: FinderPool
    gate: asyncio.Semaphore
    capped: bool

    @property
    def name(self) -> str:
        return self.inner.name

    @property
    def model(self) -> str:
        return self.inner.model

    @property
    def billing(self) -> Billing:
        return self.inner.billing

    @property
    def needs_workspace(self) -> bool:
        return self.inner.needs_workspace

    def _charge(self, usd: float) -> Charge:
        return Charge(self.name, self.model, 0, 0, usd, self.billing)

    async def review(self, task: ReviewTask, pr: PullRequestFacts, workspace: Workspace | None) -> HarnessResult:
        async with self.gate:
            metered = self.billing == "api"
            grant = self.pool.grant() if metered else None
            if metered and grant is None:
                log.warning(
                    "skipping finder task %s/%s: its share of the budget is under the minimum", self.name, task.name
                )
                return HarnessResult.skip(task.name, self._charge(0.0))
            spent = 0.0
            try:
                limit = grant if self.capped else None
                result = await self.inner.review(replace(task, budget_usd=limit), pr, workspace)
                spent = result.charge.usd or 0.0
            finally:
                if grant is not None:
                    self.pool.settle(grant, spent)
        found_by = (f"{self.name}/{task.name}",)
        return replace(result, candidates=tuple(replace(c, found_by=found_by) for c in result.candidates))


def api_harnesses(
    env: Mapping[str, str], runner: AgentRunner = subprocess_agent, pr_runner: Runner = subprocess_runner
) -> HarnessBuilder:
    """Each agent on its own harness, billed to API keys: PR-Agent through LiteLLM, a coding agent on its key."""

    def build(agent: AgentConfig, config: SiftConfig, github_token: str) -> Harness:
        max_findings = MAX_FINDINGS_PER_PASS[config.review.level]
        if agent.harness == "pr-agent":
            return PrAgentHarness(agent.model or config.roles.finder, max_findings, github_token, env, pr_runner)
        spec = HARNESS_SPECS[agent.harness]
        assert agent.model is not None and spec.start_api is not None  # the config parser guarantees both
        model = spec.model_for("finder", agent.model, set())
        return CodingAgentHarness(spec.start_api(model, env, runner), model, max_findings, "api", related=True)

    return build


def login_harnesses(spec: AgentSpec, env: Mapping[str, str], runner: AgentRunner = subprocess_agent) -> HarnessBuilder:
    """Every agent on `spec`'s coding agent, billed to its login. The team is `login_team`'s, all on that agent."""

    def build(agent: AgentConfig, config: SiftConfig, github_token: str) -> Harness:
        model = spec.model_for("finder", agent.model or config.roles.finder, set())
        max_findings = MAX_FINDINGS_PER_PASS[config.review.level]
        return CodingAgentHarness(spec.start(model, env, runner), model, max_findings, "subscription", related=True)

    return build


def login_team(spec: AgentSpec, config: SiftConfig) -> tuple[AgentConfig, ...]:
    """One specialist per concern in `review.focus`, and one for the REVIEW.md rules when there are any. A login
    runs a single coding agent, so its parallel reviewers differ by what they look for, not by harness."""
    concerns = (*config.review.concerns, *(("rules",) if config.guidance else ()))
    return tuple(AgentConfig(spec.name, None, (concern,)) for concern in concerns)


def orchestrator(build: HarnessBuilder, *, check_out: CheckOut) -> Orchestrator:
    async def find(
        pr: PullRequestFacts, config: SiftConfig, plan: Plan, source: DiffSource, github_token: str, limit_usd: float
    ) -> FinderResult:
        harnesses = [(a, build(a.agent, config, github_token)) for a in plan.assignments]
        per_task = MAX_FINDINGS_PER_PASS[config.review.level]
        reserve = verifier_reserve(limit_usd, plan.task_count, per_task)
        metered_tasks = sum(len(a.tasks) for a, h in harnesses if h.billing == "api")
        pool = FinderPool(max(limit_usd - reserve, 0.0), metered_tasks)
        log.info(
            "orchestrating %d task(s): $%.2f for the finders, $%.2f reserved for the verifier",
            plan.task_count,
            pool.pool_usd,
            reserve,
        )
        gate = asyncio.Semaphore(MAX_PARALLEL_TASKS)
        metered = [(MeteredHarness(h, pool, gate, a.agent.harness in CAPPED_HARNESSES), a.tasks) for a, h in harnesses]
        return await orchestrate(metered, pr, source, github_token, check_out)

    return find
