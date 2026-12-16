from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from conftest import make_candidate, make_file, make_pr, sync
from fake_github import FakeGitHub, backend_of, finder_returning, source_file, verifier_by_title

from benchmark.cases import select, to_case
from benchmark.model import Case, Issue, Outcome, RoleMap
from benchmark.runner import BenchGitHub, SpendCap, config_text, read_mappings, to_outcome, unpriced
from sift.approval import Mode
from sift.config import CONFIG_PATH, GUIDANCE_PATH, parse_config
from sift.run import Settings, Trigger, run

MAPPING = RoleMap("m", "anthropic/finder", "anthropic/verifier", "anthropic/summarizer")
CASE = Case("repo#7", "https://github.com/o/repo/pull/7", (Issue("repo#7/1", "t", "d", "app/db.py", 5, 5),))
PATCH = "@@ -1,60 +1,60 @@\n" + "\n".join(f"+do_thing_{n}()" for n in range(1, 61))


def test_the_mapping_becomes_a_config_sift_accepts():
    cfg = parse_config(config_text(MAPPING, 1.5))
    assert (cfg.roles.finder, cfg.roles.verifier, cfg.roles.summarizer) == (
        "anthropic/finder",
        "anthropic/verifier",
        "anthropic/summarizer",
    )
    assert cfg.budget.max_usd_per_review == 1.5


def test_the_bench_client_serves_the_mapping_config_hides_history_and_refuses_writes():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        return httpx.Response(200, json={"ok": True})

    gh = BenchGitHub("tok", "o/repo", "version: 1\n")
    gh._client._transport = httpx.MockTransport(handler)
    assert gh.file_text(CONFIG_PATH, "sha") == "version: 1\n"
    assert gh.file_text(GUIDANCE_PATH, "sha") is None
    assert gh.reviews(7) == [] and gh.review_comments(7) == [] and gh.review_threads(7) == []
    with pytest.raises(RuntimeError, match="never writes"):
        gh.create_check_run(head_sha="s", name="sift", conclusion="neutral", title="t", summary="s")
    assert seen == []


def test_a_dry_run_becomes_an_outcome_with_candidates_posted_findings_and_cost():
    gh = FakeGitHub(
        make_pr(),
        [make_file("app/db.py", PATCH)],
        texts={"app/db.py": source_file(), CONFIG_PATH: config_text(MAPPING, 2.0)},
    )
    candidates = [
        make_candidate("app/db.py", 5, title="major issue 5", body="w5 x5 y5"),
        make_candidate("app/db.py", 30, title="nit issue 30", body="w30 x30 y30"),
    ]
    settings = Settings(mode=Mode.OFF, bot_login="b[bot]", github_token="tok", dry_run=True)
    result = sync(run)(
        gh,
        Trigger(7, manual=True),
        settings,
        backend_of(lambda budget: verifier_by_title(budget=budget, usd=0.01), finder_returning(candidates)),
    )

    outcome = to_outcome(MAPPING, CASE, 12.34, result)

    assert gh.created == [] and gh.checks == []
    assert [c.verdict for c in outcome.candidates] == ["confirmed", "confirmed"]
    assert [(p.where.start, p.severity, p.inline) for p in outcome.posted] == [(5, "major", True), (30, "nit", False)]
    assert outcome.cost["verifier"].calls == 2 and outcome.usd == pytest.approx(0.04)  # with the summary and risk calls
    assert outcome.seconds == 12.3
    assert Outcome.from_json(outcome.to_json()) == outcome


def test_only_functional_bugs_become_known_issues():
    row = {
        "pr_url_to_review": "https://github.com/org/dify/pull/6",
        "issues": [
            {
                "title": "rule",
                "description": "d",
                "file_path": "a.py",
                "start_line": 1,
                "end_line": 1,
                "rule_name": "R",
            },
            {"title": "bug", "description": "d", "file_path": "a.py", "start_line": 3, "end_line": 4},
            {"title": "lost", "description": "d", "file_path": None, "start_line": None, "end_line": None},
        ],
    }
    case = to_case(row)
    assert case.id == "dify#6"
    assert [(i.id, i.title, i.path) for i in case.issues] == [("dify#6/1", "bug", "a.py"), ("dify#6/2", "lost", None)]


def test_selection_takes_the_smallest_prs_round_robin_and_a_smaller_total_is_a_prefix():
    def case(cid: str) -> Case:
        return Case(cid, f"https://github.com/o/{cid}", (Issue(f"{cid}/1", "t", "d", "a", 1, 1),))

    sizes = {"a#1": 50, "a#2": 10, "a#3": 30, "b#1": 900, "b#2": 20, "b#3": 25}
    pick = [case(c) for c in sizes]
    chosen = select(pick, lambda c: sizes[c.id], total=5, max_lines=400)
    assert [c.id for c in chosen] == ["a#2", "b#2", "a#3", "b#3", "a#1"]
    assert select(pick, lambda c: sizes[c.id], total=2, max_lines=400) == chosen[:2]


def test_the_spend_cap_refuses_a_review_that_could_pass_the_limit_and_frees_unused_reserve():
    cap = SpendCap(2.5)
    assert cap.reserve(1.0) and cap.reserve(1.0)
    assert not cap.reserve(1.0)
    cap.settle(1.0, 0.2)
    assert cap.reserve(1.0)
    assert (round(cap.spent_usd, 2), cap.reserved_usd, cap.refused) == (0.2, 2.0, 1)


def test_a_model_litellm_cannot_price_is_reported_before_anything_runs():
    assert unpriced({"anthropic/claude-sonnet-5-5", "nobody/no-such-model"}) == {"nobody/no-such-model"}


@sync
async def test_a_rerun_reviews_skipped_pairs_again_and_keeps_finished_ones(tmp_path, monkeypatch):
    import benchmark.runner as runner

    other = Case("repo#8", "https://github.com/o/repo/pull/8", ())

    def outcome(case: Case, skipped: str | None) -> Outcome:
        return Outcome(MAPPING.name, case.id, 1.0, None, skipped, (), {}, (), ())

    for case, skipped in [(CASE, "the review is estimated at $0.58, over the $0.50 budget"), (other, None)]:
        path = runner.outcome_path(tmp_path, MAPPING, case)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(outcome(case, skipped).to_json(), encoding="utf-8")
    reviewed = []

    async def review(mapping, case, token, budget_usd):
        reviewed.append(case.id)
        return outcome(case, None)

    monkeypatch.setattr(runner, "review", review)
    await runner.run_all([MAPPING], [CASE, other], tmp_path, "tok", 1.0, 1, SpendCap(5.0))
    assert reviewed == [CASE.id]
    saved = Outcome.from_json(runner.outcome_path(tmp_path, MAPPING, CASE).read_text(encoding="utf-8"))
    assert saved.skipped is None


def test_a_mapping_can_set_the_review_level():
    mapping = RoleMap("deep", "anthropic/a", "anthropic/b", "anthropic/c", review={"level": "deep"})
    assert parse_config(config_text(mapping, 1.0)).review.level == "deep"


def test_the_shipped_deep_mapping_is_a_single_deep_review():
    mappings, budget = read_mappings(Path("benchmark/mappings.yml"))
    deep = next(m for m in mappings if m.name == "pr-agent-deep")
    assert deep.orchestrate is None
    assert parse_config(config_text(deep, budget)).review.level == "deep"
