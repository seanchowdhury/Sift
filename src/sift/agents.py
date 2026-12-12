"""Coding agent CLIs run headless, as Sift's finder and as the model behind its verifier and summarizer.

Each agent is one `AgentCli` entry in `AGENTS`: how to build its argv and env, how to read its reply, and
which of its models stands in for a Sift role. The agent bills its own login, so the keys Sift would bill
and the GitHub token are stripped from its environment.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from sift.llm import Budget, extract_json
from sift.usage import Role

log = logging.getLogger("sift")

STRIPPED_ENV = ("ANTHROPIC_API_KEY", "GITHUB_TOKEN", "GH_TOKEN", "OPENAI_API_KEY", "GEMINI_API_KEY")
DEFAULT_TIMEOUT_S = 180.0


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


AgentRunner = Callable[[list[str], Mapping[str, str], Path | None, str, float], Awaitable[Completed]]


async def subprocess_agent(argv: list[str], env: Mapping[str, str], cwd: Path | None, stdin: str,
                           timeout_s: float) -> Completed:
    """Run the agent with the prompt on stdin, so a large diff never meets the argv length limit."""
    process = await asyncio.create_subprocess_exec(
        *argv, env=dict(env), cwd=cwd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(process.communicate(stdin.encode()), timeout_s)
    except TimeoutError:
        process.kill()
        await process.wait()
        raise
    return Completed(process.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace"))


@dataclass(frozen=True)
class AgentCli:
    name: str
    explore_argv: Callable[[str, str, str], list[str]]  # (model, system, JSON schema): read-only file tools
    complete_argv: Callable[[str, str], list[str]]  # (model, system): no tools
    parse: Callable[[str], AgentReply]
    native_prefix: str  # Sift model ids with this prefix name one of the agent's own models
    defaults: Mapping[Role, str]

    def env(self, base: Mapping[str, str]) -> dict[str, str]:
        return {k: v for k, v in base.items() if k not in STRIPPED_ENV}

    def model_for(self, role: Role, model: str) -> str:
        if model.startswith(self.native_prefix):
            return model.removeprefix(self.native_prefix)
        if (self.name, model) not in _substituted:
            _substituted.add((self.name, model))
            log.info("%s cannot run %s; the %s role uses %s", self.name, model, role, self.defaults[role])
        return self.defaults[role]


_substituted: set[tuple[str, str]] = set()


async def ask(agent: AgentCli, argv: list[str], *, base_env: Mapping[str, str], cwd: Path | None, prompt: str,
              timeout_s: float, runner: AgentRunner = subprocess_agent) -> AgentReply:
    """One agent run. Any failure is an `AgentReply` with `error` set, never an exception."""
    try:
        done = await runner(argv, agent.env(base_env), cwd, prompt, timeout_s)
    except TimeoutError:
        return _failed(f"{agent.name} timed out after {timeout_s:.0f}s")
    except OSError as error:
        return _failed(f"{agent.name} could not start: {error}")
    reply = agent.parse(done.stdout)
    if done.code != 0:
        reply = _with_error(reply, f"{agent.name} exited with code {done.code}"
                            + (f" ({reply.error})" if reply.error else ""))
    if reply.error and done.stderr.strip():
        reply = _with_error(reply, f"{reply.error}: {done.stderr.strip()[-500:]}")
    return reply


def _failed(error: str) -> AgentReply:
    return AgentReply(None, "", 0, 0, 0.0, error)


def _with_error(reply: AgentReply, error: str) -> AgentReply:
    return AgentReply(reply.structured, reply.text, reply.prompt_tokens, reply.completion_tokens,
                      reply.notional_usd, error)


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
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    cost = data.get("total_cost_usd")
    structured = data.get("structured_output")
    text = data.get("result") if isinstance(data.get("result"), str) else ""
    failed = data.get("is_error") is not False or data.get("subtype") != "success"
    return AgentReply(
        structured=structured if isinstance(structured, dict) else None,
        text=text,
        prompt_tokens=sum(_count(usage.get(k)) for k in (
            "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")),
        completion_tokens=_count(usage.get("output_tokens")),
        notional_usd=float(cost) if isinstance(cost, int | float) and not isinstance(cost, bool) else 0.0,
        error=f"claude reported an error ({data.get('subtype')}): {text[:300]}" if failed else None,
    )


# Untrusted input reaches these runs, so nothing the checkout or the user's setup holds may change them:
# no settings or hooks, no MCP servers, no slash commands, file tools confined to the working directory.
_CLAUDE_COMMON = ("--output-format", "json", "--setting-sources", "", "--strict-mcp-config",
                  "--disable-slash-commands", "--no-session-persistence", "--permission-mode", "dontAsk",
                  "--restricted")

CLAUDE_CODE = AgentCli(
    name="claude-code",
    explore_argv=lambda model, system, schema: [
        "claude", "-p", *_CLAUDE_COMMON, "--model", model, "--system-prompt", system,
        "--tools", "Read,Grep,Glob", "--json-schema", schema],
    complete_argv=lambda model, system: [
        "claude", "-p", *_CLAUDE_COMMON, "--model", model, "--system-prompt", system, "--tools", ""],
    parse=parse_claude,
    native_prefix="anthropic/",
    defaults={"finder": "claude-sonnet-5-5", "verifier": "claude-haiku-5-5", "summarizer": "claude-haiku-5-5"},
)

AGENTS: Mapping[str, AgentCli] = {agent.name: agent for agent in (CLAUDE_CODE,)}


class AgentError(RuntimeError):
    pass


class AgentModelClient:
    """A `ModelClient` that answers each call with one no-tools agent run, charged to the budget."""

    def __init__(self, budget: Budget, agent: AgentCli, *, base_env: Mapping[str, str],
                 runner: AgentRunner = subprocess_agent, timeout_s: float = DEFAULT_TIMEOUT_S):
        self.budget = budget
        self.agent = agent
        self.base_env = base_env
        self.runner = runner
        self.timeout_s = timeout_s

    async def complete_json(self, role: Role, model: str, system: str, user: str) -> dict:
        self.budget.check()
        native = self.agent.model_for(role, model)
        reply = await ask(self.agent, self.agent.complete_argv(native, system), base_env=self.base_env, cwd=None,
                          prompt=user, timeout_s=self.timeout_s, runner=self.runner)
        self.budget.charge(role, native, usd=reply.notional_usd, prompt_tokens=reply.prompt_tokens,
                           completion_tokens=reply.completion_tokens)
        if reply.error:
            raise AgentError(reply.error)
        return extract_json(reply.text)
