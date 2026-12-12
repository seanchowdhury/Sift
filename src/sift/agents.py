"""Coding agent CLIs run headless, as Sift's finder and as the model behind its verifier and summarizer.

An `AgentCli` runs one model two ways: `explore` reads a checkout with read-only tools and answers in a JSON
schema, `complete` answers from the prompt alone with no tools. Each agent has one `AgentSpec` in `AGENTS`: how
to start it on a model, and which of its models stands in for a Sift role. The agent bills its own login, so the
keys Sift would bill and the GitHub token are stripped from its environment.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

from sift.llm import Budget, extract_json
from sift.usage import Role

log = logging.getLogger("sift")

GITHUB_TOKENS = ("GITHUB_TOKEN", "GH_TOKEN", "GH_ENTERPRISE_TOKEN")  # never reach an agent, whatever its billing
PROVIDER_KEYS = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "CODEX_API_KEY", "GEMINI_API_KEY")
STRIPPED_ENV = (*GITHUB_TOKENS, *PROVIDER_KEYS)
COMPLETION_TIMEOUT_S = 180.0


@dataclass(frozen=True)
class AgentReply:
    structured: dict | None
    text: str
    prompt_tokens: int
    completion_tokens: int
    notional_usd: float
    error: str | None


@dataclass(frozen=True)
class Completed:
    code: int
    stdout: str
    stderr: str


AgentRunner = Callable[[list[str], Mapping[str, str], Path | None, str, float | None], Awaitable[Completed]]


async def subprocess_agent(
    argv: list[str], env: Mapping[str, str], cwd: Path | None, stdin: str, timeout_s: float | None
) -> Completed:
    """Run the agent with the prompt on stdin, so a large diff never meets the argv length limit. A timeout or a
    cancellation (a task's deadline) kills the process."""
    process = await asyncio.create_subprocess_exec(
        *argv,
        env=dict(env),
        cwd=cwd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(process.communicate(stdin.encode()), timeout_s)
    except (TimeoutError, asyncio.CancelledError):
        process.kill()
        await process.wait()
        raise
    return Completed(process.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace"))


class AgentCli(Protocol):
    """One coding agent on one model."""

    @property
    def name(self) -> str: ...

    async def explore(
        self, prompt: str, system: str, schema: str, cwd: Path, max_usd: float | None = None
    ) -> AgentReply:
        """Read files under `cwd` with read-only tools and answer in the JSON `schema`. No time limit of its own.
        `max_usd` caps the run's spend for an agent that can; the others ignore it."""
        ...

    async def complete(self, prompt: str, system: str) -> AgentReply:
        """Answer from the prompt alone, with no tools, within `COMPLETION_TIMEOUT_S`."""
        ...


@dataclass(frozen=True)
class AgentSpec:
    name: str
    native_prefix: str  # Sift model ids with this prefix name one of the agent's own models
    defaults: Mapping[Role, str]
    start: Callable[[str, Mapping[str, str], AgentRunner], AgentCli]  # (model, base env, runner)
    metered_env: tuple[str, ...] = ()  # env vars that send the agent's calls to a billed route, not the login
    api_keys: tuple[str, ...] = ()  # the only provider keys the agent keeps when it is billed to an API key
    start_api: Callable[[str, Mapping[str, str], AgentRunner], AgentCli] | None = None  # like `start`, billed to a key

    def metered_route(self, env: Mapping[str, str]) -> str | None:
        """The variable that would bill the agent's calls to an account, so they are not on a subscription."""
        return next((name for name in self.metered_env if env.get(name)), None)

    def model_for(self, role: Role, model: str, warned: set[str]) -> str:
        """The agent's own model id for a Sift role. A model the agent cannot run is replaced by its default for
        the role, and said so once in `warned`, the caller's record of what it already said."""
        if model.startswith(self.native_prefix):
            return model.removeprefix(self.native_prefix)
        if model not in warned:
            warned.add(model)
            log.info("%s cannot run %s; the %s role uses %s", self.name, model, role, self.defaults[role])
        return self.defaults[role]


def api_env(base: Mapping[str, str], keep: Collection[str]) -> dict[str, str]:
    """The environment of an agent billed to its own API key: `keep` is the only provider key left in it, and no
    GitHub token or route that would bill another account."""
    routes = {name for spec in AGENTS.values() for name in spec.metered_env}
    drop = {*STRIPPED_ENV, *routes} - set(keep) | set(GITHUB_TOKENS)
    return {k: v for k, v in base.items() if k not in drop}


async def run_agent(
    name: str,
    argv: list[str],
    *,
    env: Mapping[str, str],
    cwd: Path | None,
    prompt: str,
    timeout_s: float | None,
    runner: AgentRunner,
    parse: Callable[[str], AgentReply],
    strip: Collection[str] = STRIPPED_ENV,
) -> AgentReply:
    """One agent run. Any failure is an `AgentReply` with `error` set, never an exception. `strip` names the
    variables left out of its environment, and GitHub tokens are always left out."""
    removed = {*strip, *GITHUB_TOKENS}
    try:
        done = await runner(argv, {k: v for k, v in env.items() if k not in removed}, cwd, prompt, timeout_s)
    except TimeoutError:
        return _failed(f"{name} timed out after {timeout_s:.0f}s" if timeout_s else f"{name} timed out")
    except FileNotFoundError as error:
        return _failed(f"{name} could not start: its command is not installed or not on PATH ({error})")
    except OSError as error:
        return _failed(f"{name} could not start: {error}")
    reply = parse(done.stdout)
    if done.code != 0:
        reply = replace(
            reply, error=f"{name} exited with code {done.code}" + (f" ({reply.error})" if reply.error else "")
        )
    if reply.error and done.stderr.strip():
        reply = replace(reply, error=f"{reply.error}: {done.stderr.strip()[-500:]}")
    return reply


def _failed(error: str) -> AgentReply:
    return AgentReply(None, "", 0, 0, 0.0, error)


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def parse_claude(stdout: str) -> AgentReply:
    """Read `claude -p --output-format json`. Tokens and cost are kept even when the run failed."""
    try:
        data = json.loads(stdout)
    except ValueError:
        return _failed("claude printed no JSON reply")
    if not isinstance(data, dict):
        return _failed("claude's reply is not a JSON object")
    raw_usage = data.get("usage")
    usage = raw_usage if isinstance(raw_usage, dict) else {}
    cost = data.get("total_cost_usd")
    structured = data.get("structured_output")
    raw_text = data.get("result")
    text = raw_text if isinstance(raw_text, str) else ""
    failed = data.get("is_error") is not False or data.get("subtype") != "success"
    return AgentReply(
        structured=structured if isinstance(structured, dict) else None,
        text=text,
        prompt_tokens=sum(
            _count(usage.get(k)) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
        ),
        completion_tokens=_count(usage.get("output_tokens")),
        notional_usd=float(cost) if isinstance(cost, int | float) and not isinstance(cost, bool) else 0.0,
        error=f"claude reported an error ({data.get('subtype')}): {text[:300]}" if failed else None,
    )


# Untrusted input reaches these runs, so nothing the checkout or the user's setup holds may change them:
# no settings or hooks, no MCP servers, no slash commands, file tools confined to the working directory.
_CLAUDE_COMMON = (
    "--output-format",
    "json",
    "--setting-sources",
    "",
    "--strict-mcp-config",
    "--disable-slash-commands",
    "--no-session-persistence",
    "--permission-mode",
    "dontAsk",
    "--restricted",
)


@dataclass(frozen=True)
class ClaudeCode:
    """`claude -p` on one model, on the user's Claude Code login."""

    model: str
    base_env: Mapping[str, str]
    runner: AgentRunner = subprocess_agent
    name: str = "claude-code"
    strip: tuple[str, ...] = STRIPPED_ENV

    def _argv(self, system: str, *tools: str) -> list[str]:
        return ["claude", "-p", *_CLAUDE_COMMON, "--model", self.model, "--system-prompt", system, "--tools", *tools]

    async def explore(
        self, prompt: str, system: str, schema: str, cwd: Path, max_usd: float | None = None
    ) -> AgentReply:
        argv = [*self._argv(system, "Read,Grep,Glob"), "--json-schema", schema]
        if max_usd is not None:
            argv += ["--max-budget-usd", f"{max_usd:.4f}"]
        return await run_agent(
            self.name,
            argv,
            env=self.base_env,
            cwd=cwd,
            prompt=prompt,
            timeout_s=None,
            runner=self.runner,
            parse=parse_claude,
            strip=self.strip,
        )

    async def complete(self, prompt: str, system: str) -> AgentReply:
        return await run_agent(
            self.name,
            self._argv(system, ""),
            env=self.base_env,
            cwd=None,
            prompt=prompt,
            timeout_s=COMPLETION_TIMEOUT_S,
            runner=self.runner,
            parse=parse_claude,
            strip=self.strip,
        )


CLAUDE_CODE = AgentSpec(
    name="claude-code",
    native_prefix="anthropic/",
    defaults={"finder": "claude-sonnet-5-5", "verifier": "claude-haiku-5-5", "summarizer": "claude-haiku-5-5"},
    start=lambda model, env, runner: ClaudeCode(model, env, runner),
    api_keys=("ANTHROPIC_API_KEY",),
    start_api=lambda model, env, runner: ClaudeCode(
        model, api_env(env, ("ANTHROPIC_API_KEY",)), runner, strip=GITHUB_TOKENS
    ),
    metered_env=(
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_BASE_URL",
        "CLAUDE_CODE_USE_BEDROCK",
        "CLAUDE_CODE_USE_VERTEX",
        "CLAUDE_CODE_USE_FOUNDRY",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AWS_PROFILE",
        "AWS_BEARER_TOKEN_BEDROCK",
    ),
)

AGENTS: Mapping[str, AgentSpec] = {spec.name: spec for spec in (CLAUDE_CODE,)}
HARNESS_SPECS: Mapping[str, AgentSpec] = {
    spec.name: spec for spec in (CLAUDE_CODE,)
}  # what an orchestrated review runs


class AgentError(RuntimeError):
    pass


class AgentModelClient:
    """A `ModelClient` that answers each call with one no-tools agent run, charged to the budget as a subscription
    row. One client serves one run, so it says once per model that the agent cannot run it."""

    def __init__(
        self, budget: Budget, spec: AgentSpec, *, base_env: Mapping[str, str], runner: AgentRunner = subprocess_agent
    ):
        self.budget = budget
        self.spec = spec
        self.base_env = base_env
        self.runner = runner
        self._warned: set[str] = set()

    async def complete_json(self, role: Role, model: str, system: str, user: str) -> dict:
        self.budget.check()
        native = self.spec.model_for(role, model, self._warned)
        reply = await self.spec.start(native, self.base_env, self.runner).complete(user, system)
        self.budget.charge(
            role,
            native,
            usd=reply.notional_usd,
            prompt_tokens=reply.prompt_tokens,
            completion_tokens=reply.completion_tokens,
            billing="subscription",
        )
        if reply.error:
            raise AgentError(reply.error)
        return extract_json(reply.text)
