"""What a review runs on: a finder, a model for the verifier and summarizer, and how the two are billed.

The API backend is PR-Agent and LiteLLM, billed to API keys. A coding agent backend runs both on the agent's
login, which no key meters, so its spend is notional and never stops a review.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial

from sift.agent_harness import agent_finder
from sift.agents import AGENTS, AgentModelClient, AgentRunner, AgentSpec, subprocess_agent
from sift.finder import pr_agent_finder
from sift.harness import Finder
from sift.llm import LiteLLMClient, ModelFactory
from sift.orchestrator import Orchestrator, orchestrator
from sift.usage import Billing, subscription_note
from sift.workspace import checkout


class BackendError(ValueError):
    pass


@dataclass(frozen=True)
class Backend:
    name: str
    model_factory: ModelFactory
    finder: Finder
    billing: Billing
    orchestrator: Orchestrator | None = None  # None: a labeled PR still gets the single review

    @property
    def note(self) -> str:
        """What to say next to a cost that is not real spend."""
        return subscription_note(self.name)


def api_backend(env: Mapping[str, str]) -> Backend:
    finder = partial(pr_agent_finder, check_out=checkout, base_env=env)
    return Backend("pr-agent", LiteLLMClient, finder, "api", orchestrator(env, check_out=checkout))


def agent_backend(spec: AgentSpec, env: Mapping[str, str], runner: AgentRunner = subprocess_agent) -> Backend:
    if variable := spec.metered_route(env):
        raise BackendError(
            f"{variable} is set, so {spec.name} would bill that account, not your login. "
            f"Unset it to review on your {spec.name} subscription."
        )
    return Backend(
        spec.name,
        lambda budget: AgentModelClient(budget, spec, base_env=env, runner=runner),
        agent_finder(spec, env, checkout, runner),
        "subscription",
    )


def backend_for(agent: str | None, env: Mapping[str, str], runner: AgentRunner = subprocess_agent) -> Backend:
    return agent_backend(AGENTS[agent], env, runner) if agent else api_backend(env)
