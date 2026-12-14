import json
from contextlib import contextmanager

import pytest
from conftest import make_file, make_pr, make_record
from fake_github import FakeGitHub, source_file, verifier_by_title

from sift.__main__ import Ignored, format_dry_run, main, parse_event
from sift.agents import Completed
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
    assert main(["review", "https://github.com/o/r/pull/1"], env={}, token_lookup=lambda: None) == 2
    assert main(["review", "https://example.com/nope"], env={"GITHUB_TOKEN": "t"}) == 2
    assert main([], env={"GITHUB_TOKEN": "t"}) == 2
    assert "GITHUB_TOKEN" in capsys.readouterr().err


def test_actions_mode_never_falls_back_to_the_gh_login(capsys):
    assert main([], env={}, token_lookup=lambda: "gho_local") == 2
    assert "gh auth" not in capsys.readouterr().err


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
    async def fake_run(gh, trigger, settings, backend):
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


def test_review_prints_the_review_writes_its_record_and_says_where(tmp_path, monkeypatch, capsys):
    stub_run(monkeypatch, RunResult(make_record(dry_run=True), skipped="draft PR"))
    target = tmp_path / "dry.json"
    assert main(["review", PR], env={"GITHUB_TOKEN": "t", "SIFT_RECORD_PATH": str(target)}) == 0
    out = capsys.readouterr().out
    assert "Skipped: draft PR" in out and f"wrote the run record to {target}" in out
    assert RunRecord.from_json(target.read_text()).dry_run


PR = "https://github.com/acme/widgets/pull/7"


def test_review_records_under_the_users_cache_named_after_the_pr(tmp_path, monkeypatch):
    stub_run(monkeypatch, RunResult(make_record(), skipped="draft PR"))
    assert main(["review", PR], env={"GITHUB_TOKEN": "t", "XDG_CACHE_HOME": str(tmp_path)}) == 0
    assert (tmp_path / "sift" / "sift-run-acme-widgets-7.json").exists()


def test_review_falls_back_to_the_gh_login(monkeypatch, tmp_path):
    tokens = []
    stub_run(monkeypatch, RunResult(make_record(), skipped="draft PR"))
    monkeypatch.setattr("sift.__main__.GitHub", lambda token, repository: tokens.append(token))
    assert main(["review", PR], env={"XDG_CACHE_HOME": str(tmp_path)}, token_lookup=lambda: "gho_local") == 0
    assert tokens == ["gho_local"]


def test_an_unknown_agent_is_a_usage_error():
    with pytest.raises(SystemExit):
        main(["review", PR, "--agent", "nope"], env={"GITHUB_TOKEN": "t"})


@pytest.mark.parametrize("variable", ["ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "AWS_ACCESS_KEY_ID"])
def test_a_metered_route_refuses_subscription_mode_before_anything_runs(variable, capsys):
    assert main(["review", PR, "--agent", "claude-code"], env={"GITHUB_TOKEN": "t", variable: "x"}) == 2
    err = capsys.readouterr().err
    assert variable in err and "subscription" in err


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


class FakeClaude:
    """The `claude` binary: finds one issue when it is given the schema and a checkout, else answers as the verifier."""

    def __init__(self):
        self.calls: list[dict] = []
        self.verifier = verifier_by_title()

    async def __call__(self, argv, env, cwd, stdin, timeout_s):
        self.calls.append({"argv": argv, "env": dict(env), "cwd": cwd, "stdin": stdin})
        usage = {"input_tokens": 100, "output_tokens": 10}
        if "--json-schema" in argv:
            issue = {
                "relevant_file": f"{cwd}/app/db.py",
                "start_line": 5,
                "end_line": 5,
                "issue_header": "major issue 5",
                "issue_content": "Wording5 word5 term5 extra5",
                "confidence": 8,
            }
            reply = {"structured_output": {"issues": [issue]}, "result": ""}
        else:
            system = argv[argv.index("--system-prompt") + 1]
            reply = {"result": json.dumps(self.verifier.answer("m", system, stdin))}
        body = {"subtype": "success", "is_error": False, "total_cost_usd": 0.05, "usage": usage, **reply}
        return Completed(0, json.dumps(body), "")


def review_with_claude(monkeypatch, tmp_path, *flags, home=None, texts=None, extra_env=None, pr_fields=None):
    """`sift review PR --agent claude-code`, through the real `run`, with GitHub, git and `claude` faked."""
    patch = "@@ -1,60 +1,60 @@\n" + "\n".join(f"+do_thing_{n}()" for n in range(1, 61))
    pr = make_pr(**(pr_fields or {}))
    gh = FakeGitHub(pr, [make_file("app/db.py", patch)], texts={"app/db.py": source_file(), **(texts or {})})
    gh.diffs[(pr.base_sha, pr.head_sha)] = f"diff --git a/app/db.py b/app/db.py\n{patch}\n"
    checkout_root = tmp_path / "checkout"
    checkout_root.mkdir()
    checkouts = []

    @contextmanager
    def fake_checkout(repository, sha, token):
        checkouts.append((repository, sha, token))
        yield checkout_root

    claude = FakeClaude()
    monkeypatch.setattr("sift.__main__.GitHub", lambda token, repository: gh)
    monkeypatch.setattr("sift.backend.checkout", fake_checkout)
    env = {"GITHUB_TOKEN": "tok", "XDG_CACHE_HOME": str(tmp_path / "cache"), "PATH": "/bin", "GH_TOKEN": "g"}
    if home is not None:
        env["HOME"] = str(home)
    env.update(extra_env or {})
    code = main(["review", PR, "--agent", "claude-code", *flags], env=env, agent_runner=claude)
    return code, gh, claude, checkouts, checkout_root


def test_review_with_claude_prints_and_posts_nothing_by_default(monkeypatch, tmp_path, capsys):
    code, gh, claude, checkouts, root = review_with_claude(monkeypatch, tmp_path)
    out = capsys.readouterr().out
    assert code == 0 and gh.created == [] and gh.checks == [] and gh.issue_comment_log == []
    assert "major issue 5" in out and "=== Review" in out
    assert checkouts == [("acme/widgets", "e" * 40, "tok")]
    explores = [c for c in claude.calls if "--json-schema" in c["argv"]]
    completions = [c for c in claude.calls if "--json-schema" not in c["argv"]]
    assert len(explores) == 2 and all(c["cwd"] == root for c in explores)
    assert completions and all(c["cwd"] is None for c in completions)
    assert all("GH_TOKEN" not in c["env"] and "GITHUB_TOKEN" not in c["env"] for c in claude.calls)
    assert "spent $0.0000; $" in out and "notional on claude-code" in out


def test_review_with_claude_posts_the_review_and_check_only_with_post(monkeypatch, tmp_path, capsys):
    code, gh, _, _, _ = review_with_claude(monkeypatch, tmp_path, "--post")
    out = capsys.readouterr().out
    assert code == 0 and len(gh.created) == 1 and len(gh.checks) == 1
    assert "posted a review" in out and "major issue 5" in gh.created[0]["comments"][0]["body"]


@pytest.mark.parametrize("event", ["schedule", "workflow_dispatch"])
def test_a_thumbs_up_look_names_the_approved_prs_and_reviews_nothing(tmp_path, monkeypatch, event):
    output = tmp_path / "output"
    monkeypatch.setattr("sift.__main__.GitHub", lambda token, repository: None)
    monkeypatch.setattr("sift.__main__.approved_overrides", lambda gh, bot: [7, 9])
    stub_run(monkeypatch, RuntimeError("a look must not review"))
    monkeypatch.setattr("sift.__main__.GitHub", lambda token, repository: None)
    env = actions_env(
        tmp_path, GITHUB_EVENT_NAME=event, GITHUB_OUTPUT=str(output), SIFT_RECORD_PATH=str(tmp_path / "r")
    )
    assert main([], env=env) == 0
    assert output.read_text() == "thumbs-up-prs=[7, 9]\n" and not (tmp_path / "r").exists()


def test_a_thumbs_up_review_reviews_the_pr_it_claimed(tmp_path, monkeypatch):
    approved = Trigger(7, manual=True, actor="maint", budget_usd=4, reaction=True)
    claimed, seen = [], []
    monkeypatch.setattr("sift.__main__.GitHub", lambda token, repository: None)
    monkeypatch.setattr("sift.__main__.claim_override", lambda gh, number, bot: claimed.append(number) or approved)

    async def fake_run(gh, trigger, settings, backend):
        seen.append(trigger)
        raise RuntimeError("stop here")

    monkeypatch.setattr("sift.__main__.run", fake_run)
    env = actions_env(
        tmp_path, GITHUB_EVENT_NAME="schedule", SIFT_THUMBS_UP_PR="7", SIFT_RECORD_PATH=str(tmp_path / "r")
    )
    with pytest.raises(RuntimeError):
        main([], env=env)
    assert claimed == [7] and seen == [approved]


def test_a_thumbs_up_that_no_longer_counts_reviews_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("sift.__main__.GitHub", lambda token, repository: None)
    monkeypatch.setattr("sift.__main__.claim_override", lambda gh, number, bot: None)
    env = actions_env(
        tmp_path, GITHUB_EVENT_NAME="schedule", SIFT_THUMBS_UP_PR="7", SIFT_RECORD_PATH=str(tmp_path / "r")
    )
    assert main([], env=env) == 0
    assert "no longer counts" in capsys.readouterr().out and not (tmp_path / "r").exists()


def user_home(tmp_path, text):
    home = tmp_path / "home"
    (home / ".sift").mkdir(parents=True)
    (home / ".sift" / "config.yml").write_text(text)
    return home


def models_run(claude):
    return {c["argv"][c["argv"].index("--model") + 1] for c in claude.calls if "--json-schema" in c["argv"]}


def test_review_runs_the_finder_the_user_config_names_over_the_repositorys(monkeypatch, tmp_path, capsys):
    home = user_home(tmp_path, "roles:\n  finder: anthropic/claude-opus-5-5\n")
    repo = {".sift.yml": "roles:\n  finder: anthropic/claude-sonnet-5-5\n"}
    code, _, claude, _, _ = review_with_claude(monkeypatch, tmp_path, home=home, texts=repo)
    assert code == 0 and models_run(claude) == {"claude-opus-5-5"}
    assert "reading ~/.sift/config.yml" in capsys.readouterr().out


def test_review_without_a_user_config_runs_the_repositorys_finder(monkeypatch, tmp_path):
    repo = {".sift.yml": "roles:\n  finder: anthropic/claude-haiku-5-5\n"}
    code, _, claude, _, _ = review_with_claude(monkeypatch, tmp_path, home=tmp_path / "empty", texts=repo)
    assert code == 0 and models_run(claude) == {"claude-haiku-5-5"}


def test_an_invalid_user_config_stops_review_before_anything_runs(monkeypatch, tmp_path, capsys):
    stub_run(monkeypatch, AssertionError("must not run"))
    home = user_home(tmp_path, "roles:\n  finder: no-slash\n")
    assert main(["review", PR], env={"GITHUB_TOKEN": "t", "HOME": str(home)}) == 2
    assert "~/.sift/config.yml is invalid" in capsys.readouterr().err


def test_a_user_config_that_is_not_utf8_stops_review_with_a_clear_error(monkeypatch, tmp_path, capsys):
    stub_run(monkeypatch, AssertionError("must not run"))
    home = user_home(tmp_path, "")
    (home / ".sift" / "config.yml").write_bytes("roles: {}\n".encode("utf-16"))
    assert main(["review", PR], env={"GITHUB_TOKEN": "t", "HOME": str(home)}) == 2
    assert "~/.sift/config.yml is invalid: cannot read it" in capsys.readouterr().err


def test_the_action_never_reads_the_user_config(tmp_path, monkeypatch):
    seen = []

    async def fake_run(gh, trigger, settings, backend):
        seen.append(settings.user_config)
        return RunResult(make_record(pr_number=7), skipped="draft PR")

    monkeypatch.setattr("sift.__main__.run", fake_run)
    monkeypatch.setattr("sift.__main__.GitHub", lambda token, repository: None)
    home = user_home(tmp_path, "roles:\n  finder: no-slash\n")
    env = actions_env(tmp_path, HOME=str(home), SIFT_RECORD_PATH=str(tmp_path / "r.json"))
    assert main([], env=env) == 0 and seen == [None]


def explores(claude):
    return [c for c in claude.calls if "--json-schema" in c["argv"]]


def test_a_multi_agent_user_config_runs_one_claude_specialist_per_focus_on_the_login(monkeypatch, tmp_path, capsys):
    home = user_home(
        tmp_path,
        "roles:\n  finder: anthropic/claude-opus-5-5\nreview:\n  type: multi-agent\n  focus: [security, tests]\n",
    )
    code, _, claude, _, _ = review_with_claude(monkeypatch, tmp_path, home=home)
    out = capsys.readouterr().out
    runs = explores(claude)
    assert code == 0 and len(runs) == 2 and models_run(claude) == {"claude-opus-5-5"}
    assert [("Focus only on security" in c["stdin"], "Focus only on tests" in c["stdin"]) for c in runs] == [
        (True, False),
        (False, True),
    ]
    assert not any("--max-budget-usd" in c["argv"] for c in claude.calls)
    assert "orchestrated review: `review.type` is multi-agent: 2 task(s)" in out
    assert "notional on claude-code" in out


def test_personal_rules_join_the_repositorys_and_get_their_own_specialist(monkeypatch, tmp_path, capsys):
    home = user_home(tmp_path, "review:\n  type: multi-agent\n  focus: [logic]\n")
    (home / ".sift" / "review.md").write_text("## No print calls\n\nUse the logger.\n")
    repo = {"REVIEW.md": "## Repo rule\n\nBe kind.\n"}
    code, _, claude, _, _ = review_with_claude(monkeypatch, tmp_path, home=home, texts=repo)
    assert code == 0 and "reading ~/.sift/review.md" in capsys.readouterr().out
    rules = [c["stdin"] for c in explores(claude) if "team's rules in REVIEW.md" in c["stdin"]]
    assert len(explores(claude)) == 2 and len(rules) == 1
    assert "Be kind." in rules[0] and "No print calls" in rules[0]


def test_personal_rules_reach_a_standard_review_too(monkeypatch, tmp_path):
    home = tmp_path / "home"
    (home / ".sift").mkdir(parents=True)
    (home / ".sift" / "review.md").write_text("## No print calls\n\nUse the logger.\n")
    code, _, claude, _, _ = review_with_claude(monkeypatch, tmp_path, home=home)
    assert code == 0 and len(explores(claude)) == 3
    assert any("No print calls" in c["stdin"] for c in explores(claude))


def test_the_action_never_reads_personal_rules(tmp_path, monkeypatch):
    seen = []

    async def fake_run(gh, trigger, settings, backend):
        seen.append(settings.user_guidance)
        return RunResult(make_record(pr_number=7), skipped="draft PR")

    monkeypatch.setattr("sift.__main__.run", fake_run)
    monkeypatch.setattr("sift.__main__.GitHub", lambda token, repository: None)
    home = user_home(tmp_path, "")
    (home / ".sift" / "review.md").write_text("## Rule\n")
    env = actions_env(tmp_path, HOME=str(home), SIFT_RECORD_PATH=str(tmp_path / "r.json"))
    assert main([], env=env) == 0 and seen == [None]


def test_jira_tickets_linked_from_the_pr_reach_the_verifier_but_the_agent_never_gets_jira(monkeypatch, tmp_path):
    from test_jira import FakeJira

    jira = FakeJira()
    monkeypatch.setattr("sift.context.http_get", jira)
    home = user_home(
        tmp_path, "context:\n  providers: [pr-description, jira]\n  jira_url: https://acme.atlassian.net\n"
    )
    code, _, claude, _, _ = review_with_claude(
        monkeypatch,
        tmp_path,
        home=home,
        extra_env={"JIRA_API_TOKEN": "jira-secret-token", "JIRA_EMAIL": "me@acme.io"},
        pr_fields={"head_ref": "PAY-12-refunds"},
    )
    assert code == 0 and [url for url, _ in jira.calls][0].endswith("/issue/PAY-12?fields=summary,description")
    completions = [c for c in claude.calls if "--json-schema" not in c["argv"]]
    assert any("Refunds must be idempotent." in c["stdin"] for c in completions)
    assert all("JIRA_API_TOKEN" not in c["env"] for c in claude.calls)
    assert all("--strict-mcp-config" in c["argv"] for c in claude.calls)
