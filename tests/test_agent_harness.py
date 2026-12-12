from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path

import pytest
from conftest import make_pr, sync

from sift.agent_harness import MAX_DIFF_CHARS, AgentSpec, CodingAgentHarness, agent_finder, fit_diff
from sift.agents import CLAUDE_CODE, AgentReply, Completed
from sift.config import parse_config
from sift.finder import candidate_from
from sift.harness import Workspace, plan_tasks

RECORDED = json.loads((Path(__file__).parent / "data" / "claude_review_reply.json").read_text())
ISSUE = RECORDED["structured_output"]["issues"][0]


class FakeAgent:
    name = "fake-agent"

    def __init__(self, reply: AgentReply | Exception):
        self.reply = reply
        self.calls: list[tuple] = []

    async def explore(self, prompt, system, schema, cwd):
        self.calls.append((prompt, system, schema, cwd))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    async def complete(self, prompt, system):
        raise AssertionError("the finder explores")


def answered(*issues, error=None, usd=0.25) -> AgentReply:
    structured = None if error else {"issues": list(issues)}
    return AgentReply(structured, "", 10, 5, usd, error)


def harness(agent, max_findings=6) -> CodingAgentHarness:
    return CodingAgentHarness(agent, "claude-sonnet-5-5", max_findings)


(TASK, *_) = plan_tasks(parse_config("review:\n  level: quick", guidance="Never log tokens."), ("gen.lock",))
PR = make_pr()


@sync
async def test_a_pass_explores_the_checkout_and_its_issues_become_candidates_priced_as_the_agent_reported(tmp_path):
    agent = FakeAgent(answered({**ISSUE, "relevant_file": f"{tmp_path}/app/db.py"}))
    result = await harness(agent).review(TASK, PR, Workspace(tmp_path, "diff --git a/app/db.py b/app/db.py\n+x"))

    (candidate,) = result.candidates
    assert (candidate.span.path, candidate.span.start, candidate.span.end) == ("app/db.py", 41, 43)
    assert candidate.lens == TASK.name and candidate.finder_confidence == 8
    charge = result.charge
    assert (charge.harness, charge.model, charge.usd, charge.billing) == (
        "fake-agent",
        "claude-sonnet-5-5",
        0.25,
        "subscription",
    )
    assert (charge.prompt_tokens, charge.completion_tokens, result.completed) == (10, 5, True)
    ((prompt, _, schema, cwd),) = agent.calls
    assert cwd == tmp_path and "Never log tokens." in prompt and "introduced by this diff" in prompt
    assert set(json.loads(schema)["properties"]) == {"issues"}


@sync
async def test_a_failed_pass_is_incomplete_but_still_reports_its_cost(tmp_path):
    result = await harness(FakeAgent(answered(error="max turns", usd=0.3))).review(TASK, PR, Workspace(tmp_path, "d"))
    assert not result.completed and result.candidates == () and result.charge.usd == 0.3


@sync
async def test_a_pass_past_its_deadline_fails_without_a_cost(tmp_path):
    result = await harness(FakeAgent(TimeoutError())).review(TASK, PR, Workspace(tmp_path, "d"))
    assert not result.completed and result.charge.usd == 0.0


@sync
async def test_the_finding_cap_is_applied_once_to_what_the_agent_returns(tmp_path):
    issues = [{**ISSUE, "relevant_file": "a.py", "start_line": n, "end_line": n} for n in range(1, 9)]
    result = await harness(FakeAgent(answered(*issues)), max_findings=3).review(TASK, PR, Workspace(tmp_path, "d"))
    assert [c.span.start for c in result.candidates] == [1, 2, 3]


def test_paths_are_made_relative_and_anything_outside_the_checkout_is_dropped(tmp_path, caplog):
    def path_of(raw):
        c = candidate_from({**ISSUE, "relevant_file": raw}, "logic", root=tmp_path)
        return c and c.span.path

    assert path_of(f"{tmp_path}/app/../app/db.py") == "app/db.py"
    assert path_of("./app//db.py") == "app/db.py"
    assert path_of("/app/db.py") == "app/db.py"
    assert path_of("../secrets.py") is None and path_of(f"{tmp_path}/../secrets.py") is None
    assert "outside the repository" in caplog.text


def test_the_prompt_leaves_out_hidden_files_and_fences_the_diff_with_a_token_the_author_cannot_guess():
    diff = "diff --git a/a.py b/a.py\n+a\ndiff --git a/gen.lock b/gen.lock\n+lock\n"
    one, other = harness(FakeAgent(answered())), harness(FakeAgent(answered()))
    prompt = one.prompt(TASK, diff)
    assert "+a" in prompt and "+lock" not in prompt
    assert f"<diff-{one.fence}>" in prompt and one.fence != other.fence


def test_a_diff_over_the_cap_shows_whole_file_sections_and_names_the_rest():
    big = "diff --git a/big.py b/big.py\n" + "+x\n" * (MAX_DIFF_CHARS // 3)
    small = "diff --git a/small.py b/small.py\n+y\n"
    shown, omitted = fit_diff(small + big + small.replace("small", "tiny"), ())
    assert "small.py" in shown and "tiny.py" in shown and "big.py" not in shown and omitted == ["big.py"]
    assert "not shown" in harness(FakeAgent(answered())).prompt(TASK, small + big)


@sync
async def test_the_agent_finder_runs_every_task_in_one_checkout_and_charges_each_pass(tmp_path, monkeypatch):
    entered = []

    @contextmanager
    def checkout(repository, sha, token):
        entered.append((repository, sha, token))
        yield tmp_path

    monkeypatch.setattr("sift.harness.checkout", checkout)

    class Source:
        def compare_diff(self, base, head):
            return "the diff"

    runs = []

    async def runner(argv, env, cwd, stdin, timeout_s):
        runs.append(cwd)
        body = {
            "subtype": "success",
            "is_error": False,
            "structured_output": RECORDED["structured_output"],
            "total_cost_usd": 0.1,
            "usage": {"input_tokens": 3, "output_tokens": 2},
        }
        return Completed(0, json.dumps(body), "")

    find = agent_finder(CLAUDE_CODE, {}, runner)
    result = await find(PR, parse_config(None), (), Source(), "tok")
    assert entered == [("acme/widgets", "e" * 40, "tok")] and runs == [tmp_path, tmp_path]
    assert result.completed_passes == 2 and len(result.candidates) == 2
    assert [c.usd for c in result.charges] == [0.1, 0.1] and {c.billing for c in result.charges} == {"subscription"}


def test_an_agent_spec_names_the_models_it_can_run():
    assert isinstance(CLAUDE_CODE, AgentSpec) and CLAUDE_CODE.model_for("finder", "anthropic/x", set()) == "x"


@pytest.mark.parametrize("bad", [None, "x", {"issues": "no"}])
@sync
async def test_an_answer_without_an_issue_list_fails_the_pass(tmp_path, bad):
    reply = AgentReply(bad if isinstance(bad, dict) else None, "", 1, 1, 0.0, None)
    assert not (await harness(FakeAgent(reply)).review(TASK, PR, Workspace(tmp_path, "d"))).completed


def test_the_related_field_is_in_the_orchestrated_schema_only():
    import json

    from sift.agent_harness import AGENT_SCHEMA, ORCHESTRATED_SCHEMA, RELATED_HINT

    def item(schema):
        return json.loads(schema)["properties"]["issues"]["items"]["properties"]

    assert "related" in item(ORCHESTRATED_SCHEMA) and "related" not in item(AGENT_SCHEMA)
    assert "related" not in json.loads(ORCHESTRATED_SCHEMA)["properties"]["issues"]["items"]["required"]
    assert RELATED_HINT
