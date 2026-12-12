from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fakes import FakeModel

from benchmark.model import CandidateOut, Case, Issue, Location, Outcome, PostedOut, RoleCost
from benchmark.score import (
    Finding,
    Judged,
    JudgmentCache,
    judge_finding,
    judge_outcomes,
    main,
    render_report,
    score_all,
)
from sift.llm import Budget

A = Issue("a", "Off by one", "The loop skips the last item.", "app/loop.py", 10, 12)
B = Issue("b", "SQL injection", "The query is built from input.", "app/db.py", 40, 44)
CASE = Case("r#1", "https://example.test/r/pull/1", (A, B))
CASES = {CASE.id: CASE}


def finding(path: str = "app/loop.py", title: str = "Loop skips an item") -> Finding:
    return Finding(path, 10, 11, title, "body")


def posted(path: str, title: str, *, inline: bool = True) -> PostedOut:
    return PostedOut(Location(path, 1, 2), title, "body", "major", inline)


def candidate(path: str, title: str) -> CandidateOut:
    return CandidateOut(Location(path, 1, 2), title, "body", "confirmed")


def outcome(
    mapping: str,
    *,
    seconds: float = 10.0,
    usd: float = 0.0,
    error: str | None = None,
    skipped: str | None = None,
    incomplete: tuple[str, ...] = (),
    posted_: tuple[PostedOut, ...] = (),
    candidates: tuple[CandidateOut, ...] = (),
) -> Outcome:
    cost = {"finder": RoleCost("m", 1, 0, 0, usd * 0.75), "verifier": RoleCost("m", 1, 0, 0, usd * 0.25)}
    return Outcome(mapping, CASE.id, seconds, error, skipped, incomplete, cost, candidates, posted_)


def judge_by_title(titles: dict[str, str | None]) -> FakeModel:
    def answer(model: str, system: str, user: str) -> dict:
        for title, issue in titles.items():
            if f"title: {title}\n  body" in user:
                return {"issue": issue, "reason": "r"}
        return {"issue": None, "reason": "no"}

    return FakeModel(answer)


def test_a_finding_in_a_file_with_no_known_issue_never_reaches_the_judge():
    judge = FakeModel(lambda *_: {"issue": "a", "reason": "r"})
    cache = JudgmentCache(None)
    assert asyncio.run(judge_finding(judge, "j/m", cache, CASE, finding("other/file.py"))) is None
    assert judge.calls == []


def test_an_issue_without_a_recorded_location_can_match_a_finding_in_any_file():
    lost = Issue("c", "Lost update", "Two writers race.", None, None, None)
    case = Case("r#2", "u", (A, lost))
    judge = FakeModel(lambda *_: {"issue": "c", "reason": "r"})
    assert asyncio.run(judge_finding(judge, "j/m", JudgmentCache(None), case, finding("other/file.py"))) == "c"
    assert "location not recorded" in judge.calls[0][2]


def test_the_judge_names_the_issue_a_finding_describes():
    judge = FakeModel(lambda *_: {"issue": "a", "reason": "r"})
    assert asyncio.run(judge_finding(judge, "j/m", JudgmentCache(None), CASE, finding())) == "a"
    model, _, user = judge.calls[0]
    assert model == "j/m" and "Off by one" in user and "Loop skips an item" in user


def test_an_id_outside_the_case_counts_as_no_match():
    judge = FakeModel(lambda *_: {"issue": "zzz", "reason": "r"})
    assert asyncio.run(judge_finding(judge, "j/m", JudgmentCache(None), CASE, finding())) is None


def test_a_repeated_finding_is_answered_from_the_cache_even_in_a_new_run(tmp_path: Path):
    path = tmp_path / "cache.json"
    first = FakeModel(lambda *_: {"issue": "a", "reason": "r"})
    cache = JudgmentCache(path)
    asyncio.run(judge_finding(first, "j/m", cache, CASE, finding()))
    cache.save()

    second = FakeModel(lambda *_: {"issue": None, "reason": "r"})
    assert asyncio.run(judge_finding(second, "j/m", JudgmentCache(path), CASE, finding())) == "a"
    assert second.calls == []


def test_a_different_judge_model_does_not_reuse_the_cache():
    cache = JudgmentCache(None)
    judge = FakeModel(lambda *_: {"issue": "a", "reason": "r"})
    asyncio.run(judge_finding(judge, "j/one", cache, CASE, finding()))
    asyncio.run(judge_finding(judge, "j/two", cache, CASE, finding()))
    assert len(judge.calls) == 2


def judged_set():
    outcomes = [
        outcome(
            "good",
            seconds=10,
            usd=1.0,
            posted_=(
                posted("app/loop.py", "loop", inline=True),
                posted("app/db.py", "sql", inline=False),
                posted("app/misc.py", "noise"),
            ),
            candidates=(candidate("app/loop.py", "loop"), candidate("app/db.py", "sql")),
        ),
        outcome(
            "weak",
            seconds=30,
            usd=0.5,
            posted_=(posted("app/loop.py", "loop"),),
            candidates=(candidate("app/loop.py", "loop"), candidate("app/db.py", "sql")),
        ),
        outcome("weak", seconds=50, error="boom"),
    ]
    judge = judge_by_title({"loop": "a", "sql": "b"})
    return asyncio.run(judge_outcomes(judge, "j/m", JudgmentCache(None), CASES, outcomes))


def scores():
    return {s.mapping: s for s in score_all(judged_set(), CASES)}


def test_recall_counts_issues_found_by_posted_findings_inline_or_in_the_summary():
    good = scores()["good"]
    assert good.recall == 1.0
    assert good.inline_recall == 0.5


def test_an_errored_review_counts_its_issues_as_missed():
    weak = scores()["weak"]
    assert weak.known == 4 and weak.recall == 0.25 and weak.errors == 1


def test_candidate_recall_shows_what_the_verifier_dropped():
    weak = scores()["weak"]
    assert weak.candidate_recall == 0.5 and weak.recall == 0.25
    assert scores()["good"].candidate_recall == 1.0


def test_precision_and_unmatched_per_pr():
    good = scores()["good"]
    assert good.posted == 3 and good.matched_posted == 2
    assert round(good.precision, 3) == 0.667
    assert good.unmatched_per_pr == 1.0 and good.unmatched_inline_per_pr == 1.0
    assert scores()["weak"].unmatched_per_pr == 0.0


def test_precision_is_undefined_when_nothing_was_posted():
    only_error = asyncio.run(
        judge_outcomes(judge_by_title({}), "j/m", JudgmentCache(None), CASES, [outcome("quiet", error="boom")])
    )
    assert score_all(only_error, CASES)[0].precision is None


def test_cost_and_latency():
    weak = scores()["weak"]
    assert weak.usd == 0.5 and weak.usd_per_pr == 0.25
    assert weak.usd_by_role == {"finder": 0.375, "verifier": 0.125}
    assert weak.median_seconds == 40 and weak.p90_seconds == 50


def test_error_skip_and_incomplete_reviews_are_counted():
    outcomes = [
        outcome("m", error="boom"),
        outcome("m", skipped="too big"),
        outcome("m", incomplete=("file x",)),
        outcome("m"),
    ]
    judged = asyncio.run(judge_outcomes(judge_by_title({}), "j/m", JudgmentCache(None), CASES, outcomes))
    s = score_all(judged, CASES)[0]
    assert (s.errors, s.skipped, s.incomplete) == (1, 1, 1)


def test_the_report_has_one_summary_row_per_mapping_and_lists_problems_and_cases():
    report = render_report(judged_set(), CASES)
    summary = report.split("## By stage")[0]
    assert [
        line.split("|")[1].strip()
        for line in summary.splitlines()
        if line.startswith("| good") or line.startswith("| weak")
    ] == ["good", "weak"]
    assert "weak on r#1: error, boom" in report
    assert "### r#1" in report and "not proof of a false positive" in report


def test_the_cli_scores_a_results_directory_and_reports_judge_spend(tmp_path: Path, capsys):
    cases = tmp_path / "cases.jsonl"
    cases.write_text(json.dumps({"id": CASE.id, "pr_url": CASE.pr_url, "issues": [vars(A), vars(B)]}) + "\n")
    results = tmp_path / "results"
    results.mkdir()
    (results / "good.json").write_text(outcome("good", posted_=(posted("app/loop.py", "loop"),)).to_json())
    out = tmp_path / "report.md"

    def client(budget: Budget) -> FakeModel:
        return FakeModel(lambda *_: {"issue": "a", "reason": "r"}, budget=budget, usd=0.01)

    assert (
        main(
            [
                "--cases",
                str(cases),
                "--results",
                str(results),
                "--cache",
                str(tmp_path / "c.json"),
                "--output",
                str(out),
            ],
            make_client=client,
        )
        == 0
    )
    assert "| good |" in out.read_text()
    assert "judge spend: $0.0100" in capsys.readouterr().out


def test_a_judge_reply_without_json_is_asked_again():
    replies = iter([ValueError("the model reply had no JSON object"), {"issue": "a", "reason": "r"}])
    judge = FakeModel(lambda *_: next(replies))
    assert asyncio.run(judge_finding(judge, "j/m", JudgmentCache(None), CASE, finding())) == "a"
    assert len(judge.calls) == 2


def test_stage_metrics_split_the_verifier_verdicts_by_whether_the_candidate_was_a_known_issue():
    cands = (
        CandidateOut(Location("app/loop.py", 1, 2), "hit kept", "b", "confirmed"),
        CandidateOut(Location("app/loop.py", 1, 2), "hit dropped", "b", "unsure"),
        CandidateOut(Location("app/db.py", 1, 2), "noise kept", "b", "confirmed"),
        CandidateOut(Location("app/db.py", 1, 2), "noise dropped", "b", "refuted"),
        CandidateOut(Location("app/db.py", 1, 2), "no answer", "b", "error"),
    )
    judged = Judged(outcome("m", candidates=cands), (), ("a", "a", None, None, None))
    (s,) = score_all([judged], CASES)
    assert (s.candidates_per_pr, s.candidate_hit_rate) == (5.0, 0.4)
    assert (s.kept_matched, s.rejected_unmatched, s.no_answer) == (0.5, 0.5, 0.2)
