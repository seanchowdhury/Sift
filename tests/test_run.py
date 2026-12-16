"""End to end through `run`, with a fake GitHub, a fake model and a fake finder. No network."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from conftest import make_candidate, make_file, make_pr, sync
from fake_github import BASE, BOT, HEAD, FakeGitHub, backend_of, finder_returning, source_file, verifier_by_title
from fakes import FakeModel

from sift.approval import Mode, approval_marker
from sift.config import parse_config
from sift.harness import FinderResult
from sift.llm import LiteLLMClient
from sift.render import OVER_BUDGET_MARKER, Override, override_marker
from sift.run import RunResult, Settings, Trigger, approved_overrides, claim_override, run
from sift.triage import FINGERPRINT_MARKER
from sift.usage import RoleUsage

PATCH = "@@ -1,60 +1,60 @@\n" + "\n".join(f"+do_thing_{n}()" for n in range(1, 61))
OLD_HEAD = "c" * 40
NEW_HEAD = "d" * 40
CONFIG = "review:\n  max_inline_findings: 3\n"


def issue(n: int, severity: str = "major", **kw):
    return make_candidate(
        "app/db.py", n, title=f"{severity} issue {n}", body=f"Wording{n} word{n} term{n} extra{n}", **kw
    )


def world(*, config: str = CONFIG, pr=None, **kw) -> FakeGitHub:
    gh = FakeGitHub(
        pr or make_pr(), [make_file("app/db.py", PATCH)], texts={"app/db.py": source_file(), ".sift.yml": config}, **kw
    )
    return gh


def settings(mode: Mode = Mode.OFF, **kw) -> Settings:
    return Settings(mode=mode, bot_login=BOT, github_token="tok", **kw)


def go(gh, candidates=(), *, mode=Mode.OFF, trigger=None, intent="new", model=None, finder=None, **kw) -> RunResult:
    model = model or verifier_by_title(intent)
    return sync(run)(
        gh,
        trigger or Trigger(7, manual=False),
        settings(mode, **kw),
        backend_of(lambda budget: model, finder or finder_returning(candidates)),
    )


def test_posts_every_major_finding_inline_past_the_cap():
    gh = world()
    go(gh, [issue(n * 5, "major") for n in range(1, 8)])

    (review,) = gh.created
    assert len(review["comments"]) == 7
    assert "not posted inline" not in review["body"]


def test_posts_one_review_with_capped_inline_comments_and_a_failing_check():
    gh = world()
    candidates = [issue(n * 5, "minor") for n in range(1, 7)] + [issue(50, "blocker")]
    result = go(gh, candidates)

    (review,) = gh.created
    assert review["event"] == "COMMENT" and review["commit_id"] == HEAD
    assert len(review["comments"]) == 3
    assert review["comments"][0]["body"].startswith("**Blocker**")
    assert all(c["path"] == "app/db.py" and c["side"] == "RIGHT" for c in review["comments"])
    assert "4 more finding(s) not posted inline" in review["body"]
    (check,) = gh.checks
    assert check["name"] == "sift" and check["conclusion"] == "failure" and check["head_sha"] == HEAD
    assert result.event == "COMMENT"


def test_unverified_findings_never_post():
    gh = world()

    def skeptic(model, system, user):
        return {"verdict": "refuted", "reason": "handled elsewhere"}

    go(gh, [issue(1), issue(2)], model=FakeModel(skeptic))
    (review,) = gh.created
    assert review["comments"] == [] and "2 rejected" in review["body"]
    assert gh.checks[0]["conclusion"] == "success"


def test_a_repeat_on_the_next_push_is_skipped_but_still_counted_for_the_check():
    gh = world()
    go(gh, [issue(5, "blocker")])
    assert len(gh.created[0]["comments"]) == 1

    gh.pr = make_pr(head_sha=NEW_HEAD)
    go(gh, [issue(5, "blocker"), issue(30, "major")])
    second = gh.created[1]
    assert len(second["comments"]) == 1 and "issue 30" in second["comments"][0]["body"]
    assert "1 earlier finding(s) still open" in second["body"]
    assert gh.checks[1]["conclusion"] == "failure"


def test_a_thumbs_down_from_a_writer_dismisses_the_finding_for_good():
    gh = world(permissions={"maint": "write"})
    go(gh, [issue(5, "blocker")])
    comment_id = gh.comment_log[0]["id"]
    assert FINGERPRINT_MARKER.search(gh.comment_log[0]["body"])
    gh.reactions[comment_id] = [{"content": "-1", "user": {"login": "maint"}}]

    go(gh, [issue(5, "blocker")])
    second = gh.created[1]
    assert second["comments"] == [] and "1 dismissed" in second["body"]
    assert gh.checks[1]["conclusion"] == "success"


def test_thumbs_down_from_the_author_a_reader_or_the_bot_does_not_dismiss():
    gh = world(permissions={"maint": "write", "reader": "read"})
    go(gh, [issue(5)])
    gh.reactions[gh.comment_log[0]["id"]] = [
        {"content": "-1", "user": {"login": BOT}},
        {"content": "-1", "user": {"login": "alice"}},
        {"content": "-1", "user": {"login": "reader"}},
        {"content": "-1", "user": {"login": "stranger"}},
        {"content": "+1", "user": {"login": "maint"}},
    ]
    go(gh, [issue(5)])
    assert "1 earlier finding(s) still open" in gh.created[1]["body"]


def test_observe_mode_reports_what_it_would_do_and_submits_nothing():
    gh = world()
    result = go(gh, [], mode=Mode.OBSERVE)
    (review,) = gh.created
    assert review["event"] == "COMMENT"
    assert "would approve" in review["body"] and "observe mode" in review["body"]
    assert "sift:approval" not in review["body"]
    assert type(result.action).__name__ == "WouldApprove"


def test_off_mode_says_nothing_about_approval():
    gh = world()
    go(gh, [])
    assert "approve" not in gh.created[0]["body"].lower()


def test_on_mode_approves_a_clean_small_pr_and_marks_the_review():
    gh = world()
    go(gh, [], mode=Mode.ON)
    (review,) = gh.created
    assert review["event"] == "APPROVE"
    assert approval_marker(HEAD) in review["body"]


def test_on_mode_does_not_approve_when_the_policy_fails():
    gh = world(pr=make_pr(additions=500))
    go(gh, [], mode=Mode.ON)
    assert gh.created[0]["event"] == "COMMENT" and "would not approve" in gh.created[0]["body"]
    assert "lines changed" in gh.created[0]["body"]


def test_on_mode_does_not_approve_an_incomplete_review():
    gh = world()
    go(gh, [], mode=Mode.ON, finder=finder_returning([], failed_passes=1))
    assert gh.created[0]["event"] == "COMMENT" and "incomplete" in gh.created[0]["body"]
    assert gh.checks[0]["conclusion"] == "neutral"


def test_files_the_finder_could_not_cover_block_approval_but_ignored_files_do_not():
    gh = world()
    go(gh, [], mode=Mode.ON, finder=finder_returning([], unreviewed_files={"yarn.lock"}))
    assert gh.created[0]["event"] == "APPROVE"
    go(gh, [], mode=Mode.ON, finder=finder_returning([], unreviewed_files={"app/db.py"}))
    assert gh.created[1]["event"] == "COMMENT"


def test_approval_failure_falls_back_to_would_approve_with_the_error():
    gh = world()
    gh.reject_approvals = True
    result = go(gh, [], mode=Mode.ON)
    (review,) = gh.created
    assert review["event"] == "COMMENT" and "submitting the approval failed" in review["body"]
    assert type(result.action).__name__ == "WouldApprove"


def approved_world(head: str = NEW_HEAD, **kw):
    gh = world(pr=make_pr(head_sha=head), **kw)
    gh.commit_shas = [OLD_HEAD, head]
    gh.prior_id = gh.seed_approval(OLD_HEAD)
    return gh


def test_new_intent_push_dismisses_the_earlier_approval_and_does_not_approve_the_new_head():
    gh = approved_world()
    gh.diffs = {
        (BASE, OLD_HEAD): "+small change",
        (BASE, NEW_HEAD): "+small change\n+a whole new endpoint",
        (OLD_HEAD, NEW_HEAD): "+a whole new endpoint",
    }
    result = go(gh, [], mode=Mode.ON, intent="new")

    assert [rid for rid, _ in gh.dismissed] == [gh.prior_id]
    (review,) = gh.created
    assert review["event"] == "COMMENT" and "withdrawn" in review["body"]
    assert type(result.action).__name__ == "Dismiss"

    go(gh, [], mode=Mode.ON, intent="same_intent")
    assert gh.created[-1]["event"] == "COMMENT" and "person must approve" in gh.created[-1]["body"]
    assert len(gh.dismissed) == 1


def test_same_intent_push_keeps_the_earlier_approval_without_a_new_one():
    gh = approved_world()
    gh.diffs = {(BASE, OLD_HEAD): "+a", (BASE, NEW_HEAD): "+a\n+b", (OLD_HEAD, NEW_HEAD): "+b"}
    go(gh, [], mode=Mode.ON, intent="same_intent")
    assert gh.dismissed == []
    (review,) = gh.created
    assert review["event"] == "COMMENT" and "Earlier approval kept" in review["body"]


def test_identical_diff_needs_no_model_call():
    gh = approved_world()
    same = "index 1..2\n+a"
    gh.diffs = {(BASE, OLD_HEAD): same, (BASE, NEW_HEAD): same.replace("1..2", "3..4")}
    model = verifier_by_title()
    go(gh, [], mode=Mode.ON, model=model)
    assert gh.dismissed == [] and "Earlier approval kept" in gh.created[0]["body"]
    assert not any("how the newer state relates" in system for _, system, _ in model.calls)


def test_force_push_that_removed_the_approved_commit_dismisses():
    gh = approved_world()
    gh.commit_shas = [NEW_HEAD]
    go(gh, [], mode=Mode.ON, intent="same_intent")
    assert [rid for rid, _ in gh.dismissed] == [gh.prior_id]


def test_unreachable_diffs_fail_safe_to_new():
    gh = approved_world()
    go(gh, [], mode=Mode.ON, intent="same_intent")
    assert [rid for rid, _ in gh.dismissed] == [gh.prior_id]


def test_a_finding_on_the_new_push_defeats_the_reuse_rule():
    gh = approved_world()
    gh.diffs = {(BASE, OLD_HEAD): "+a", (BASE, NEW_HEAD): "+a\n+b", (OLD_HEAD, NEW_HEAD): "+b"}
    go(gh, [issue(5, "major")], mode=Mode.ON, intent="same_intent")
    assert [rid for rid, _ in gh.dismissed] == [gh.prior_id]


def test_github_dismissed_approval_is_re_submitted_against_the_original_commit_when_reuse_holds():
    gh = world(pr=make_pr(head_sha=NEW_HEAD))
    gh.commit_shas = [OLD_HEAD, NEW_HEAD]
    gh.seed_approval(OLD_HEAD, state="DISMISSED")
    gh.diffs = {(BASE, OLD_HEAD): "+a", (BASE, NEW_HEAD): "+a\n+b", (OLD_HEAD, NEW_HEAD): "+b"}
    go(gh, [], mode=Mode.ON, intent="same_intent")
    (review,) = gh.created
    assert review["event"] == "APPROVE" and approval_marker(OLD_HEAD) in review["body"]
    assert gh.dismissed == []


def test_a_stale_approval_that_no_longer_applies_is_withdrawn_without_calling_github():
    gh = world(pr=make_pr(head_sha=NEW_HEAD))
    gh.commit_shas = [OLD_HEAD, NEW_HEAD]
    stale_id = gh.seed_approval(OLD_HEAD, state="DISMISSED")
    go(gh, [], mode=Mode.ON, intent="new")
    assert gh.dismissed == [] and f"sift:withdrawn review={stale_id}" in gh.created[0]["body"]
    go(gh, [], mode=Mode.ON, intent="same_intent")
    assert "person must approve" in gh.created[1]["body"]


def test_failed_dismissal_is_reported_and_retried_next_time_not_recorded_as_withdrawn():
    gh = approved_world()
    gh.reject_dismissals = True
    go(gh, [], mode=Mode.ON, intent="new")
    assert "could not withdraw" in gh.created[0]["body"] and "sift:withdrawn" not in gh.created[0]["body"]
    gh.reject_dismissals = False
    go(gh, [], mode=Mode.ON, intent="new")
    assert [rid for rid, _ in gh.dismissed] == [gh.prior_id]


def test_dry_run_computes_everything_and_writes_nothing():
    gh = world()
    result = go(gh, [issue(5, "blocker")], mode=Mode.ON, dry_run=True)
    assert gh.created == [] and gh.checks == [] and gh.dismissed == []
    assert result.review and len(result.review.comments) == 1 and result.check.conclusion == "failure"


@pytest.mark.parametrize(
    "pr, trigger, expect_check",
    [
        (make_pr(head_repo="mallory/widgets"), Trigger(7, manual=False), False),
        (make_pr(head_repo="mallory/widgets"), Trigger(7, manual=True), False),
        (make_pr(draft=True), Trigger(7, manual=False), True),
    ],
)
def test_skipped_prs_post_no_review_and_no_finder_run(pr, trigger, expect_check):
    gh = world(pr=pr)

    async def exploding_finder(*args):
        raise AssertionError("finder must not run")

    result = go(gh, trigger=trigger, finder=exploding_finder, mode=Mode.ON)
    assert result.skipped and gh.created == []
    assert (len(gh.checks) == 1 and gh.checks[0]["conclusion"] == "neutral") is expect_check


def test_manual_review_runs_on_a_draft_for_a_writer_and_is_ignored_for_everyone_else():
    gh = world(pr=make_pr(draft=True), permissions={"maint": "write", "rando": "read"})
    ignored = go(gh, [], trigger=Trigger(7, manual=True, actor="rando"))
    assert ignored.skipped and "write access" in ignored.skipped and gh.created == []
    go(gh, [], trigger=Trigger(7, manual=True, actor="maint"))
    assert len(gh.created) == 1


def test_invalid_config_on_the_base_branch_fails_the_check_and_posts_no_review():
    gh = world(config="review:\n  max_inline: 3")
    result = go(gh, [issue(1)])
    assert gh.created == [] and result.skipped
    assert gh.checks[0]["conclusion"] == "failure" and "max_inline" in gh.checks[0]["summary"]


def test_config_and_guidance_come_from_the_base_commit_not_the_head():
    seen = []

    class Spy(FakeGitHub):
        def file_text(self, path, ref):
            seen.append((path, ref))
            return super().file_text(path, ref)

    gh = Spy(make_pr(), [make_file("app/db.py", PATCH)], texts={"app/db.py": source_file()})
    go(gh, [])
    assert {(p, r) for p, r in seen if p in (".sift.yml", "REVIEW.md")} == {(".sift.yml", BASE), ("REVIEW.md", BASE)}
    assert {r for p, r in seen if p == "app/db.py"} <= {HEAD}


def test_finder_cost_counts_against_the_budget_so_verification_stops_and_approval_is_blocked(monkeypatch):
    # The estimate comes in under the cap, and the finder then spends more than it.
    gh = world(config="budget:\n  max_usd_per_review: 0.5\n")

    class NeverCalled(LiteLLMClient):
        async def complete_json(self, role, model, system, user):
            self.budget.check()
            raise AssertionError("the budget should have stopped this call")

    result = sync(run)(
        gh,
        Trigger(7, manual=False),
        settings(Mode.ON),
        backend_of(NeverCalled, finder_returning([issue(5)], prompt_tokens=10, completion_tokens=5, usd=0.6)),
    )
    assert gh.created[0]["event"] == "COMMENT"
    assert "the review budget ran out" in gh.created[0]["body"]
    assert result.check.conclusion == "neutral"


def test_every_finder_pass_failing_says_the_pr_was_not_reviewed():
    gh = world()
    go(gh, [], finder=finder_returning([], failed_passes=2))
    body = gh.created[0]["body"]
    assert "could not review this PR" in body and "found nothing" not in body
    assert gh.checks[0]["conclusion"] == "neutral" and gh.checks[0]["title"] == "Could not review"


def test_some_finder_passes_failing_does_not_claim_the_pr_is_clean():
    gh = world()
    go(gh, [], finder=finder_returning([], failed_passes=1, completed_passes=1))
    body = gh.created[0]["body"]
    assert "could not finish" in body and "found nothing" not in body
    assert gh.checks[0]["title"] == "Incomplete review"


ROLES = parse_config(None).roles


def ticking_clock():
    ticks = iter(datetime(2026, 1, 5, 10, 0, tzinfo=UTC) + timedelta(seconds=30 * n) for n in range(100))
    return lambda: next(ticks)


def billed(refute: tuple[str, ...] = (), intent: str = "new"):
    """A model factory whose verifier bills 100 + 10 tokens and $0.01 a call, and refutes titles with `refute`."""

    def factory(budget):
        confirming = verifier_by_title(intent)

        def answer(model, system, user):
            if any(word in user for word in refute):
                return {"verdict": "refuted", "reason": "handled elsewhere"}
            return confirming.answer(model, system, user)

        return FakeModel(answer, budget=budget, tokens=(100, 10), usd=0.01)

    return factory


def record_of(gh, candidates=(), *, mode=Mode.OFF, trigger=None, factory=None, finder=None, **kw):
    return sync(run)(
        gh,
        trigger or Trigger(7, manual=False),
        settings(mode, **kw),
        backend_of(factory or billed(), finder or finder_returning(candidates)),
        now=ticking_clock(),
    ).record


def test_the_record_of_a_reviewed_run_counts_findings_per_role_tokens_and_cost(monkeypatch):
    gh = world()
    found = [issue(5, "blocker"), issue(10, "major"), issue(15, "major"), issue(20, "major")]
    record = record_of(
        gh,
        factory=billed(refute=("issue 20",)),
        finder=finder_returning(found, prompt_tokens=1000, completion_tokens=200, usd=0.05, completed_passes=2),
    )

    assert (record.outcome, record.skip_reason, record.trigger) == ("reviewed", None, "pull_request")
    assert (record.repository, record.pr_number, record.head_sha) == ("acme/widgets", 7, HEAD)
    assert (record.started_at, record.finished_at) == ("2026-01-05T10:00:00+00:00", "2026-01-05T10:00:30+00:00")
    assert (record.files_reviewed, record.candidates, record.confirmed) == (1, 4, 3)
    assert (record.posted_inline, record.in_summary, record.repeats, record.dismissed) == (3, 0, 0, 0)
    assert record.rejected == {"refuted": 1} and record.incomplete == ()
    assert dict(record.usage) == {
        "finder": RoleUsage(ROLES.finder, 1, 1000, 200, 0.05),
        "verifier": RoleUsage(ROLES.verifier, 4, 400, 40, 0.04),
        "summarizer": RoleUsage(ROLES.summarizer, 2, 200, 20, 0.02),  # the PR summary and the risk check
    }
    assert record.total_usd == 0.11
    assert (record.approval_mode, record.approval_action, record.check_conclusion) == ("off", "none", "failure")
    assert (record.dry_run, len(gh.created)) == (False, 1)


def test_the_record_follows_the_approval_that_really_happened():
    assert record_of(world(), [], mode=Mode.ON).approval_action == "approve"
    gh = world()
    gh.reject_approvals = True
    failed = record_of(gh, [], mode=Mode.ON)
    assert failed.approval_action == "would_approve" and "submitting the approval failed" in failed.approval_reason
    assert record_of(world(pr=make_pr(additions=500)), [], mode=Mode.ON).approval_action == "would_not_approve"


def test_an_incomplete_review_lists_why_in_the_record():
    record = record_of(world(), [], finder=finder_returning([], failed_passes=1, completed_passes=1))
    assert record.incomplete == ("1 finder pass(es) failed",) and record.check_conclusion == "neutral"


def test_the_intent_check_is_billed_to_the_summarizer_and_an_identical_diff_is_not():
    gh = approved_world()
    gh.diffs = {(BASE, OLD_HEAD): "+a", (BASE, NEW_HEAD): "+a\n+b", (OLD_HEAD, NEW_HEAD): "+b"}
    record = record_of(gh, [], mode=Mode.ON, factory=billed(intent="same_intent"))
    assert record.usage["summarizer"] == RoleUsage(
        ROLES.summarizer, 3, 300, 30, 0.03
    )  # the PR summary, risk and intent
    assert record.approval_action == "keep"

    gh = approved_world()
    same = "index 1..2\n+a"
    gh.diffs = {(BASE, OLD_HEAD): same, (BASE, NEW_HEAD): same.replace("1..2", "3..4")}
    assert record_of(gh, [], mode=Mode.ON).usage["summarizer"].calls == 2  # the PR summary and risk only


def test_a_skipped_run_still_leaves_a_record_with_the_reason_and_no_cost():
    record = record_of(world(pr=make_pr(draft=True)), [])
    assert (record.outcome, record.check_conclusion) == ("skipped", "neutral")
    assert record.skip_reason.startswith("draft PR")
    assert (record.candidates, record.posted_inline, record.total_usd, dict(record.usage)) == (0, 0, 0, {})
    assert (record.repository, record.pr_number, record.head_sha) == ("acme/widgets", 7, HEAD)


def test_a_comment_from_a_reader_leaves_a_skipped_comment_record_without_a_check():
    gh = world(permissions={"rando": "read"})
    record = record_of(gh, trigger=Trigger(7, manual=True, actor="rando"))
    assert (record.outcome, record.trigger, record.check_conclusion) == ("skipped", "comment", None)
    assert "write access" in record.skip_reason


def test_an_invalid_config_is_a_skipped_record_with_the_failing_check():
    record = record_of(world(config="review:\n  max_inline: 3"))
    assert record.outcome == "skipped" and "max_inline" in record.skip_reason
    assert record.check_conclusion == "failure"


def test_a_run_without_an_actor_is_a_cli_run():
    assert record_of(world(), [], trigger=Trigger(7, manual=True)).trigger == "cli"


def test_a_dry_run_record_says_it_posted_nothing():
    gh = world()
    record = record_of(gh, [issue(5, "blocker")], dry_run=True)
    assert record.dry_run and record.posted_inline == 0 and record.confirmed == 1
    assert gh.created == [] and record.usage["verifier"].calls == 1


def pricey(monkeypatch, usd_per_token: float = 1e-4) -> None:
    """Price every model at $100 per million tokens, so the one-file PR in `world` estimates at about $3."""
    monkeypatch.setattr(
        "sift.run.token_price_usd", lambda model, prompt, completion: (prompt + completion) * usd_per_token
    )


def spying_finder(seen: list):
    async def find(pr, cfg, hidden, source, token):
        seen.append(hidden)
        return FinderResult()

    return find


def budgets_seen(seen: list):
    def factory(budget):
        seen.append(budget.limit_usd)
        return verifier_by_title()

    return factory


def test_a_review_estimated_over_the_budget_never_starts_the_finder_and_says_how_to_run_it(monkeypatch):
    pricey(monkeypatch)
    gh, called = world(), []
    result = sync(run)(gh, Trigger(7, manual=False), settings(), backend_of(budgets_seen([]), spying_finder(called)))

    assert called == [] and gh.created == []
    (comment,) = gh.issue_comment_log
    assert "/sift review --budget" in comment["body"] and OVER_BUDGET_MARKER in comment["body"]
    assert gh.checks[0]["conclusion"] == "neutral" and gh.checks[0]["title"] == "Over budget"
    assert result.record.outcome == "skipped" and "estimated" in result.record.skip_reason


def test_each_push_updates_the_one_over_budget_comment(monkeypatch):
    pricey(monkeypatch)
    gh = world()
    for _ in range(3):
        go(gh, finder=spying_finder([]))
    assert len(gh.issue_comment_log) == 1


def test_a_writer_can_raise_the_budget_for_one_run(monkeypatch):
    pricey(monkeypatch)
    gh, limits = world(permissions={"maint": "write"}), []
    trigger = Trigger(7, manual=True, actor="maint", budget_usd=5)
    sync(run)(gh, trigger, settings(), backend_of(budgets_seen(limits), finder_returning([])))
    assert limits == [5] and len(gh.created) == 1 and gh.issue_comment_log == []


def test_a_raised_budget_stops_at_max_override_usd(monkeypatch):
    pricey(monkeypatch)
    gh = world(config="budget:\n  max_override_usd: 2\n", permissions={"maint": "admin"})
    trigger = Trigger(7, manual=True, actor="maint", budget_usd=500)
    result = sync(run)(gh, trigger, settings(), backend_of(budgets_seen([]), spying_finder([])))
    assert gh.created == [] and "over the $2.00 budget" in result.skipped
    assert "more than a comment can allow" in gh.issue_comment_log[0]["body"]


def test_someone_without_write_access_cannot_raise_the_budget(monkeypatch):
    pricey(monkeypatch)
    gh, called = world(permissions={"guest": "read"}), []
    trigger = Trigger(7, manual=True, actor="guest", budget_usd=5)
    result = sync(run)(gh, trigger, settings(), backend_of(budgets_seen([]), spying_finder(called)))
    assert called == [] and gh.created == [] and gh.issue_comment_log == []
    assert "needs write access" in result.skipped


def thumbs_up(login: str, at: str = "2026-01-01T00:05:00Z") -> dict:
    return {"content": "+1", "user": {"login": login}, "created_at": at}


def over_budget_world(monkeypatch, **kw) -> tuple[FakeGitHub, int]:
    """A PR whose push Sift skipped as over budget, and the id of the comment it posted."""
    pricey(monkeypatch)
    gh = world(**kw)
    go(gh, finder=spying_finder([]))
    (comment,) = gh.issue_comment_log
    return gh, comment["id"]


def test_a_writers_thumbs_up_on_the_over_budget_comment_starts_one_review_with_its_budget(monkeypatch):
    gh, comment_id = over_budget_world(monkeypatch, permissions={"maint": "write"})
    gh.issue_reactions[comment_id] = [thumbs_up("maint")]

    assert approved_overrides(gh, BOT) == [7]
    trigger = claim_override(gh, 7, BOT)

    assert trigger == Trigger(7, manual=True, actor="maint", budget_usd=4, reaction=True)
    assert "maint approved this with a thumbs-up" in gh.issue_comment_log[0]["body"]
    limits: list[float] = []
    result = sync(run)(gh, trigger, settings(), backend_of(budgets_seen(limits), finder_returning([])))
    assert limits == [4] and len(gh.created) == 1 and result.record.trigger == "reaction"
    assert claim_override(gh, 7, BOT) is None, "the same thumbs-up must not start a second run"
    assert approved_overrides(gh, BOT) == []


@pytest.mark.parametrize(
    ("reaction", "why"),
    [
        (thumbs_up("guest"), "the reactor has only read access"),
        (thumbs_up("maint", at="2025-12-31T23:59:00Z"), "the thumbs-up is older than the latest estimate"),
        ({**thumbs_up("maint"), "content": "heart"}, "a heart is not a thumbs-up"),
        (thumbs_up(BOT), "Sift cannot approve its own spending"),
    ],
)
def test_a_thumbs_up_that_does_not_count_starts_nothing(monkeypatch, reaction, why):
    gh, comment_id = over_budget_world(monkeypatch, permissions={"maint": "write", "guest": "read", BOT: "write"})
    gh.issue_reactions[comment_id] = [reaction]
    assert approved_overrides(gh, BOT) == [] and claim_override(gh, 7, BOT) is None, why
    assert "approved this" not in gh.issue_comment_log[0]["body"]


def test_a_thumbs_up_on_the_estimate_for_an_older_commit_starts_nothing(monkeypatch):
    gh, comment_id = over_budget_world(monkeypatch, permissions={"maint": "write"})
    gh.pr = make_pr(head_sha="f" * 40)
    gh.issue_reactions[comment_id] = [thumbs_up("maint")]
    assert approved_overrides(gh, BOT) == [] and claim_override(gh, 7, BOT) is None


def test_a_push_between_the_look_and_the_review_voids_the_thumbs_up(monkeypatch):
    gh, comment_id = over_budget_world(monkeypatch, permissions={"maint": "write"})
    gh.issue_reactions[comment_id] = [thumbs_up("maint")]
    assert approved_overrides(gh, BOT) == [7]

    gh.clock = "2026-01-01T00:10:00Z"
    go(gh, finder=spying_finder([]))  # the push's run rewrites the comment with a new estimate

    assert claim_override(gh, 7, BOT) is None and gh.created == []


def test_a_fork_pr_never_spends_keys_on_a_thumbs_up():
    gh = world(pr=make_pr(head_repo="stranger/widgets"), permissions={"maint": "admin"})
    gh.create_issue_comment(7, override_marker(Override(HEAD, 10.0)))
    gh.issue_reactions[gh.issue_comment_log[0]["id"]] = [thumbs_up("maint")]
    assert approved_overrides(gh, BOT) == [] and claim_override(gh, 7, BOT) is None


def test_only_sifts_own_comment_can_offer_an_override():
    gh = world(permissions={"maint": "admin"})
    gh.issue_comment_log.append(
        {"id": 1, "body": override_marker(Override(HEAD, 10.0)), "user": {"login": "maint"}, "updated_at": gh.clock}
    )
    gh.issue_reactions[1] = [thumbs_up("maint")]
    assert approved_overrides(gh, BOT) == [] and claim_override(gh, 7, BOT) is None


def test_a_dry_run_over_the_budget_posts_nothing(monkeypatch):
    pricey(monkeypatch)
    gh = world()
    result = go(gh, finder=spying_finder([]), dry_run=True)
    assert result.skipped and gh.issue_comment_log == [] and gh.checks == []


def test_the_finder_never_reads_ignored_or_mechanical_files_and_the_review_says_how_many_were_left_out():
    files = [
        make_file("app/db.py", PATCH),
        make_file("app/tidy.py", "@@ -1,2 +1,2 @@\n-x = 1   \n+x = 1\n y = 2"),
        make_file("poetry.lock"),
        make_file("app/gone.py", status="removed"),
    ]
    gh, seen = FakeGitHub(make_pr(), files, texts={"app/db.py": source_file(), ".sift.yml": CONFIG}), []
    go(gh, finder=spying_finder(seen))
    assert seen == [("app/tidy.py", "poetry.lock")]
    assert "1 file(s) left out: renamed or changed only in whitespace" in gh.created[0]["body"]


def test_skipping_over_the_budget_dismisses_an_approval_of_an_earlier_commit(monkeypatch):
    pricey(monkeypatch)
    gh = world()
    prior = gh.seed_approval(OLD_HEAD)
    go(gh, mode=Mode.ON, finder=spying_finder([]))
    assert [review_id for review_id, _ in gh.dismissed] == [prior]


def test_skipping_over_the_budget_leaves_an_approval_alone_when_approvals_are_off(monkeypatch):
    pricey(monkeypatch)
    gh = world()
    gh.seed_approval(OLD_HEAD)
    go(gh, mode=Mode.OBSERVE, finder=spying_finder([]))
    assert gh.dismissed == []


def test_a_model_with_no_known_price_is_reviewed_and_the_review_says_its_cost_was_not_counted(monkeypatch):
    monkeypatch.setattr("sift.run.token_price_usd", lambda *args: None)
    gh = world(config="roles:\n  finder: acme/unknown\n")
    go(gh)
    assert (
        "no price known for acme/unknown, anthropic/claude-haiku-5-5, anthropic/claude-sonnet-5-5,"
        " so their cost was not counted" in gh.created[0]["body"]
    )


def test_a_verifier_call_with_no_known_price_is_named_in_the_review():
    gh = world()

    def factory(budget):
        def answer(model, system, user):
            budget.charge("verifier", "acme/mystery", usd=None)
            return verifier_by_title().answer(model, system, user)

        return FakeModel(answer)

    record_of(gh, [issue(5)], factory=factory)
    assert "no price known for acme/mystery" in gh.created[0]["body"]


KEY = "sk-fake-0123456789abcdef"


def test_a_known_secret_in_a_finding_is_redacted_inline_and_in_the_summary_and_check():
    gh = world()
    leaky = [
        make_candidate(
            "app/db.py", n * 5, title=f"minor {n} {KEY}", body=f"leaks {KEY} here", suggestion=f"x = '{KEY}'"
        )
        for n in range(1, 6)
    ]
    leaky.append(make_candidate("app/db.py", 50, title=f"blocker {KEY}", body=f"token {KEY}"))
    go(gh, leaky, secrets=frozenset({KEY}))

    (review,) = gh.created
    assert review["comments"] and "[redacted]" in review["comments"][0]["body"]
    assert "not posted inline" in review["body"]
    posted = [review["body"], *(c["body"] for c in review["comments"]), *(c["summary"] + c["title"] for c in gh.checks)]
    assert all(KEY not in text for text in posted) and any("[redacted]" in t for t in posted[:1])


def test_secret_values_take_credential_named_variables_and_skip_short_values():
    from sift.render import redact, secret_values

    env = {
        "OPENAI_API_KEY": "sk-openai-longvalue",
        "GH_TOKEN": "ghs_abcdefghij",
        "MY_SECRET_THING": "hush-hush-1",
        "ANTHROPIC_AUTH_TOKEN": "tok-anthropic-1",
        "SHORT_TOKEN": "abc",
        "HOME": "/home/runner-long-path",
    }
    secrets = secret_values(env, ["ghp_extra_token_1", "tiny"])
    assert secrets == {"sk-openai-longvalue", "ghs_abcdefghij", "hush-hush-1", "tok-anthropic-1", "ghp_extra_token_1"}
    assert redact("a sk-openai-longvalue b", secrets) == "a [redacted] b"
