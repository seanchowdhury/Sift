"""The orchestrated finder with a fake agent CLI, a fake PR-Agent and a fake checkout. No model is called."""

from __future__ import annotations

import asyncio
import json
from contextlib import contextmanager
from pathlib import Path

from conftest import make_pr, sync

import sift.orchestrator as orchestrator_module
from sift.agents import Completed
from sift.budget import FinderPool
from sift.config import parse_config
from sift.domain import Span
from sift.harness import Charge, HarnessResult, ReviewTask
from sift.orchestrator import MeteredHarness, api_harnesses, orchestrator
from sift.plan import plan

DIFF = "diff --git a/app/db.py b/app/db.py\n+x\n"
PR = make_pr(labels=("sift:multi-agent",))
ENV = {
    "PATH": "/bin",
    "GITHUB_TOKEN": "gh",
    "ANTHROPIC_API_KEY": "ak",
    "OPENAI_API_KEY": "ok",
    "GEMINI_API_KEY": "gk",
    "AWS_PROFILE": "p",
}
CLAUDE_ISSUE = {
    "relevant_file": "app/db.py",
    "start_line": 5,
    "end_line": 5,
    "issue_header": "Race",
    "issue_content": "The cache is written without a lock.",
    "confidence": 8,
    "related": [{"relevant_file": "app/cache.py", "start_line": 9, "end_line": 9}],
}


class Source:
    def compare_diff(self, base, head):
        return DIFF


def checkout_in(root: Path):
    @contextmanager
    def check_out(repo, sha, token):
        yield root

    return check_out


def claude_answer(cost=0.1, issues=(CLAUDE_ISSUE,)) -> Completed:
    data = {
        "subtype": "success",
        "is_error": False,
        "result": "",
        "structured_output": {"issues": list(issues)},
        "total_cost_usd": cost,
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }
    return Completed(0, json.dumps(data), "")


class Fakes:
    def __init__(self, *, claude: Completed | Exception | None = None, pr_agent_tokens=(1200, 300)):
        self.claude = claude or claude_answer()
        self.pr_agent_tokens = pr_agent_tokens
        self.claude_calls: list[dict] = []
        self.pr_agent_calls = 0

    async def agent_runner(self, argv, env, cwd, stdin, timeout_s):
        self.claude_calls.append({"argv": argv, "env": dict(env), "stdin": stdin})
        if isinstance(self.claude, Exception):
            raise self.claude
        return self.claude

    async def pr_runner(self, argv, env):
        self.pr_agent_calls += 1
        data = {
            "review": {
                "key_issues_to_review": [
                    {
                        "relevant_file": "app/db.py",
                        "start_line": 6,
                        "end_line": 6,
                        "issue_header": "Race",
                        "issue_content": "The cache is written without a lock.",
                    }
                ]
            },
            "usage": {"prompt_tokens": self.pr_agent_tokens[0], "completion_tokens": self.pr_agent_tokens[1]},
            "coverage": {},
        }
        Path(argv[argv.index("--json-output") + 1]).write_text(json.dumps(data))
        return 0


async def find(fakes: Fakes, tmp_path, *, limit=3.0, config=None):
    cfg = config or parse_config(None)
    the_plan = plan(PR, ["app/db.py"], cfg, "CTX BLOCK", team=cfg.orchestrate.agents)
    build = api_harnesses(ENV, runner=fakes.agent_runner, pr_runner=fakes.pr_runner)
    run = orchestrator(build, check_out=checkout_in(tmp_path))
    return await run(PR, cfg, the_plan, Source(), "gh", limit)


@sync
async def test_every_task_runs_and_each_candidate_says_who_found_it_and_where_else(tmp_path):
    fakes = Fakes()
    result = await find(fakes, tmp_path)

    assert fakes.pr_agent_calls == 2 and len(fakes.claude_calls) == 1
    assert sorted(c.found_by for c in result.candidates) == [
        ("claude-code/logic+security+api_contract@app",),
        ("pr-agent/logic+api_contract@app",),
        ("pr-agent/security+concurrency@app",),
    ]
    claude = next(c for c in result.candidates if c.found_by[0].startswith("claude-code"))
    assert claude.related == (Span("app/cache.py", 9, 9),)
    assert "CTX BLOCK" in fakes.claude_calls[0]["stdin"] and "related" in fakes.claude_calls[0]["stdin"]
    assert result.failed_passes == 0 and result.completed_passes == 3
    assert {(c.harness, c.billing) for c in result.charges} == {("pr-agent", "api"), ("claude-code", "api")}


@sync
async def test_claude_is_capped_at_its_share_after_the_verifier_reserve(tmp_path):
    fakes = Fakes()
    await find(fakes, tmp_path, limit=3.0)

    # 3 tasks x 6 findings x $0.03 = $0.54 reserved; $2.46 over 3 tasks is $0.82 each
    argv = fakes.claude_calls[0]["argv"]
    assert argv[argv.index("--max-budget-usd") + 1] == "0.8200"


@sync
async def test_the_agent_env_keeps_only_its_own_key_and_never_a_github_token(tmp_path):
    fakes = Fakes()
    await find(fakes, tmp_path)

    env = fakes.claude_calls[0]["env"]
    assert env["ANTHROPIC_API_KEY"] == "ak" and env["PATH"] == "/bin"
    assert not {"GITHUB_TOKEN", "OPENAI_API_KEY", "GEMINI_API_KEY", "AWS_PROFILE"} & set(env)


@sync
async def test_a_limit_too_small_to_share_skips_every_task_and_says_so(tmp_path, caplog):
    fakes = Fakes()
    result = await find(fakes, tmp_path, limit=0.1)

    assert fakes.pr_agent_calls == 0 and not fakes.claude_calls
    assert result.skipped_passes == 3 and result.failed_passes == 0 and result.candidates == ()
    assert "under the minimum" in caplog.text


@sync
async def test_a_skipped_task_leaves_its_share_to_the_others_and_is_counted(tmp_path):
    fakes = Fakes()
    result = await find(fakes, tmp_path, limit=0.5)  # $0.25 for three tasks: the first share is $0.08

    assert result.skipped_passes == 1 and result.completed_passes == 2 and result.failed_passes == 0


@sync
async def test_overspend_by_an_uncapped_harness_comes_out_of_the_tasks_that_start_after_it(tmp_path, monkeypatch):
    monkeypatch.setattr(orchestrator_module, "MAX_PARALLEL_TASKS", 1)
    # 1M prompt tokens in each PR-Agent task is about $3 at Sonnet's price: far past its grant
    fakes = Fakes(pr_agent_tokens=(1_000_000, 0))
    sonnet = parse_config("roles:\n  finder: anthropic/claude-sonnet-5-5\n")
    result = await find(fakes, tmp_path, limit=3.0, config=sonnet)

    assert fakes.pr_agent_calls == 2 and not fakes.claude_calls  # nothing was left for the agent task
    assert result.skipped_passes == 1 and result.completed_passes == 2


@sync
async def test_a_missing_agent_cli_fails_its_task_with_a_clear_log_line_and_the_others_still_run(tmp_path, caplog):
    fakes = Fakes(claude=FileNotFoundError("claude"))
    result = await find(fakes, tmp_path)

    assert result.failed_passes == 1 and result.completed_passes == 2 and fakes.pr_agent_calls == 2
    assert "claude-code could not start: its command is not installed" in caplog.text


class Inner:
    name, model, billing, needs_workspace = "agent", "m", "subscription", False

    async def review(self, task, pr, workspace):
        return HarnessResult(task.name, (), Charge("agent", "m", 1, 1, 5.0, "subscription"))


@sync
async def test_a_subscription_harness_is_never_metered_or_skipped():
    pool = FinderPool(0.0, 0)
    harness = MeteredHarness(Inner(), pool, asyncio.Semaphore(1), capped=True)
    result = await harness.review(ReviewTask((), "", 1.0), PR, None)
    assert result.completed and not result.skipped and pool.spent_usd == 0.0


@sync
async def test_a_codex_assignment_runs_uncapped_with_only_the_openai_keys_and_is_charged_after(tmp_path):
    codex_run = (Path(__file__).parent / "data" / "codex_exec_review.jsonl").read_text()
    seen = []

    class Mixed(Fakes):
        async def agent_runner(self, argv, env, cwd, stdin, timeout_s):
            if argv[0] != "codex":
                return await super().agent_runner(argv, env, cwd, stdin, timeout_s)
            seen.append((argv, dict(env)))
            return Completed(0, codex_run, "")

    cfg = parse_config(
        "orchestrate:\n  agents:\n    - harness: codex\n      model: openai/gpt-6.3-astra\n"
        "      concerns: [concurrency, tests]"
    )
    result = await find(Mixed(), tmp_path, config=cfg)

    ((argv, env),) = seen
    assert "--max-budget-usd" not in argv and argv[argv.index("-m") + 1] == "gpt-6.3-astra"
    assert set(env) == {"PATH", "OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_HOME"}
    (candidate,) = result.candidates
    assert candidate.found_by == ("codex/concurrency+tests@app",) and candidate.related == (Span("app/api.py", 12, 12),)
    (charge,) = result.charges
    assert (charge.harness, charge.billing, charge.prompt_tokens) == ("codex", "api", 24763) and charge.usd
