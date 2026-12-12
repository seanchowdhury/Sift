from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import sync

from sift.agents import CLAUDE_CODE, STRIPPED_ENV, AgentError, AgentModelClient, ClaudeCode, Completed, parse_claude
from sift.llm import Budget

RECORDED = (Path(__file__).parent / "data" / "claude_review_reply.json").read_text()


class FakeAgent:
    """Answers every run with one `Completed`, or raises, and records what it was given."""

    def __init__(self, answer: Completed | Exception):
        self.answer = answer
        self.calls: list[dict] = []

    async def __call__(self, argv, env, cwd, stdin, timeout_s):
        self.calls.append(dict(argv=argv, env=dict(env), cwd=cwd, stdin=stdin, timeout_s=timeout_s))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def reply(text: str = '{"verdict": "confirmed"}', **fields) -> Completed:
    data = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "result": text,
        "total_cost_usd": 0.02,
        "usage": {
            "input_tokens": 3,
            "cache_creation_input_tokens": 100,
            "cache_read_input_tokens": 50,
            "output_tokens": 20,
        },
        **fields,
    }
    return Completed(0, json.dumps(data), "")


def flag(argv: list[str], name: str) -> str:
    return argv[argv.index(name) + 1]


@sync
async def test_an_exploring_run_gets_read_only_tools_the_schema_and_none_of_the_users_settings(tmp_path):
    runner = FakeAgent(reply())
    await ClaudeCode("claude-sonnet-5-5", {}, runner).explore("the prompt", "be terse", '{"type": "object"}', tmp_path)
    (call,) = runner.calls
    argv = call["argv"]
    assert argv[:2] == ["claude", "-p"] and call["cwd"] == tmp_path and call["stdin"] == "the prompt"
    assert flag(argv, "--tools") == "Read,Grep,Glob" and flag(argv, "--json-schema") == '{"type": "object"}'
    assert flag(argv, "--setting-sources") == "" and flag(argv, "--permission-mode") == "dontAsk"
    assert flag(argv, "--model") == "claude-sonnet-5-5" and flag(argv, "--system-prompt") == "be terse"
    assert {"--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence", "--restricted"} <= set(argv)
    assert "--mcp-config" not in argv


@sync
async def test_a_completion_run_has_no_tools_and_no_schema():
    runner = FakeAgent(reply())
    await ClaudeCode("claude-haiku-5-5", {}, runner).complete("p", "answer in JSON")
    (call,) = runner.calls
    argv = call["argv"]
    assert flag(argv, "--tools") == "" and "--json-schema" not in argv and call["cwd"] is None
    assert flag(argv, "--setting-sources") == "" and "--restricted" in argv


@sync
async def test_the_agent_env_drops_every_key_it_could_bill_and_the_github_token():
    base = {name: "secret" for name in STRIPPED_ENV} | {"PATH": "/bin", "HOME": "/h"}
    runner = FakeAgent(reply())
    await ClaudeCode("m", base, runner).complete("p", "s")
    assert runner.calls[0]["env"] == {"PATH": "/bin", "HOME": "/h"}
    assert "GH_ENTERPRISE_TOKEN" in STRIPPED_ENV


def test_a_metered_route_is_named():
    assert CLAUDE_CODE.metered_route({"PATH": "/bin"}) is None
    assert CLAUDE_CODE.metered_route({"CLAUDE_CODE_USE_BEDROCK": "1"}) == "CLAUDE_CODE_USE_BEDROCK"
    assert CLAUDE_CODE.metered_route({"ANTHROPIC_BASE_URL": ""}) is None


def test_a_recorded_success_gives_the_structured_review_tokens_and_list_price():
    parsed = parse_claude(RECORDED)
    assert parsed.error is None
    (issue,) = parsed.structured["issues"]
    assert issue["issue_header"] == "SQL injection"
    assert (parsed.prompt_tokens, parsed.completion_tokens) == (4 + 3914 + 3799, 480)
    assert parsed.notional_usd == pytest.approx(0.00106119)


def test_an_error_reply_keeps_its_cost_and_says_what_failed():
    parsed = parse_claude(
        json.dumps(
            {
                "is_error": True,
                "subtype": "error_max_turns",
                "result": "too long",
                "total_cost_usd": 0.4,
                "usage": {"output_tokens": 9},
            }
        )
    )
    assert "error_max_turns" in parsed.error and parsed.notional_usd == 0.4 and parsed.completion_tokens == 9


@pytest.mark.parametrize("stdout", ["", "not json", "[1, 2]", "Error: not logged in\n"])
def test_garbage_output_is_an_error_not_an_exception(stdout):
    parsed = parse_claude(stdout)
    assert parsed.error and parsed.structured is None and parsed.notional_usd == 0.0


@pytest.mark.parametrize(
    "model, expected",
    [
        ("anthropic/claude-opus-5-5", "claude-opus-5-5"),
        ("gemini/gemini-3.8-flash", "claude-haiku-5-5"),
        ("openai/some-model", "claude-haiku-5-5"),
    ],
)
def test_sift_model_ids_map_to_the_agents_models(model, expected):
    assert CLAUDE_CODE.model_for("verifier", model, set()) == expected


def test_a_model_the_agent_cannot_run_falls_back_to_the_roles_default_and_is_said_once_per_run(caplog):
    caplog.set_level("INFO", logger="sift")
    for _run in range(2):
        warned: set[str] = set()
        for _call in range(3):
            assert CLAUDE_CODE.model_for("finder", "gemini/gemini-3.8-pro", warned) == "claude-sonnet-5-5"
    assert [r.message.startswith("claude-code cannot run") for r in caplog.records] == [True, True]


@sync
async def test_a_nonzero_exit_or_timeout_or_missing_binary_is_an_error_reply():
    crashed = await ClaudeCode("m", {}, FakeAgent(Completed(1, "", "boom"))).complete("p", "s")
    assert "code 1" in crashed.error and "boom" in crashed.error
    slow = await ClaudeCode("m", {}, FakeAgent(TimeoutError())).complete("p", "s")
    assert "timed out" in slow.error
    missing = await ClaudeCode("m", {}, FakeAgent(FileNotFoundError("claude"))).complete("p", "s")
    assert "could not start" in missing.error


@sync
async def test_the_model_client_sends_the_prompt_on_stdin_and_charges_subscription_rows_that_never_stop_it():
    budget = Budget(0.01)
    agent = FakeAgent(reply('Sure: {"verdict": "confirmed"}'))
    client = AgentModelClient(budget, CLAUDE_CODE, base_env={"ANTHROPIC_API_KEY": "k", "PATH": "/bin"}, runner=agent)
    for _ in range(3):
        assert await client.complete_json("verifier", "gemini/gemini-3.8-flash", "sys", "the user") == {
            "verdict": "confirmed"
        }
    (call, *_) = agent.calls
    assert call["stdin"] == "the user" and call["env"] == {"PATH": "/bin"}
    assert flag(call["argv"], "--model") == "claude-haiku-5-5" and flag(call["argv"], "--system-prompt") == "sys"
    usage = budget.usage["verifier"]
    assert (usage.model, usage.calls, usage.prompt_tokens, usage.completion_tokens) == ("claude-haiku-5-5", 3, 459, 60)
    assert usage.billing == "subscription" and usage.usd == pytest.approx(0.06)
    assert budget.spent_usd == 0 and not budget.exhausted


@sync
async def test_a_failed_agent_call_is_charged_then_raised():
    budget = Budget(1.0)
    client = AgentModelClient(
        budget, CLAUDE_CODE, base_env={}, runner=FakeAgent(reply(is_error=True, subtype="error_during_execution"))
    )
    with pytest.raises(AgentError, match="error_during_execution"):
        await client.complete_json("summarizer", "anthropic/claude-haiku-5-5", "s", "u")
    assert budget.usage["summarizer"].usd == pytest.approx(0.02)
