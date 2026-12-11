"""The monthly cost cap end to end through `run`, with records seeded as artifacts in a fake GitHub."""

from __future__ import annotations

from datetime import UTC, datetime

from conftest import make_file, make_pr, make_record, sync
from fake_github import FakeGitHub, finder_returning, source_file, verifier_by_title

from sift.approval import Mode
from sift.github import GitHubError
from sift.run import Settings, Trigger, run

NOW = datetime(2026, 12, 11, 21, 0, tzinfo=UTC)
CAPPED = "budget:\n  monthly_usd: 10\n  max_usd_per_review: 1\n"


def world(config: str = CAPPED, pr=None) -> FakeGitHub:
    return FakeGitHub(pr or make_pr(), [make_file("app/db.py")],
                      texts={"app/db.py": source_file(), ".sift.yml": config})


def go(gh, *, trigger=None, dry_run=False, finder=None):
    async def exploding_finder(*args):
        raise AssertionError("finder must not run")

    return sync(run)(gh, trigger or Trigger(7, manual=False),
                     Settings(mode=Mode.OFF, bot_login="sift-app[bot]", github_token="tok", dry_run=dry_run),
                     model_factory=lambda budget: verifier_by_title(), find=finder or exploding_finder,
                     now=lambda: NOW)


def spent(gh, *costs: float, day: int = 5, month: int = 12) -> None:
    for cost in costs:
        gh.seed_record(make_record(total_usd=cost, finished_at=f"2026-{month:02d}-{day:02d}T10:00:00+00:00"))


def test_without_a_monthly_budget_sift_never_reads_the_records():
    gh = world(config="")
    gh.artifacts_error = GitHubError(403, "must not be called")
    result = go(gh, finder=finder_returning([]))
    assert not result.skipped and len(gh.created) == 1


def test_a_review_under_the_budget_goes_ahead():
    gh = world()
    spent(gh, 2.0, 3.0)
    result = go(gh, finder=finder_returning([]))
    assert not result.skipped and len(gh.created) == 1


def test_a_used_up_budget_skips_with_a_neutral_check_and_one_comment_per_month():
    gh = world()
    spent(gh, 6.0, 4.0)
    result = go(gh)
    assert gh.created == [] and "is used up" in result.skipped
    (check,) = gh.checks
    assert (check["conclusion"], check["title"]) == ("neutral", "Monthly budget reached")
    (comment,) = gh.issue_log
    assert "Sift skipped this review" in comment["body"] and "sift:budget month=2026-12" in comment["body"]
    assert result.record.outcome == "skipped" and result.record.total_usd == 0

    go(gh)
    assert len(gh.issue_log) == 1 and len(gh.checks) == 2


def test_a_review_that_would_go_over_is_stopped_before_any_model_runs():
    gh = world()
    spent(gh, 9.5)
    assert "would likely go over" in go(gh).skipped


def test_last_months_spend_does_not_count():
    gh = world()
    spent(gh, 50.0, day=28, month=11)
    assert not go(gh, finder=finder_returning([])).skipped


def test_a_slash_command_always_gets_its_own_answer():
    gh = world()
    gh.permissions["maint"] = "write"
    spent(gh, 10.0)
    go(gh)
    go(gh, trigger=Trigger(7, manual=True, actor="maint"))
    assert len(gh.issue_log) == 2


def test_spend_that_cannot_be_read_stops_the_review_and_asks_for_actions_read():
    gh = world()
    gh.artifacts_error = GitHubError(403, "Resource not accessible by integration")
    result = go(gh)
    assert result.skipped and "actions: read" in result.skipped
    assert gh.checks[0]["title"] == "Budget unknown" and "actions: read" in gh.issue_log[0]["body"]


def test_a_dry_run_says_why_and_posts_nothing():
    gh = world()
    spent(gh, 10.0)
    result = go(gh, dry_run=True)
    assert "is used up" in result.skipped and gh.checks == [] and gh.issue_log == []


def test_a_fork_pr_gets_no_comment_or_check():
    gh = world(pr=make_pr(head_repo="mallory/widgets"))
    spent(gh, 10.0)
    go(gh, trigger=Trigger(7, manual=True))
    assert gh.checks == [] and gh.issue_log == []
