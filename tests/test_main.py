import json

import pytest
from conftest import make_record

from sift.__main__ import Ignored, format_dry_run, main, parse_event
from sift.approval import WouldNotApprove
from sift.render import CheckOutput, InlineComment, RenderedReview
from sift.run import RunResult, Trigger


@pytest.mark.parametrize("action", ["opened", "synchronize", "ready_for_review", "reopened"])
def test_pull_request_events_that_change_the_code_trigger_a_review(action):
    assert parse_event("pull_request", {"action": action, "pull_request": {"number": 12}}) == Trigger(12, manual=False)


@pytest.mark.parametrize("action", ["closed", "labeled", "edited", "converted_to_draft", None])
def test_other_pull_request_actions_are_ignored(action):
    assert isinstance(parse_event("pull_request", {"action": action, "pull_request": {"number": 1}}), Ignored)


def comment(body, *, action="created", on_pr=True, login="maint"):
    issue = {"number": 5, **({"pull_request": {}} if on_pr else {})}
    return {"action": action, "issue": issue, "comment": {"body": body, "user": {"login": login}}}


@pytest.mark.parametrize("body", ["/sift review", "  /sift review", "/sift review please", "/sift review\nthanks"])
def test_sift_review_comment_triggers_a_manual_run_by_its_author(body):
    assert parse_event("issue_comment", comment(body)) == Trigger(5, manual=True, actor="maint")


@pytest.mark.parametrize("payload", [
    comment("/sift reviewer"), comment("please /sift review"), comment("/sift"), comment("lgtm"),
    comment("/sift review", action="edited"), comment("/sift review", action="deleted"),
    comment("/sift review", on_pr=False),
])
def test_everything_else_is_ignored(payload):
    assert isinstance(parse_event("issue_comment", payload), Ignored)


def test_unhandled_event_names_are_ignored():
    assert isinstance(parse_event("push", {}), Ignored)


def test_dry_run_output_shows_the_review_inline_comments_decision_and_check():
    result = RunResult(
        make_record(),
        review=RenderedReview("the body", (InlineComment("a.py", 12, 10, "inline text"),)),
        event="COMMENT", action=WouldNotApprove(("too big",)), check=CheckOutput("failure", "1 finding(s)", "details"))
    text = format_dry_run(result)
    assert "event: COMMENT" in text and "the body" in text
    assert "a.py:10-12" in text and "inline text" in text
    assert "too big" in text and "failure" in text


def test_dry_run_output_for_a_skipped_pr_says_why():
    assert "Skipped: draft PR" in format_dry_run(RunResult(make_record(), skipped="draft PR"))


def test_missing_token_or_bad_url_exit_with_a_usage_error(capsys):
    assert main(["--pr-url", "https://github.com/o/r/pull/1"], env={}) == 2
    assert main(["--pr-url", "https://example.com/nope"], env={"GITHUB_TOKEN": "t"}) == 2
    assert main([], env={"GITHUB_TOKEN": "t"}) == 2
    assert "GITHUB_TOKEN" in capsys.readouterr().err


def test_an_ignored_actions_event_exits_zero_without_touching_github(tmp_path, capsys):
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"action": "closed", "pull_request": {"number": 1}}))
    env = {"GITHUB_TOKEN": "t", "GITHUB_EVENT_NAME": "pull_request", "GITHUB_EVENT_PATH": str(event),
           "GITHUB_REPOSITORY": "o/r"}
    assert main([], env=env) == 0
    assert "ignoring event" in capsys.readouterr().out
