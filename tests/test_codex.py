"""The Codex agent CLI.

UNVERIFIED LIVE: Codex is not installed where this was written. `data/codex_exec_review.jsonl` is written from the
documented shape of `codex exec --json` (item.completed with an agent_message item, turn.completed with usage), not
recorded from a run. Check the argv and the event shapes against a real run before relying on them.
"""

from __future__ import annotations

import json
from pathlib import Path

from conftest import sync
from test_agents import FakeAgent

from sift.agent_harness import ORCHESTRATED_SCHEMA
from sift.agents import (
    CODEX,
    CODEX_SANDBOX_CONFIG,
    AgentReply,
    Codex,
    Completed,
    api_env,
    codex_config_args,
    parse_codex,
    strict_schema,
)
from sift.llm import token_price_usd

RECORDED = (Path(__file__).parent / "data" / "codex_exec_review.jsonl").read_text()
MODEL = "openai/gpt-6.3-astra"


def test_the_final_agent_message_is_the_answer_and_the_usage_is_priced_through_litellm():
    reply = parse_codex(RECORDED, MODEL)

    assert reply.error is None
    (issue,) = reply.structured["issues"]
    assert issue["relevant_file"] == "app/db.py" and issue["related"][0]["relevant_file"] == "app/api.py"
    assert (reply.prompt_tokens, reply.completion_tokens) == (24763, 122)
    assert reply.notional_usd == token_price_usd(MODEL, 24763, 122) and reply.notional_usd > 0


def test_usage_adds_up_over_turns_and_an_unpriced_model_has_no_price():
    two = RECORDED + RECORDED.splitlines()[-1] + "\n"
    assert parse_codex(two, MODEL).prompt_tokens == 2 * 24763
    assert parse_codex(RECORDED, "nobody/no-such-model").notional_usd is None


def test_a_failed_turn_a_missing_answer_and_noise_are_errors_not_exceptions():
    failed = '{"type":"turn.failed","error":{"message":"rate limited"}}\n'
    assert "rate limited" in parse_codex("garbage\n[1]\n" + failed, MODEL).error
    assert "no final message" in parse_codex('{"type":"turn.started"}\n', MODEL).error
    text = '{"type":"item.completed","item":{"type":"agent_message","text":"I found nothing"}}\n'
    assert "not a JSON object" in parse_codex(text, MODEL).error


def test_the_strict_schema_requires_every_property_and_makes_the_optional_ones_nullable():
    strict = strict_schema(json.loads(ORCHESTRATED_SCHEMA))
    item = strict["properties"]["issues"]["items"]
    assert item["additionalProperties"] is False and set(item["required"]) == set(item["properties"])
    assert item["properties"]["improved_code"]["type"] == ["string", "null"]
    assert item["properties"]["related"]["type"] == ["array", "null"]
    assert "minimum" not in item["properties"]["confidence"]
    assert item["properties"]["related"]["items"]["additionalProperties"] is False
    assert json.loads(ORCHESTRATED_SCHEMA)["properties"]["issues"]["items"].get("additionalProperties") is None


@sync
async def test_codex_runs_read_only_in_the_checkout_with_the_prompt_on_stdin(tmp_path):
    runner = FakeAgent(Completed(0, RECORDED, ""))
    schema_seen = {}

    async def spying(argv, env, cwd, stdin, timeout_s):
        schema_seen.update(json.loads(Path(argv[argv.index("--output-schema") + 1]).read_text()))
        return await runner(argv, env, cwd, stdin, timeout_s)

    reply = await Codex("gpt-6.3-astra", {"PATH": "/bin"}, spying).explore(
        "the prompt", "be terse", ORCHESTRATED_SCHEMA, tmp_path
    )

    (call,) = runner.calls
    argv = call["argv"]
    assert argv[:3] == ["codex", "exec", "--json"] and argv[-1] == "-"
    assert "--sandbox" not in argv and "--skip-git-repo-check" in argv and "--ignore-user-config" in argv
    assert [argv[i + 1] for i, a in enumerate(argv) if a == "-c"] == list(CODEX_SANDBOX_CONFIG)
    assert call["env"]["CODEX_HOME"] != str(Path.home() / ".codex") and "home" in call["env"]["CODEX_HOME"]
    assert argv[argv.index("-m") + 1] == "gpt-6.3-astra" and argv[argv.index("-C") + 1] == str(tmp_path)
    assert call["stdin"] == "be terse\n\nthe prompt" and call["cwd"] == tmp_path
    assert schema_seen["properties"]["issues"]["items"]["additionalProperties"] is False
    assert isinstance(reply, AgentReply) and reply.error is None


@sync
async def test_codex_has_no_completion_mode():
    assert "cannot answer" in (await Codex("m", {}).complete("p", "s")).error


def test_codex_keeps_only_its_own_keys_and_never_a_github_token():
    env = {
        "PATH": "/bin",
        "OPENAI_API_KEY": "o",
        "CODEX_API_KEY": "c",
        "ANTHROPIC_API_KEY": "a",
        "GEMINI_API_KEY": "g",
        "GITHUB_TOKEN": "t",
        "GH_TOKEN": "t",
        "AWS_PROFILE": "p",
    }
    assert api_env(env, CODEX.api_keys) == {"PATH": "/bin", "OPENAI_API_KEY": "o", "CODEX_API_KEY": "c"}


@sync
async def test_the_env_codex_is_run_with_has_no_github_token_even_if_asked_to_keep_it():
    runner = FakeAgent(Completed(0, RECORDED, ""))
    spec_cli = CODEX.start_api("gpt-6.3-astra", {"OPENAI_API_KEY": "o", "GITHUB_TOKEN": "t"}, runner)
    await spec_cli.explore("p", "s", ORCHESTRATED_SCHEMA, Path("."))
    assert runner.calls[0]["env"].keys() == {"OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_HOME"}


@sync
async def test_a_missing_codex_binary_is_a_clear_error(tmp_path):
    reply = await Codex("m", {}, FakeAgent(FileNotFoundError("codex"))).explore("p", "s", ORCHESTRATED_SCHEMA, tmp_path)
    assert "codex could not start: its command is not installed" in reply.error


def test_the_sandbox_overrides_deny_by_default_and_are_valid_toml():
    import tomllib

    parsed = tomllib.loads("\n".join(CODEX_SANDBOX_CONFIG))
    profile = parsed["permissions"]["sift"]
    assert parsed["default_permissions"] == "sift" and profile["network"] == {"enabled": False}
    assert profile["filesystem"] == {":minimal": "read", ":workspace_roots": {".": "read", ".git/config": "deny"}}
    assert parsed["shell_environment_policy"]["inherit"] == "none"
    assert set(parsed["shell_environment_policy"]["set"]) == {"PATH", "HOME", "LANG"}


def test_the_probe_prints_the_same_overrides_sift_runs_with():
    import subprocess
    import sys

    out = subprocess.run(
        [sys.executable, "-m", "sift.agents", "--print-codex-sandbox-args"], capture_output=True, text=True, check=True
    ).stdout
    assert out.splitlines() == codex_config_args()
