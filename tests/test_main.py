import json

import pytest
from conftest import make_record

from sift.__main__ import Ignored, format_dry_run, main, parse_event
from sift.approval import WouldNotApprove
from sift.render import CheckOutput, InlineComment, RenderedReview
from sift.run import RunResult, Trigger
from sift.usage import RunRecord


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


@pytest.mark.parametrize(
    "payload",
    [
        comment("/sift reviewer"),
        comment("please /sift review"),
        comment("/sift"),
        comment("lgtm"),
        comment("/sift review", action="edited"),
        comment("/sift review", action="deleted"),
        comment("/sift review", on_pr=False),
    ],
)
def test_everything_else_is_ignored(payload):
    assert isinstance(parse_event("issue_comment", payload), Ignored)


def test_unhandled_event_names_are_ignored():
    assert isinstance(parse_event("push", {}), Ignored)


def test_dry_run_output_shows_the_review_inline_comments_decision_and_check():
    result = RunResult(
        make_record(),
        review=RenderedReview("the body", (InlineComment("a.py", 12, 10, "inline text"),)),
        event="COMMENT",
        action=WouldNotApprove(("too big",)),
        check=CheckOutput("failure", "1 finding(s)", "details"),
    )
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
    env = {
        "GITHUB_TOKEN": "t",
        "GITHUB_EVENT_NAME": "pull_request",
        "GITHUB_EVENT_PATH": str(event),
        "GITHUB_REPOSITORY": "o/r",
    }
    assert main([], env=env) == 0
    assert "ignoring event" in capsys.readouterr().out


def actions_env(tmp_path, **extra):
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"action": "opened", "pull_request": {"number": 7}}))
    return {
        "GITHUB_TOKEN": "t",
        "GITHUB_EVENT_NAME": "pull_request",
        "GITHUB_EVENT_PATH": str(event),
        "GITHUB_REPOSITORY": "acme/widgets",
        **extra,
    }


def stub_run(monkeypatch, outcome):
    async def fake_run(gh, trigger, settings, **kwargs):
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr("sift.__main__.run", fake_run)
    monkeypatch.setattr("sift.__main__.GitHub", lambda token, repository: None)


def test_a_run_writes_its_record_and_appends_the_summary(tmp_path, monkeypatch, capsys):
    record = make_record(pr_number=7)
    stub_run(
        monkeypatch,
        RunResult(record, review=RenderedReview("b", ()), event="COMMENT", check=CheckOutput("success", "ok", "fine")),
    )
    summary = tmp_path / "summary.md"
    summary.write_text("earlier step\n")
    target = tmp_path / "out" / "record.json"

    code = main([], env=actions_env(tmp_path, SIFT_RECORD_PATH=str(target), GITHUB_STEP_SUMMARY=str(summary)))

    assert code == 0 and RunRecord.from_json(target.read_text()) == record
    assert summary.read_text().startswith("earlier step\n### Sift run: acme/widgets#7")
    assert str(target) in capsys.readouterr().out


def test_the_record_goes_to_runner_temp_then_to_the_working_directory(tmp_path, monkeypatch):
    stub_run(monkeypatch, RunResult(make_record(), skipped="draft PR"))
    runner_temp = tmp_path / "runner"
    runner_temp.mkdir()
    main([], env=actions_env(tmp_path, RUNNER_TEMP=str(runner_temp)))
    assert (runner_temp / "sift-run.json").exists()

    monkeypatch.chdir(tmp_path)
    main([], env=actions_env(tmp_path))
    assert (tmp_path / "sift-run.json").exists()


def test_a_dry_run_writes_the_record_and_says_where(tmp_path, monkeypatch, capsys):
    stub_run(monkeypatch, RunResult(make_record(dry_run=True), skipped="draft PR"))
    target = tmp_path / "dry.json"
    assert (
        main(
            ["--pr-url", "https://github.com/acme/widgets/pull/7", "--dry-run"],
            env={"GITHUB_TOKEN": "t", "SIFT_RECORD_PATH": str(target)},
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "Skipped: draft PR" in out and f"wrote the run record to {target}" in out
    assert RunRecord.from_json(target.read_text()).dry_run


def test_a_crash_writes_an_error_record_and_still_raises(tmp_path, monkeypatch):
    stub_run(monkeypatch, ConnectionError("github is down"))
    target = tmp_path / "record.json"
    summary = tmp_path / "summary.md"
    with pytest.raises(ConnectionError, match="github is down"):
        main(
            [],
            env=actions_env(
                tmp_path, SIFT_RECORD_PATH=str(target), GITHUB_STEP_SUMMARY=str(summary), SIFT_APPROVALS="on"
            ),
        )
    record = RunRecord.from_json(target.read_text())
    assert (record.outcome, record.skip_reason, record.repository, record.pr_number) == (
        "error",
        "ConnectionError",
        "acme/widgets",
        7,
    )
    assert (record.trigger, record.approval_mode, record.total_usd) == ("pull_request", "on", 0)
    assert "**error**" in summary.read_text()


def test_an_ignored_event_leaves_no_record(tmp_path):
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"action": "closed", "pull_request": {"number": 1}}))
    target = tmp_path / "record.json"
    env = {
        "GITHUB_TOKEN": "t",
        "GITHUB_EVENT_NAME": "pull_request",
        "GITHUB_EVENT_PATH": str(event),
        "GITHUB_REPOSITORY": "o/r",
        "SIFT_RECORD_PATH": str(target),
    }
    assert main([], env=env) == 0 and not target.exists()


@pytest.mark.parametrize(
    "body, usd",
    [
        ("/sift review --budget 4", 4.0),
        ("/sift review --budget $2.50", 2.5),
        ("/sift review --budget=3", 3.0),
        ("/sift review\nplease use --budget 9 next time", None),
    ],
)
def test_a_budget_on_the_command_line_of_the_comment_is_read(body, usd):
    assert parse_event("issue_comment", comment(body)) == Trigger(5, manual=True, actor="maint", budget_usd=usd)


@pytest.mark.parametrize("body", ["/sift review --budget", "/sift review --budget lots", "/sift review --budget 0"])
def test_a_budget_that_is_not_a_positive_amount_is_ignored(body):
    assert isinstance(parse_event("issue_comment", comment(body)), Ignored)
