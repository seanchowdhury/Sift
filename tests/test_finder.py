import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import make_pr, sync

from sift.config import DEFAULT_FINDER, parse_config
from sift.domain import Span
from sift.finder import PrAgentHarness, candidate_from, hidden_paths, parse_candidates, pr_agent_finder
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
                "existing_code": 'cursor.execute(f"select * from t where id={uid}")',
                "improved_code": 'cursor.execute("select * from t where id=%s", (uid,))\n',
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
    (first, *_) = plan_tasks(cfg)
    base = {"ANTHROPIC_API_KEY": "ak", "GEMINI_API_KEY": "gk", "OPENAI_API_KEY": "ok", "PATH": "/bin"}
    env = PrAgentHarness.for_config(cfg, "tok", base_env=base).env(first)
    assert env["CONFIG__PUBLISH_OUTPUT"] == "false"
    assert env["CONFIG__USE_REPO_SETTINGS_FILE"] == "false"
    assert env["CONFIG__USE_GLOBAL_SETTINGS_FILE"] == "false"
    assert env["CONFIG__ENABLE_AUTO_APPROVAL"] == "false"
    assert env["CONFIG__MODEL"] == "openai/some-model"
    assert env["CONFIG__FALLBACK_MODELS"] == "[]"
    assert env["LITELLM__DROP_PARAMS"] == "true"
    assert env["PR_REVIEWER__PERSISTENT_FINDING_STATE"] == "false"
    assert env["PR_REVIEWER__MIN_FINDING_CONFIDENCE"] == "1"
    assert env["GITHUB__USER_TOKEN"] == "tok"
    assert env["ANTHROPIC__KEY"] == "ak" and env["GOOGLE_AI_STUDIO__GEMINI_API_KEY"] == "gk"
    assert env["OPENAI__KEY"] == "ok"
    assert env["PATH"] == "/bin"
    assert "Ignore generated code." in env["PR_REVIEWER__EXTRA_INSTRUCTIONS"]


def test_repo_cannot_loosen_forced_settings_through_the_environment():
    cfg = parse_config(None)
    (first, *_) = plan_tasks(cfg)
    hostile = {"CONFIG__PUBLISH_OUTPUT": "true", "CONFIG__ENABLE_AUTO_APPROVAL": "true"}
    env = PrAgentHarness.for_config(cfg, "tok", base_env=hostile).env(first)
    assert env["CONFIG__PUBLISH_OUTPUT"] == "false" and env["CONFIG__ENABLE_AUTO_APPROVAL"] == "false"


def test_pr_agent_never_sees_the_jira_token():
    (first, *_) = plan_tasks(parse_config(None))
    env = PrAgentHarness.for_config(parse_config(None), "tok", base_env={"JIRA_API_TOKEN": "j" * 20}).env(first)
    assert "JIRA_API_TOKEN" not in env


@pytest.mark.parametrize(
    "level, expected",
    [
        ("quick", [("logic", "security", "concurrency", "api_contract")]),
        ("standard", [("logic", "api_contract"), ("security", "concurrency")]),
        ("deep", [("logic",), ("security",), ("concurrency",), ("api_contract",)]),
    ],
)
def test_levels_group_lenses_into_tasks(level, expected):
    cfg = parse_config(f"review:\n  level: {level}")
    assert [tuple(c.name for c in t.concerns) for t in plan_tasks(cfg)] == expected


def test_lens_subset_drops_empty_groups():
    cfg = parse_config("review:\n  focus: [security]")
    assert [t.name for t in plan_tasks(cfg)] == ["security"]


def test_a_standard_review_gives_tests_its_own_pass():
    cfg = parse_config("review:\n  focus: [logic, tests, security]")
    assert [t.name for t in plan_tasks(cfg)] == ["logic", "security", "tests"]


def test_a_rules_task_follows_the_lens_tasks_when_review_md_exists_and_carries_the_guidance():
    cfg = parse_config("review:\n  level: quick", guidance="Be kind.")
    tasks = plan_tasks(cfg)
    assert [t.name for t in tasks] == ["logic+security+concurrency+api_contract", "rules"]
    assert all("Be kind." in t.guidance for t in tasks)
    assert plan_tasks(parse_config(None))[0].guidance == ""


class NoDiff:
    def compare_diff(self, base, head):
        raise AssertionError("PR-Agent reads the PR itself")


def no_checkout(repo, sha, token):
    raise AssertionError("PR-Agent needs no checkout")


async def find(config, **kw):
    return await pr_agent_finder(make_pr(), config, (), NoDiff(), "tok", no_checkout, **kw)


@sync
async def test_find_collects_candidates_usage_and_coverage_from_each_pass(monkeypatch):
    monkeypatch.setattr("sift.finder.token_price_usd", lambda model, prompt, completion: 0.5)
    seen = []

    async def runner(argv, env):
        seen.append((argv, env))
        out = Path(argv[argv.index("--json-output") + 1])
        data = json.loads(json.dumps(SAMPLE))
        data["coverage"]["files_partially_reviewed"] = ["big.py"]
        out.write_text(json.dumps(data))
        return 0

    result = await find(parse_config(None), runner=runner, base_env={"PATH": "/bin"})
    assert len(seen) == 2
    argv = seen[0][0]
    assert argv[:3] == [sys.executable, "-m", "pr_agent.cli"] and argv[-1] == "review"
    assert argv.index("--json-output") < argv.index("review")
    assert len(result.candidates) == 4
    assert {c.lens for c in result.candidates} == {"logic+api_contract", "security+concurrency"}
    assert [(c.harness, c.model, c.prompt_tokens, c.completion_tokens, c.billing) for c in result.charges] == [
        ("pr-agent", DEFAULT_FINDER, 1200, 300, "api")
    ] * 2
    assert all(c.usd == 0.5 for c in result.charges)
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

    result = await find(parse_config(None), runner=runner, base_env={})
    assert result.failed_passes == 2 and result.candidates == ()


@sync
async def test_failed_chunks_count_as_a_failed_pass():
    async def runner(argv, env):
        data = json.loads(json.dumps(SAMPLE))
        data["coverage"]["failed_chunks"] = 1
        Path(argv[argv.index("--json-output") + 1]).write_text(json.dumps(data))
        return 0

    result = await find(parse_config("review:\n  level: quick"), runner=runner, base_env={})
    assert result.failed_passes == 1 and len(result.candidates) == 2


def test_pr_agent_cli_accepts_the_arguments_sift_passes():
    out = subprocess.run([sys.executable, "-m", "pr_agent.cli", "--help"], capture_output=True, text=True, timeout=120)
    assert "--json-output" in out.stdout + out.stderr and "--pr_url" in out.stdout + out.stderr


@sync
async def test_passes_that_write_a_review_count_as_completed():
    async def runner(argv, env):
        Path(argv[argv.index("--json-output") + 1]).write_text('{"review": {"key_issues_to_review": []}}')
        return 0

    result = await find(parse_config(None), runner=runner, base_env={})
    assert result.completed_passes == 2 and result.failed_passes == 0


def test_hidden_files_reach_pr_agent_as_exact_ignore_patterns():
    (first, *_) = plan_tasks(parse_config(None), ("src/a.py", "yarn.lock"))
    env = PrAgentHarness.for_config(parse_config(None), "tok", base_env={}).env(first)
    assert json.loads(env["IGNORE__REGEX"]) == [r"^src/a\.py$", r"^yarn\.lock$"]


def test_with_nothing_hidden_pr_agent_keeps_its_own_ignore_patterns():
    (first, *_) = plan_tasks(parse_config(None))
    assert "IGNORE__REGEX" not in PrAgentHarness.for_config(parse_config(None), "tok", base_env={}).env(first)


def test_pinned_pr_agent_drops_exactly_the_hidden_files(tmp_path):
    """The contract with PR-Agent itself: its settings loader parses the list and its file filter applies it."""
    hidden = ("src/a.py", "we ird/[x]+(1).py", "dir/ü.js")
    probe = (
        "import json, sys\n"
        "from types import SimpleNamespace\n"
        "from pr_agent.algo.file_filter import filter_ignored\n"
        "names = json.loads(sys.argv[1])\n"
        "kept = filter_ignored([SimpleNamespace(filename=n) for n in names])\n"
        "print(json.dumps([f.filename for f in kept]))\n"
    )
    names = [*hidden, "src/a.pyx", "src/aXpy", "x/src/a.py", "keep.py"]
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "IGNORE__REGEX": hidden_paths(hidden)}
    out = subprocess.run(
        [sys.executable, "-c", probe, json.dumps(names)], env=env, cwd=tmp_path, capture_output=True, text=True
    )
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout.strip().splitlines()[-1]) == ["src/a.pyx", "src/aXpy", "x/src/a.py", "keep.py"]


def test_an_agent_issue_may_list_related_locations_and_a_malformed_one_is_skipped():
    issue = {
        "relevant_file": "a.py",
        "start_line": 3,
        "end_line": 3,
        "issue_content": "x",
        "related": [
            {"relevant_file": "b.py", "start_line": 9, "end_line": 12},
            {"relevant_file": "../etc/passwd", "start_line": 1, "end_line": 1},
            {"relevant_file": "a.py", "start_line": 3, "end_line": 3},
            "junk",
            {"relevant_file": "c.py"},
        ],
    }
    assert candidate_from(issue, "logic").related == (Span("b.py", 9, 12),)
    assert candidate_from({**issue, "related": None}, "logic").related == ()
    assert candidate_from({k: v for k, v in issue.items() if k != "related"}, "logic").related == ()
