"""The benchmark's orchestrated mappings and report, with fakes. Nothing here runs a model or calls GitHub."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import make_candidate, make_file, make_pr, sync
from fake_github import BOT, FakeGitHub, source_file, verifier_by_title
from test_bench_score import CASES, judge_by_title, judged_set

import benchmark.runner as runner
from benchmark.model import CandidateOut, Case, Issue, Location, Outcome, PostedOut, RoleCost
from benchmark.runner import (
    BenchGitHub,
    SpendCap,
    agents_needed,
    config_text,
    read_mappings,
    review_budget,
    to_outcome,
)
from benchmark.score import JudgmentCache, judge_outcomes, render_report, score_all
from sift.approval import Mode
from sift.backend import Backend
from sift.config import parse_config
from sift.github import GitHub
from sift.harness import FinderResult
from sift.run import Settings, Trigger, run

ROOT = Path(__file__).resolve().parent.parent
FOUR = ["pr-agent-deep", "claude-code-only", "codex-only", "pr-agent+claude-code"]
PATCH = "@@ -1,60 +1,60 @@\n" + "\n".join(f"+do_thing_{n}()" for n in range(1, 61))


def mappings():
    found, budget = read_mappings(ROOT / "benchmark" / "mappings.yml")
    return {m.name: m for m in found}, budget


def test_the_four_new_mappings_share_the_sonnet_opus_verifier_and_summarizer():
    by_name, _ = mappings()
    base = by_name["sonnet-opus"]
    for name in FOUR:
        m = by_name[name]
        assert (m.verifier, m.summarizer) == (base.verifier, base.summarizer)
        assert (m.orchestrate is None) == (name == "pr-agent-deep")
    assert [a["harness"] for a in by_name["pr-agent+claude-code"].orchestrate["agents"]] == ["pr-agent", "claude-code"]
    assert [a["harness"] for a in by_name["codex-only"].orchestrate["agents"]] == ["codex"]
    assert by_name["sonnet-opus"].orchestrate is None


def test_a_mapping_with_an_orchestrate_block_becomes_a_config_sift_accepts_with_a_three_dollar_cap():
    by_name, budget = mappings()
    cfg = parse_config(config_text(by_name["pr-agent+claude-code"], budget))
    assert [a.harness for a in cfg.orchestrate.agents] == ["pr-agent", "claude-code"]
    assert review_budget(by_name["pr-agent+claude-code"], budget) == 3.0
    assert review_budget(by_name["sonnet-opus"], budget) == budget
    assert "orchestrate" not in config_text(by_name["sonnet-opus"], budget)


def test_only_the_agent_clis_the_chosen_mappings_use_are_listed():
    by_name, _ = mappings()
    assert agents_needed([by_name[n] for n in ["pr-agent-deep", "sonnet-opus"]]) == []
    assert agents_needed([by_name[n] for n in FOUR]) == ["claude-code", "codex"]
    assert agents_needed([by_name["claude-code-only"]]) == ["claude-code"]


def test_every_case_of_an_orchestrated_mapping_is_labeled_and_others_are_not(monkeypatch):
    monkeypatch.setattr(GitHub, "pull_request", lambda self, number: make_pr(labels=("bug",)))
    assert BenchGitHub("t", "o/r", "", "sift:multi-agent").pull_request(7).labels == ("bug", "sift:multi-agent")
    assert BenchGitHub("t", "o/r", "", None).pull_request(7).labels == ("bug",)


@sync
async def test_an_orchestrated_review_reserves_its_own_cap_not_the_per_review_budget(tmp_path, monkeypatch):
    by_name, budget = mappings()
    reserved = []

    class Spy(SpendCap):
        def reserve(self, usd):
            reserved.append(usd)
            return super().reserve(usd)

    async def review(mapping, case, token, budget_usd):
        return Outcome(mapping.name, case.id, 1.0, None, None, (), {}, (), ())

    monkeypatch.setattr(runner, "review", review)
    case = Case("o/r#1", "https://github.com/o/r/pull/1", ())
    await runner.run_all(
        [by_name["claude-code-only"], by_name["sonnet-opus"]], [case], tmp_path, "t", budget, 1, Spy(99)
    )
    assert sorted(reserved) == [budget, 3.0]


def test_the_benchmark_run_the_owner_plans_starts_with_fakes_and_stays_under_the_cap(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    started = []

    async def review(mapping, case, token, budget_usd):
        started.append((mapping.name, case.id))
        cost = {"finder": RoleCost("m", 1, 10, 5, 0.5), "verifier": RoleCost("m", 1, 10, 5, 0.1)}
        return Outcome(mapping.name, case.id, 1.0, None, None, (), cost, (), ())

    monkeypatch.setattr(runner, "review", review)
    code = runner.main(
        [
            "--cases", str(ROOT / "benchmark" / "cases.jsonl"),
            "--mappings", str(ROOT / "benchmark" / "mappings.yml"),
            "--output", str(tmp_path),
            "--limit", "16",
            *[a for name in FOUR for a in ("--only", name)],
            "--max-usd", "45",
        ]
    )  # fmt: skip
    assert code == 0 and len(started) == 64 and {m for m, _ in started} == set(FOUR)
    assert "review spend this run: $38.40 of $45.00" in capsys.readouterr().out
    assert len(list(tmp_path.glob("*/*.json"))) == 64


def test_list_agents_prints_what_the_workflow_installs_and_runs_nothing(capsys):
    code = runner.main(
        ["--mappings", str(ROOT / "benchmark" / "mappings.yml"), "--only", "codex-only", "--list-agents"]
    )
    assert code == 0 and capsys.readouterr().out.split() == ["codex"]


def test_running_without_the_required_arguments_is_a_usage_error():
    with pytest.raises(SystemExit):
        runner.main(["--mappings", str(ROOT / "benchmark" / "mappings.yml")])


@sync
async def test_a_dry_run_outcome_keeps_who_found_each_candidate_and_how_many_were_merged():
    gh = FakeGitHub(
        make_pr(labels=("sift:multi-agent",)),
        [make_file("app/db.py", PATCH)],
        texts={"app/db.py": source_file(), ".sift.yml": ""},
    )
    twin = [
        make_candidate("app/db.py", 5, title="major one", body="Wording5 word5 term5 extra5"),
        make_candidate("app/db.py", 6, title="major one", body="Wording5 word5 term5 extra5"),
    ]
    twin = [replace(twin[0], found_by=("pr-agent/logic",)), replace(twin[1], found_by=("claude-code/logic",))]

    async def orchestrator(pr, cfg, plan, source, token, limit):
        return FinderResult(candidates=tuple(twin))

    async def single(*args):
        raise AssertionError("labeled")

    backend = Backend("t", lambda b: verifier_by_title(budget=b), single, "api", orchestrator)
    result = await run(gh, Trigger(7, manual=True), Settings(Mode.OFF, BOT, "tok", dry_run=True), backend)
    by_name, _ = mappings()
    outcome = to_outcome(by_name["pr-agent+claude-code"], Case("r#1", "u", ()), 1.0, result)

    assert outcome.merged == 1
    (candidate,) = outcome.candidates
    assert set(candidate.found_by) == {"pr-agent/logic", "claude-code/logic"}
    assert set(outcome.posted[0].found_by) == {"pr-agent/logic", "claude-code/logic"}
    assert Outcome.from_json(outcome.to_json()) == outcome


def test_an_old_outcome_file_without_the_new_fields_still_loads():
    old = Outcome("m", "c", 1.0, None, None, (), {}, (), ()).to_json()
    data = json.loads(old)
    del data["merged"]
    assert Outcome.from_json(json.dumps(data)).merged == 0


def judged_orchestration():
    case = Case(
        "r#1",
        "u",
        (
            Issue("a", "t", "d", "x.py", 1, 1),
            Issue("b", "t", "d", "y.py", 1, 1),
            Issue("c", "t", "d", None, None, None),
        ),
    )

    def cand(path, title, found_by, verdict="confirmed"):
        return CandidateOut(Location(path, 1, 1), title, "b", verdict, tuple(found_by))

    def post(path, title, found_by):
        return PostedOut(Location(path, 1, 1), title, "b", "major", True, tuple(found_by))

    cost = {"finder": RoleCost("m", 1, 0, 0, 1.0), "verifier": RoleCost("m", 1, 0, 0, 0.5)}
    outcome = Outcome(
        "deep", case.id, 1.0, None, None, (), cost,
        (
            cand("x.py", "one", ["pr-agent/logic", "claude-code/logic"]),
            cand("y.py", "two", ["claude-code/logic"]),
            cand("y.py", "three", ["codex/logic"], "refuted"),
            cand("z.py", "four", ["pr-agent/logic"]),
        ),
        (
            post("x.py", "one", ["pr-agent/logic", "claude-code/logic"]),
            post("y.py", "two", ["claude-code/logic"]),
            post("z.py", "four", ["pr-agent/logic", "codex/logic"]),
        ),
        merged=2,
    )  # fmt: skip
    model = judge_by_title({"one": "a", "two": "b", "three": "b"})
    return case, asyncio.run(judge_outcomes(model, "j", JudgmentCache(None), {case.id: case}, [outcome]))


def test_the_report_gives_unique_recall_agreed_precision_merge_savings_and_cost_per_bug():
    case, judged = judged_orchestration()
    (score,) = score_all(judged, {case.id: case})

    assert score.orchestrated and score.merged == 2
    assert score.unique_by_harness == {"claude-code": 1}  # issue b: only claude-code's confirmed candidate
    assert (score.agreed_posted, score.agreed_matched) == (2, 1)
    assert score.bugs_found == 2 and score.usd_per_bug == pytest.approx(0.75)

    report = render_report(judged, {case.id: case})
    assert "## Orchestration" in report
    assert "| deep | $0.75 | claude-code 1 | 2 | 50% | 2 |" in report


def test_a_report_with_no_orchestrated_mapping_has_no_orchestration_section():
    assert "## Orchestration" not in render_report(judged_set(), CASES)
