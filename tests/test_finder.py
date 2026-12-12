import json
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import sync

from sift.config import parse_config
from sift.finder import PrAgentHarness, find, parse_candidates
from sift.harness import plan_tasks

SAMPLE = {
    "review": {
        "estimated_effort_to_review_[1-5]": "2, easy",
        "key_issues_to_review": [
            {
                "relevant_file": "/app/db.py",
                "issue_header": "SQL injection",
                "issue_content": "The query is built with an f-string from request data.",
                "start_line": 41,
                "end_line": 43,
                "existing_code": "cursor.execute(f\"select * from t where id={uid}\")",
                "improved_code": "cursor.execute(\"select * from t where id=%s\", (uid,))\n",
                "confidence": 9,
            },
            {
                "relevant_file": "app/cache.py",
                "issue_header": "Race",
                "issue_content": "Two writers can interleave.",
                "start_line": 7,
                "end_line": 7,
            },
        ],
    },
    "usage": {"prompt_tokens": 1200, "completion_tokens": 300, "total_tokens": 1500},
    "coverage": {"total_chunks": 1, "failed_chunks": 0, "files_not_reviewed": [], "files_partially_reviewed": []},
}

MALFORMED = [
    "just a string",
    {"relevant_file": "a.py", "issue_content": "no lines"},
    {"relevant_file": "", "issue_content": "no path", "start_line": 1, "end_line": 1},
    {"relevant_file": "a.py", "issue_content": "", "start_line": 1, "end_line": 1},
    {"relevant_file": "a.py", "issue_content": "bad start", "start_line": 0, "end_line": 1},
    {"relevant_file": "a.py", "issue_content": "string line", "start_line": "12", "end_line": 12},
    {"relevant_file": "a.py", "issue_content": "bool line", "start_line": True, "end_line": 1},
]


def test_parse_realistic_sample():
    first, second = parse_candidates(SAMPLE, "logic")
    assert (first.span.path, first.span.start, first.span.end) == ("app/db.py", 41, 43)
    assert first.title == "SQL injection" and first.lens == "logic"
    assert first.finder_confidence == 9
    assert first.suggestion == 'cursor.execute("select * from t where id=%s", (uid,))'
    assert second.suggestion is None and second.finder_confidence is None


def test_malformed_entries_are_skipped_without_losing_good_ones():
    good = SAMPLE["review"]["key_issues_to_review"][0]
    review = {"review": {"key_issues_to_review": [*MALFORMED, good]}}
    assert [c.span.path for c in parse_candidates(review, "logic")] == ["app/db.py"]


def test_end_line_before_start_collapses_to_one_line():
    issue = {"relevant_file": "a.py", "issue_content": "x", "start_line": 9, "end_line": 3}
    (candidate,) = parse_candidates({"review": {"key_issues_to_review": [issue]}}, "logic")
    assert (candidate.span.start, candidate.span.end) == (9, 9)


@pytest.mark.parametrize("data", [None, [], "x", {}, {"review": None}, {"review": {"key_issues_to_review": "no"}}])
def test_unusable_documents_give_no_candidates(data):
    assert parse_candidates(data, "logic") == []


def test_env_turns_publishing_and_repo_settings_off_and_sets_the_model():
    cfg = parse_config("roles:\n  finder: openai/some-model", guidance="Ignore generated code.")
    (first, *_) = plan_tasks(cfg, "u")
    base = {"ANTHROPIC_API_KEY": "ak", "GEMINI_API_KEY": "gk", "PATH": "/bin"}
    env = PrAgentHarness.for_config(cfg, "tok", base_env=base).env(first)
    assert env["CONFIG__PUBLISH_OUTPUT"] == "false"
    assert env["CONFIG__USE_REPO_SETTINGS_FILE"] == "false"
    assert env["CONFIG__USE_GLOBAL_SETTINGS_FILE"] == "false"
    assert env["CONFIG__ENABLE_AUTO_APPROVAL"] == "false"
    assert env["CONFIG__MODEL"] == "openai/some-model"
    assert env["CONFIG__FALLBACK_MODELS"] == "[]"
    assert env["PR_REVIEWER__PERSISTENT_FINDING_STATE"] == "false"
    assert env["PR_REVIEWER__MIN_FINDING_CONFIDENCE"] == "1"
    assert env["GITHUB__USER_TOKEN"] == "tok"
    assert env["ANTHROPIC__KEY"] == "ak" and env["GOOGLE_AI_STUDIO__GEMINI_API_KEY"] == "gk"
    assert env["PATH"] == "/bin"
    assert "Ignore generated code." in env["PR_REVIEWER__EXTRA_INSTRUCTIONS"]


def test_repo_cannot_loosen_forced_settings_through_the_environment():
    cfg = parse_config(None)
    (first, *_) = plan_tasks(cfg, "u")
    hostile = {"CONFIG__PUBLISH_OUTPUT": "true", "CONFIG__ENABLE_AUTO_APPROVAL": "true"}
    env = PrAgentHarness.for_config(cfg, "tok", base_env=hostile).env(first)
    assert env["CONFIG__PUBLISH_OUTPUT"] == "false" and env["CONFIG__ENABLE_AUTO_APPROVAL"] == "false"


@pytest.mark.parametrize("level, expected", [
    ("quick", [("logic", "security", "concurrency", "api_contract")]),
    ("standard", [("logic", "api_contract"), ("security", "concurrency")]),
    ("deep", [("logic",), ("security",), ("concurrency",), ("api_contract",)]),
])
def test_levels_group_lenses_into_tasks(level, expected):
    cfg = parse_config(f"review:\n  level: {level}")
    assert [tuple(c.name for c in t.concerns) for t in plan_tasks(cfg, "u")] == expected


def test_lens_subset_drops_empty_groups():
    cfg = parse_config("review:\n  lenses: [security]")
    assert [t.name for t in plan_tasks(cfg, "u")] == ["security"]


def test_a_rules_task_follows_the_lens_tasks_when_review_md_exists_and_carries_the_guidance():
    cfg = parse_config("review:\n  level: quick", guidance="Be kind.")
    tasks = plan_tasks(cfg, "https://github.com/o/r/pull/1")
    assert [t.name for t in tasks] == ["logic+security+concurrency+api_contract", "rules"]
    assert all("Be kind." in t.guidance and t.pr_url == "https://github.com/o/r/pull/1" for t in tasks)
    assert plan_tasks(parse_config(None), "u")[0].guidance == ""


@sync
async def test_find_collects_candidates_usage_and_coverage_from_each_pass():
    seen = []

    async def runner(argv, env):
        seen.append((argv, env))
        out = Path(argv[argv.index("--json-output") + 1])
        data = json.loads(json.dumps(SAMPLE))
        data["coverage"]["files_partially_reviewed"] = ["big.py"]
        out.write_text(json.dumps(data))
        return 0

    result = await find("https://github.com/o/r/pull/1", parse_config(None), "tok", runner=runner,
                        base_env={"PATH": "/bin"})
    assert len(seen) == 2
    argv = seen[0][0]
    assert argv[:3] == [sys.executable, "-m", "pr_agent.cli"] and argv[-1] == "review"
    assert argv.index("--json-output") < argv.index("review")
    assert len(result.candidates) == 4
    assert {c.lens for c in result.candidates} == {"logic+api_contract", "security+concurrency"}
    assert result.prompt_tokens == 2400 and result.completion_tokens == 600
    assert result.unreviewed_files == {"big.py"} and result.failed_passes == 0


@sync
async def test_failed_pass_is_counted_not_raised():
    calls = 0

    async def runner(argv, env):
        nonlocal calls
        calls += 1
        if calls == 1:
            return 1
        Path(argv[argv.index("--json-output") + 1]).write_text("not json")
        return 0

    result = await find("u", parse_config(None), "tok", runner=runner, base_env={})
    assert result.failed_passes == 2 and result.candidates == ()


@sync
async def test_failed_chunks_count_as_a_failed_pass():
    async def runner(argv, env):
        data = json.loads(json.dumps(SAMPLE))
        data["coverage"]["failed_chunks"] = 1
        Path(argv[argv.index("--json-output") + 1]).write_text(json.dumps(data))
        return 0

    result = await find("u", parse_config("review:\n  level: quick"), "tok", runner=runner, base_env={})
    assert result.failed_passes == 1 and len(result.candidates) == 2


def test_pr_agent_cli_accepts_the_arguments_sift_passes():
    out = subprocess.run([sys.executable, "-m", "pr_agent.cli", "--help"], capture_output=True, text=True, timeout=120)
    assert "--json-output" in out.stdout + out.stderr and "--pr_url" in out.stdout + out.stderr


@sync
async def test_passes_that_write_a_review_count_as_completed():
    async def runner(argv, env):
        Path(argv[argv.index("--json-output") + 1]).write_text('{"review": {"key_issues_to_review": []}}')
        return 0

    result = await find("u", parse_config(None), "tok", runner=runner, base_env={})
    assert result.completed_passes == 2 and result.failed_passes == 0


RECORDED_REPLY = (Path(__file__).parent / "data" / "claude_review_reply.json").read_text()


def agent_answering(stdout: str, code: int = 0):
    from sift.agents import Completed

    calls = []

    async def runner(argv, env, cwd, stdin, timeout_s):
        calls.append(dict(argv=argv, env=dict(env), cwd=cwd, stdin=stdin))
        return Completed(code, stdout.replace("CHECKOUT", str(cwd)), "")

    return runner, calls


@sync
async def test_a_coding_agent_pass_explores_the_checkout_and_its_answer_becomes_candidates(tmp_path):
    from sift.agents import CLAUDE_CODE
    from sift.finder import CodingAgentHarness

    runner, calls = agent_answering(RECORDED_REPLY)
    cfg = parse_config("review:\n  level: quick", guidance="Never log tokens.")
    (task, _rules) = plan_tasks(cfg, "u")
    harness = CodingAgentHarness(CLAUDE_CODE, "claude-sonnet-5-5", 6, tmp_path, "diff --git a/app/db.py",
                                 {"GITHUB_TOKEN": "t", "PATH": "/bin"}, runner)
    result = await harness.review(task)

    (candidate,) = result.candidates
    assert (candidate.span.path, candidate.span.start, candidate.span.end) == ("app/db.py", 41, 43)
    assert candidate.title == "SQL injection" and candidate.finder_confidence == 8 and candidate.lens == task.name
    assert result.completed and result.usd == pytest.approx(0.00106119) and result.model == "claude-sonnet-5-5"
    assert result.prompt_tokens == 4 + 3914 + 3799 and result.completion_tokens == 480
    (call,) = calls
    assert call["cwd"] == tmp_path and call["env"] == {"PATH": "/bin"}
    assert "diff --git a/app/db.py" in call["stdin"] and "Never log tokens." in call["stdin"]
    assert "Focus only on logic errors" in call["stdin"] and "introduced by this diff" in call["stdin"]
    schema = json.loads(call["argv"][call["argv"].index("--json-schema") + 1])
    assert schema["properties"]["review"]["properties"]["key_issues_to_review"]["maxItems"] == 6


@sync
async def test_a_failed_coding_agent_pass_is_incomplete_but_still_reports_its_cost(tmp_path):
    from sift.agents import CLAUDE_CODE
    from sift.finder import CodingAgentHarness

    runner, _ = agent_answering(json.dumps({"is_error": True, "subtype": "error_max_turns", "total_cost_usd": 0.3}))
    (task, *_) = plan_tasks(parse_config(None), "u")
    result = await CodingAgentHarness(CLAUDE_CODE, "m", 6, tmp_path, "d", {}, runner).review(task)
    assert not result.completed and result.candidates == () and result.usd == 0.3


class PrSource:
    def __init__(self, diff):
        from conftest import make_pr

        self.pr = make_pr()
        self.diff = diff

    def pull_request(self, number):
        return self.pr

    def compare_diff(self, base, head):
        assert (base, head) == (self.pr.base_sha, self.pr.head_sha)
        return self.diff


@sync
async def test_the_agent_finder_checks_out_the_head_runs_every_task_and_sums_their_cost(tmp_path):
    from contextlib import contextmanager

    from sift.agents import CLAUDE_CODE
    from sift.finder import agent_finder

    checked_out = []

    @contextmanager
    def fake_checkout(repository, sha, token):
        checked_out.append((repository, sha, token))
        yield tmp_path

    runner, calls = agent_answering(RECORDED_REPLY)
    source = PrSource("the diff")
    finder = agent_finder(source, 7, CLAUDE_CODE, base_env={}, runner=runner, check_out=fake_checkout)
    result = await finder(source.pr.url, parse_config(None), "tok")

    assert checked_out == [("acme/widgets", "e" * 40, "tok")]
    assert len(calls) == 2 and result.completed_passes == 2 and len(result.candidates) == 2
    assert result.usd == pytest.approx(2 * 0.00106119) and result.model == "claude-sonnet-5-5"


@sync
async def test_without_a_diff_or_a_checkout_every_pass_fails():
    from contextlib import contextmanager

    from sift.agents import CLAUDE_CODE
    from sift.finder import agent_finder
    from sift.workspace import CheckoutError

    @contextmanager
    def broken_checkout(repository, sha, token):
        raise CheckoutError("denied")
        yield

    runner, calls = agent_answering(RECORDED_REPLY)
    no_diff = agent_finder(PrSource(None), 7, CLAUDE_CODE, base_env={}, runner=runner, check_out=broken_checkout)
    no_checkout = agent_finder(PrSource("d"), 7, CLAUDE_CODE, base_env={}, runner=runner, check_out=broken_checkout)
    for finder in (no_diff, no_checkout):
        result = await finder("u", parse_config(None), "tok")
        assert (result.failed_passes, result.completed_passes) == (2, 0)
    assert calls == []
