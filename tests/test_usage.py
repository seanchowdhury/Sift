from __future__ import annotations

import json

import pytest
from conftest import make_finding, make_record, make_rejected, make_triage, make_verified

from sift.approval import Approve, Mode, WouldNotApprove
from sift.domain import Coverage
from sift.render import CheckOutput
from sift.usage import RecordError, RoleUsage, RunRecord, UnsupportedVersion, build_record, error_record, render_summary

STAMPS = dict(
    sift_version="0.1.0",
    repository="acme/widgets",
    pr_number=7,
    head_sha="e" * 40,
    trigger="pull_request",
    started_at="2026-01-05T10:00:00+00:00",
    finished_at="2026-01-05T10:01:00+00:00",
    mode=Mode.ON,
    dry_run=False,
)
USAGE = {"finder": RoleUsage("fm", 1, 1000, 200, 0.05), "verifier": RoleUsage("vm", 3, 600, 30, 0.0123456789)}


def test_a_record_survives_a_json_round_trip():
    record = make_record(incomplete=("1 finder pass(es) failed",), skip_reason=None, approval_reason="clean")
    assert RunRecord.from_json(record.to_json()) == record


def test_the_json_is_plain_data_a_person_can_read():
    data = json.loads(make_record().to_json())
    assert data["schema_version"] == 1 and data["usage"]["finder"] == {
        "model": "fm",
        "calls": 2,
        "prompt_tokens": 1000,
        "completion_tokens": 200,
        "usd": 0.05,
        "billing": "api",
    }
    assert data["incomplete"] == [] and data["rejected"] == {"refuted": 2}


@pytest.mark.parametrize("version", [2, 0, "1", None, True])
def test_another_schema_version_is_rejected_with_a_message_that_names_it(version):
    data = json.loads(make_record().to_json())
    data["schema_version"] = version
    with pytest.raises(UnsupportedVersion, match=r"schema_version .* reads version 1"):
        RunRecord.from_json(json.dumps(data))


@pytest.mark.parametrize(
    "damage",
    [
        lambda d: d.pop("pr_number"),
        lambda d: d.update(pr_number="7"),
        lambda d: d.update(pr_number=True),
        lambda d: d.update(outcome="exploded"),
        lambda d: d.update(trigger="cron"),
        lambda d: d.update(usage={"judge": d["usage"]["finder"]}),
        lambda d: d["usage"]["finder"].pop("usd"),
        lambda d: d.update(rejected={"refuted": "two"}),
        lambda d: d.update(incomplete="none"),
        lambda d: d.update(dry_run="no"),
    ],
)
def test_a_malformed_record_raises_a_record_error_not_a_type_error(damage):
    data = json.loads(make_record().to_json())
    damage(data)
    with pytest.raises(RecordError):
        RunRecord.from_json(json.dumps(data))


@pytest.mark.parametrize("text", ["not json", "[]", "null", ""])
def test_text_that_is_not_a_record_object_is_a_record_error(text):
    with pytest.raises(RecordError):
        RunRecord.from_json(text)


def test_a_reviewed_run_counts_findings_rejections_and_cost():
    confirmed = [make_verified(start=n) for n in (1, 2, 3)]
    rejected = [make_rejected("refuted", start=4), make_rejected("budget", start=5), make_rejected("refuted", start=6)]
    triage = make_triage(
        inline=[make_finding(start=1)], summary=[make_finding(start=2)], carried=[make_finding(start=3)], dismissed=2
    )
    record = build_record(
        **STAMPS,
        usage=USAGE,
        files_reviewed=5,
        candidates=6,
        verified=confirmed + rejected,
        triage=triage,
        coverage=Coverage(budget_exhausted=True),
        action=Approve("clean"),
        check=CheckOutput("success", "ok", "fine"),
    )
    assert (record.outcome, record.skip_reason, record.files_reviewed) == ("reviewed", None, 5)
    assert (
        record.candidates,
        record.confirmed,
        record.posted_inline,
        record.in_summary,
        record.repeats,
        record.dismissed,
    ) == (6, 3, 1, 1, 1, 2)
    assert record.rejected == {"refuted": 2, "budget": 1}
    assert record.incomplete == ("the review budget ran out",)
    assert record.total_usd == 0.062346
    assert (record.approval_mode, record.approval_action, record.approval_reason) == ("on", "approve", "clean")
    assert record.check_conclusion == "success"


def test_a_skipped_run_has_a_reason_no_findings_and_no_approval():
    record = build_record(**STAMPS, usage={}, skipped="draft PR", check=CheckOutput("neutral", "Skipped", "draft PR"))
    assert (record.outcome, record.skip_reason, record.approval_action) == ("skipped", "draft PR", "none")
    assert record.candidates == record.confirmed == record.posted_inline == 0 and record.total_usd == 0
    assert record.check_conclusion == "neutral"


def test_a_dry_run_posts_nothing_and_says_so():
    record = build_record(
        **{**STAMPS, "dry_run": True},
        usage={},
        triage=make_triage(inline=[make_finding()]),
        action=WouldNotApprove(("too big", "needs a person")),
    )
    assert record.posted_inline == 0 and record.dry_run
    assert record.approval_reason == "too big; needs a person"


def test_an_error_record_keeps_only_the_exception_type():
    record = error_record(
        **{k: v for k, v in STAMPS.items() if k != "head_sha"}, error=RuntimeError("token ghp_secret leaked")
    )
    assert record.outcome == "error" and record.skip_reason == "RuntimeError"
    assert "ghp_secret" not in record.to_json()
    assert RunRecord.from_json(record.to_json()) == record


def test_the_summary_shows_the_outcome_findings_and_cost_per_role():
    text = render_summary(
        make_record(approval_action="would_approve", approval_mode="observe", incomplete=("1 finder pass(es) failed",))
    )
    assert "acme/widgets#7" in text and "**reviewed**" in text
    assert "| Posted inline | 1 |" in text and "would_approve" in text and "1 finder pass(es) failed" in text
    assert "| verifier | vm | 4 | 800 | 40 | $0.0100 |" in text and "Total cost: $0.0600" in text


def test_the_summary_of_a_skipped_run_gives_the_reason_without_a_findings_table():
    text = render_summary(make_record(outcome="skipped", skip_reason="draft PR", usage={}, total_usd=0.0))
    assert "draft PR" in text and "Posted inline" not in text and "Total cost: $0.0000" in text


def test_a_record_written_before_thread_counts_existed_still_parses_with_zeros():
    data = json.loads(make_record().to_json())
    del data["threads_resolved"], data["threads_still_open"]
    record = RunRecord.from_json(json.dumps(data))
    assert (record.threads_resolved, record.threads_still_open) == (0, 0)


def test_thread_counts_survive_a_round_trip_and_must_be_integers():
    record = make_record(threads_resolved=2, threads_still_open=1)
    assert RunRecord.from_json(record.to_json()) == record
    data = json.loads(record.to_json())
    data["threads_resolved"] = "2"
    with pytest.raises(RecordError):
        RunRecord.from_json(json.dumps(data))


def test_a_record_written_before_billing_existed_parses_as_api_billing():
    data = json.loads(make_record().to_json())
    del data["subscription_usd"]
    for row in data["usage"].values():
        del row["billing"]
    record = RunRecord.from_json(json.dumps(data))
    assert record.subscription_usd == 0 and {u.billing for u in record.usage.values()} == {"api"}


def test_a_usage_row_survives_a_round_trip_and_its_billing_must_be_a_known_kind():
    record = make_record(
        usage={"finder:claude-sonnet-5-5/subscription": RoleUsage("claude-sonnet-5-5", 1, 5, 5, 0.25, "subscription")},
        subscription_usd=0.25,
        total_usd=0.0,
    )
    assert RunRecord.from_json(record.to_json()) == record
    data = json.loads(record.to_json())
    data["usage"]["finder:claude-sonnet-5-5/subscription"]["billing"] = "free"
    with pytest.raises(RecordError):
        RunRecord.from_json(json.dumps(data))
    data["usage"] = {"janitor": {"model": "m", "calls": 1, "prompt_tokens": 0, "completion_tokens": 0, "usd": 0}}
    with pytest.raises(RecordError, match="unknown roles"):
        RunRecord.from_json(json.dumps(data))


def test_a_record_keeps_real_and_notional_spend_apart():
    record = build_record(
        **STAMPS,
        usage={
            "finder": RoleUsage("a", 1, 0, 0, 0.5, "subscription"),
            "verifier": RoleUsage("b", 1, 0, 0, 0.25, "api"),
        },
    )
    assert (record.total_usd, record.subscription_usd) == (0.25, 0.5)
    summary = render_summary(record)
    assert "Total cost: $0.2500" in summary and "Subscription cost (*): $0.5000" in summary
    assert "| finder | a | 1 | 0 | 0 | $0.5000* |" in summary
    assert "Subscription cost" not in render_summary(make_record())
