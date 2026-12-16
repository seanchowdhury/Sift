from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime

from conftest import make_pr
from fake_github import FakeCalibrationGitHub
from fakes import FakeModel

from sift.__main__ import main
from sift.calibrate import Paths, calibrate, load_cache, load_records, save_cache, save_record
from sift.calibration import ADDRESSED_SYSTEM, CLASSIFY_SYSTEM, SAME_ISSUE_SYSTEM
from sift.learned import LEARN_SYSTEM, Suggestion, render_learned
from sift.llm import Budget
from sift.threads import RECHECK_SYSTEM

REVIEWED, HEAD = "a" * 40, "e" * 40
NOW = datetime(2026, 1, 10, 12, 0, tzinfo=UTC)

DIFF = """diff --git a/app/db.py b/app/db.py
--- a/app/db.py
+++ b/app/db.py
@@ -9,1 +9,1 @@
-query = raw
+query = escape(raw)
diff --git a/app/api.py b/app/api.py
--- a/app/api.py
+++ b/app/api.py
@@ -5,1 +5,2 @@
-return user.name
+if user is None: return ""
+return user.name
diff --git a/app/jobs.py b/app/jobs.py
--- a/app/jobs.py
+++ b/app/jobs.py
@@ -30,1 +30,1 @@
-for n in range(len(items) + 1):
+for n in range(len(items)):
"""


def inline(n, login, body, path, line, kind="User"):
    return {
        "id": n,
        "user": {"login": login, "type": kind},
        "body": body,
        "path": path,
        "original_line": line,
        "original_commit_id": REVIEWED,
        "created_at": "2026-01-02T00:00:00Z",
        "diff_hunk": "",
    }


def merged_pr(**overrides):
    return make_pr(title="Add the export", merged_at="2026-01-05T10:00:00Z", **overrides)


def github(*, commits=None, **overrides):
    return FakeCalibrationGitHub(
        overrides.pop("pr", merged_pr()),
        comments=[
            inline(
                1, "sift-app[bot]", "**Major** · SQL injection\n<!-- sift:fp=0123456789ab -->", "app/db.py", 9, "Bot"
            ),
            inline(2, "carol", "This crashes when user is None", "app/api.py", 5),
            inline(3, "carol", "Consider a docstring", "app/db.py", 1),
        ],
        reviews=[{"commit_id": REVIEWED, "user": {"login": "carol"}}],
        commits=commits or [{"sha": REVIEWED, "parents": [{}]}, {"sha": HEAD, "parents": [{}]}],
        diffs={(REVIEWED, HEAD): DIFF},
        texts={"app/db.py": "query = escape(raw)\n"},
        **overrides,
    )


def judge(model, system, user):
    if system == RECHECK_SYSTEM:
        return {"status": "fixed", "evidence": "query = escape(raw)", "reason": "escaped now"}
    if system == ADDRESSED_SYSTEM:
        return {"addressed": False, "reason": "unrelated"}
    if system == CLASSIFY_SYSTEM:
        return {"fixes": [{"change": 1, "issue": "the loop read one past the end"}]}
    if system == SAME_ISSUE_SYSTEM:
        return {"finding": None}
    if system == LEARN_SYSTEM:
        return {"rules": [], "quiet": []}
    raise AssertionError(f"unexpected prompt: {system[:40]}")


def run(gh, model, paths, numbers=(7,)):
    budget = Budget(2.0)
    return calibrate(
        gh, model, budget, model="judge-m", repository="acme/widgets", numbers=list(numbers), paths=paths, now=NOW
    )


def test_calibrating_a_merged_pr_scores_sift_and_names_what_it_missed(tmp_path):
    paths = Paths(tmp_path / ".sift")
    outcome = run(github(), FakeModel(judge), paths)

    (record,) = outcome.records
    assert [(f.title, f.outcome) for f in record.findings] == [("SQL injection", "acted")]
    assert [(m.source, m.path, m.issue) for m in record.misses] == [
        ("human:carol", "app/api.py", "This crashes when user is None"),
        ("author", "app/jobs.py", "the loop read one past the end"),
    ]
    assert record.others_acted == 1  # the docstring comment led to no change
    assert load_records(paths, "acme/widgets") == [record]
    history = [json.loads(line) for line in paths.history.read_text().splitlines()]
    assert history[0]["prs"] == [7] and history[0]["misses"] == 2
    assert "No suggestions yet" in paths.learned.read_text()


def test_calibrating_again_answers_from_the_cache(tmp_path):
    paths = Paths(tmp_path / ".sift")
    run(github(), FakeModel(judge), paths)
    again = FakeModel(judge)
    outcome = run(github(), again, paths)
    assert again.calls == [] and len(outcome.records) == 1


def test_a_base_branch_merge_after_review_leaves_out_the_authors_follow_ups(tmp_path):
    commits = [
        {"sha": REVIEWED, "parents": [{}]},
        {"sha": "m" * 40, "parents": [{}, {}]},
        {"sha": HEAD, "parents": [{}]},
    ]
    (record,) = run(github(commits=commits), FakeModel(judge), Paths(tmp_path)).records
    assert [m.source for m in record.misses] == ["human:carol"]
    assert "base branch was merged in" in record.notes[0]


def test_prs_sift_did_not_review_or_that_are_open_are_skipped(tmp_path):
    no_sift = github()
    no_sift.comments = no_sift.comments[1:]
    assert run(no_sift, FakeModel(judge), Paths(tmp_path)).skipped[0].reason == "Sift left no inline findings on it"
    open_pr = github(pr=make_pr())
    assert run(open_pr, FakeModel(judge), Paths(tmp_path)).skipped[0].reason == "it is not merged"


def test_a_judge_that_fails_leaves_outcomes_unclear_and_says_so(tmp_path):
    (record,) = run(github(), FakeModel(lambda *_: RuntimeError("down")), Paths(tmp_path)).records
    assert record.findings[0].outcome == "acted"  # the change on the finding's lines still counts
    assert any("judge call(s) gave no answer" in note for note in record.notes)


def test_report_and_apply_need_no_token(tmp_path, capsys):
    paths = Paths(tmp_path / ".sift")
    run(github(), FakeModel(judge), paths)
    env = {"HOME": str(tmp_path)}
    assert main(["calibrate", "--report", "--repo", "acme/widgets"], env, token_lookup=lambda: None) == 0
    assert "| 2026-W02 | 1 | 1 | 1 |" in capsys.readouterr().out

    rule = Suggestion("1" * 12, "rule", "Null checks", "Handlers check for None.", ("acme/widgets#7 (app/api.py)",))
    quiet = Suggestion("2" * 12, "quiet", "", "Docstring requests.", ())
    paths.learned.write_text(render_learned([rule, quiet], made_on="2026-01-10", prs=2))
    answers = iter(["y", "n"])
    assert main(["calibrate", "--apply"], env, token_lookup=lambda: None, ask=lambda _: next(answers)) == 0
    assert paths.review.read_text() == "## Null checks\nHandlers check for None.\n"
    assert "sift:suggestion" not in paths.learned.read_text()
    decisions = [json.loads(line)["decision"] for line in paths.decisions.read_text().splitlines()]
    assert decisions == ["accepted", "rejected"]


def test_calibrate_needs_a_repo_and_prs(tmp_path, capsys):
    assert main(["calibrate"], {"HOME": str(tmp_path), "GITHUB_TOKEN": "t"}) == 2
    assert "needs --repo" in capsys.readouterr().err


def test_a_judge_that_fails_on_suggestions_keeps_the_ones_already_pending(tmp_path):
    paths = Paths(tmp_path / ".sift")
    run(github(), FakeModel(judge), paths)
    pending = render_learned([Suggestion("1" * 12, "quiet", "", "Naming.", ())], made_on="2026-01-01", prs=1)
    paths.learned.write_text(pending)

    def no_suggestions(model, system, user):
        return RuntimeError("down") if system == LEARN_SYSTEM else judge(model, system, user)

    outcome = run(github(pr=merged_pr(number=8)), FakeModel(no_suggestions), paths, (8,))
    assert outcome.learn_failed and paths.learned.read_text() == pending


def test_a_same_issue_judge_that_fails_records_no_miss(tmp_path):
    gh = github()
    gh.comments.append(inline(4, "carol", "Close the cursor", "app/db.py", 9))  # same file as Sift's finding

    def no_same_issue(model, system, user):
        return RuntimeError("timeout") if system == SAME_ISSUE_SYSTEM else judge(model, system, user)

    gh.comments[0]["original_line"] = 30  # move Sift's finding off the changed lines, so only the judge can match
    gh.texts["app/db.py"] = "query = escape(raw)\n"
    (record,) = run(gh, FakeModel(no_same_issue), Paths(tmp_path)).records
    assert "app/db.py" not in [m.path for m in record.misses]


def test_apply_drops_each_decided_suggestion_before_the_next_prompt(tmp_path):
    paths = Paths(tmp_path / ".sift")
    paths.home.mkdir(parents=True)
    first = Suggestion("1" * 12, "rule", "Null checks", "Check.", ())
    second = Suggestion("2" * 12, "quiet", "", "Naming.", ())
    paths.learned.write_text(render_learned([first, second], made_on="2026-01-10", prs=2))

    def ask(prompt):
        if paths.review.exists():  # the first answer was saved; quit at the second prompt
            raise KeyboardInterrupt
        return "y"

    try:
        main(["calibrate", "--apply"], {"HOME": str(tmp_path)}, token_lookup=lambda: None, ask=ask)
    except KeyboardInterrupt:
        pass
    assert "Null checks" not in paths.learned.read_text() and "Naming." in paths.learned.read_text()


def test_saving_the_cache_keeps_answers_another_run_saved_meanwhile(tmp_path):
    paths = Paths(tmp_path)
    save_cache(paths, {"theirs": {"a": 1}})
    save_cache(paths, {"mine": {"b": 2}})
    assert load_cache(paths) == {"theirs": {"a": 1}, "mine": {"b": 2}}


def test_a_replay_scores_its_own_findings_from_the_commit_it_reviewed(tmp_path):
    from sift.calibrate import Judge, Replayed, calibrate_pr
    from sift.calibration import Comment
    from sift.domain import Severity

    replayed = Replayed(
        REVIEWED,
        (
            Comment(
                id=-1,
                author="sift",
                source="sift",
                path="app/jobs.py",
                line=30,
                commit=REVIEWED,
                created_at="2026-01-01T00:00:00Z",
                text="**Major** · Off by one",
                diff_hunk="",
                fingerprint="feedfacecafe",
                severity=Severity.MAJOR,
            ),
        ),
        usd=0.5,
    )
    gh = github()
    gh.texts["app/jobs.py"] = "for n in range(len(items)):\n"

    def answers(model, system, user):
        if system == RECHECK_SYSTEM:
            return {"status": "fixed", "evidence": "for n in range(len(items)):", "reason": "bound fixed"}
        return judge(model, system, user)

    record = asyncio.run(
        calibrate_pr(
            gh, Judge(FakeModel(answers), "m"), "acme/widgets", 7, now="t", spent=lambda: 0.0, replayed=replayed
        )
    )
    assert record.mode == "replay" and record.usd == 0.5
    assert [(f.title, f.outcome) for f in record.findings] == [("Off by one", "acted")]  # the live Sift finding is gone
    # the jobs.py fix is the replay's catch; the db.py fix the live review prompted is the live review's catch
    assert [(m.source, m.path) for m in record.misses] == [
        ("bot:sift-app[bot]", "app/db.py"),
        ("human:carol", "app/api.py"),
    ]
    save_record(Paths(tmp_path), record)
    assert (tmp_path / "calibration" / "acme" / "widgets" / "7.replay.json").exists()


def test_replay_needs_a_coding_agent(tmp_path, capsys):
    code = main(
        ["calibrate", "--repo", "acme/widgets", "--pr", "7", "--replay"], {"HOME": str(tmp_path), "GITHUB_TOKEN": "t"}
    )
    assert code == 2 and "--replay needs --agent" in capsys.readouterr().err
