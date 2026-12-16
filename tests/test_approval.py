import itertools

import pytest
from conftest import make_finding, make_pr, make_triage, sync
from fakes import fixed

from sift.approval import (
    Approve,
    Dismiss,
    Intent,
    KeepApproval,
    Mode,
    Nothing,
    PolicyResult,
    PriorApproval,
    ReuseFacts,
    ReuseOutcome,
    WouldApprove,
    WouldNotApprove,
    approval_marker,
    classify_intent,
    decide,
    evaluate_policy,
    find_prior,
    normalize_diff,
    parse_intent,
    parse_reuse_rule,
    reuse_outcome,
    withdrawn_marker,
)
from sift.config import ApprovalPolicy
from sift.domain import Coverage, Severity

BOT = "sift-app[bot]"


@pytest.mark.parametrize(
    "value, mode",
    [
        ("on", Mode.ON),
        ("ON", Mode.ON),
        (" observe ", Mode.OBSERVE),
        ("off", Mode.OFF),
        ("true", Mode.OFF),
        ("yes", Mode.OFF),
        ("1", Mode.OFF),
        ("", Mode.OFF),
        (None, Mode.OFF),
        ("onn", Mode.OFF),
    ],
)
def test_only_observe_and_on_enable_anything(value, mode):
    assert Mode.parse(value) is mode


class TestReuseRuleGrammar:
    def facts(self, diff, passed=True):
        return ReuseFacts(diff, passed)

    def test_default_rule(self):
        rule = parse_reuse_rule("diff <= same_intent AND review = pass")
        assert rule(self.facts(Intent.IDENTICAL)) and rule(self.facts(Intent.SAME_INTENT))
        assert not rule(self.facts(Intent.SMALL_EXTENSION))
        assert not rule(self.facts(Intent.NEW))
        assert not rule(self.facts(Intent.IDENTICAL, passed=False))

    @pytest.mark.parametrize(
        "text, intent, expected",
        [
            ("diff = identical", Intent.IDENTICAL, True),
            ("diff == identical", Intent.SAME_INTENT, False),
            ("diff < small_extension", Intent.SAME_INTENT, True),
            ("diff < small_extension", Intent.SMALL_EXTENSION, False),
            ("diff >= small_extension", Intent.NEW, True),
            ("diff > same_intent", Intent.SAME_INTENT, False),
            ("diff != new", Intent.NEW, False),
            ("DIFF <= Small_Extension", Intent.SMALL_EXTENSION, True),
        ],
    )
    def test_comparisons(self, text, intent, expected):
        assert parse_reuse_rule(text)(self.facts(intent)) is expected

    def test_review_conditions(self):
        assert parse_reuse_rule("review = pass")(self.facts(Intent.NEW, True))
        assert not parse_reuse_rule("review = pass")(self.facts(Intent.NEW, False))
        assert parse_reuse_rule("review = fail")(self.facts(Intent.NEW, False))
        assert parse_reuse_rule("review != pass")(self.facts(Intent.NEW, False))

    def test_and_binds_tighter_than_or_and_parentheses_group(self):
        flat = parse_reuse_rule("diff = identical OR diff = new AND review = pass")
        assert flat(self.facts(Intent.IDENTICAL, passed=False))
        assert not flat(self.facts(Intent.NEW, passed=False))
        grouped = parse_reuse_rule("(diff = identical OR diff = new) AND review = pass")
        assert not grouped(self.facts(Intent.IDENTICAL, passed=False))
        assert grouped(self.facts(Intent.NEW, passed=True))

    @pytest.mark.parametrize(
        "text",
        [
            "",
            "   ",
            "diff",
            "diff <=",
            "diff <= banana",
            "review = maybe",
            "review <= pass",
            "size <= 3",
            "diff <= same_intent AND",
            "(diff <= same_intent",
            "diff <= same_intent)",
            "diff <= same_intent review = pass",
            "diff <= same_intent; DROP",
            "AND diff = new",
        ],
    )
    def test_bad_rules_are_rejected(self, text):
        with pytest.raises(ValueError):
            parse_reuse_rule(text)


def policy_inputs(**policy_args):
    return dict(
        pr=make_pr(),
        files=["src/app.py"],
        triage=make_triage(),
        policy=ApprovalPolicy(**policy_args),
        bot_login=BOT,
        coverage=Coverage(),
    )


def evaluate(**overrides):
    args = policy_inputs(**overrides.pop("policy", {}))
    args.update(overrides)
    return evaluate_policy(**args)


class TestPolicy:
    def test_clean_small_pr_passes(self):
        result = evaluate()
        assert result.passed and result.reasons == ()

    def test_finding_at_max_severity_or_above_fails_but_below_passes(self):
        policy = {"max_severity": Severity.MAJOR}
        assert not evaluate(policy=policy, triage=make_triage(inline=[make_finding(Severity.MAJOR)])).passed
        assert not evaluate(policy=policy, triage=make_triage(summary=[make_finding(Severity.BLOCKER)])).passed
        assert evaluate(policy=policy, triage=make_triage(inline=[make_finding(Severity.MINOR)])).passed

    def test_earlier_findings_still_present_count_as_survivors(self):
        carried = make_triage(carried=[make_finding(Severity.BLOCKER)])
        assert not evaluate(triage=carried).passed

    def test_earlier_findings_still_open_block_by_severity_and_count_once_per_fingerprint(self):
        policy = {"max_severity": Severity.MAJOR}
        open_ones = {"aaaaaaaaaaaa": Severity.MAJOR, "bbbbbbbbbbbb": Severity.MINOR}
        result = evaluate(policy=policy, still_open=open_ones)
        assert result.reasons == ("1 finding(s) at major or above (1 still open from an earlier review)",)
        assert evaluate(policy=policy, still_open={"bbbbbbbbbbbb": Severity.MINOR}).passed

        again = make_triage(carried=[make_finding(Severity.BLOCKER, fingerprint="aaaaaaaaaaaa")])
        assert evaluate(policy=policy, triage=again, still_open=open_ones).reasons == (
            "1 finding(s) at major or above (1 still open from an earlier review)",
        )

    def test_new_and_earlier_findings_are_added_together(self):
        result = evaluate(
            triage=make_triage(inline=[make_finding(Severity.MAJOR, fingerprint="n" * 12)]),
            still_open={"aaaaaaaaaaaa": Severity.MAJOR},
        )
        assert result.reasons == ("2 finding(s) at minor or above (1 still open from an earlier review)",)

    def test_unreadable_threads_make_the_review_incomplete(self):
        result = evaluate(coverage=Coverage(threads_unreadable=True))
        assert result.reasons == ("review incomplete: earlier review threads could not be read",)

    def test_dismissed_findings_do_not_block(self):
        assert evaluate(triage=make_triage(dismissed=3)).passed

    def test_lines_changed_over_the_limit_fails_and_none_means_unlimited(self):
        big = make_pr(additions=150, deletions=51)
        assert not evaluate(pr=big).passed
        assert evaluate(pr=make_pr(additions=150, deletions=50)).passed
        assert evaluate(pr=big, policy={"max_lines_changed": None}).passed

    def test_file_outside_allowed_paths_fails(self):
        policy = {"allowed_paths": ("src/**",)}
        assert evaluate(policy=policy, files=["src/a.py", "src/b/c.py"]).passed
        result = evaluate(policy=policy, files=["src/a.py", "scripts/x.sh"])
        assert not result.passed and "scripts/x.sh" in result.reasons[0]

    @pytest.mark.parametrize(
        "path",
        [".github/workflows/ci.yml", ".sift.yml", "REVIEW.md", "docs/CODEOWNERS", ".pr_agent.toml", "infra/main.tf"],
    )
    def test_protected_paths_fail_builtin_and_repo_defined(self, path):
        assert not evaluate(files=["src/a.py", path], policy={"protected_paths": ("infra/**",)}).passed

    def test_author_must_be_in_allowed_authors_when_set(self):
        policy = {"allowed_authors": ("Alice",)}
        assert evaluate(policy=policy).passed
        assert not evaluate(policy=policy, pr=make_pr(author="mallory")).passed

    def test_required_labels_must_all_be_present(self):
        policy = {"required_labels": ("ready", "safe")}
        assert not evaluate(policy=policy, pr=make_pr(labels=("ready",))).passed
        assert evaluate(policy=policy, pr=make_pr(labels=("safe", "ready", "x"))).passed

    def test_sifts_own_pull_requests_are_never_approved(self):
        assert not evaluate(pr=make_pr(author=BOT.upper())).passed

    @pytest.mark.parametrize(
        "coverage",
        [
            Coverage(failed_passes=1),
            Coverage(unreviewed_files=("big.py",)),
            Coverage(budget_exhausted=True),
            Coverage(verifier_errors=1),
        ],
    )
    def test_incomplete_review_fails(self, coverage):
        result = evaluate(coverage=coverage)
        assert not result.passed and result.reasons[0].startswith("review incomplete")

    def test_every_failing_condition_is_reported_not_just_the_first(self):
        result = evaluate(
            pr=make_pr(author=BOT, additions=500),
            files=[".sift.yml"],
            triage=make_triage(inline=[make_finding(Severity.BLOCKER)]),
            coverage=Coverage(failed_passes=1),
        )
        assert len(result.reasons) == 5


PASS, FAIL = PolicyResult(True, ()), PolicyResult(False, ("a reason",))
APPROVED = PriorApproval(11, "a" * 40, "approved")
STALE = PriorApproval(11, "a" * 40, "stale")
WITHDRAWN = PriorApproval(11, "a" * 40, "withdrawn")
ALLOWED = ReuseOutcome(True, Intent.SAME_INTENT, True)
DENIED = ReuseOutcome(True, Intent.NEW, False)
GONE = ReuseOutcome(False, Intent.NEW, False)


class TestDecide:
    def test_off_does_nothing_whatever_else_is_true(self):
        for policy, prior, reuse in itertools.product(
            [PASS, FAIL], [None, APPROVED, STALE, WITHDRAWN], [None, ALLOWED, DENIED, GONE]
        ):
            assert decide(Mode.OFF, policy, prior, reuse) == Nothing()

    def test_observe_only_reports_and_ignores_earlier_approvals(self):
        for prior, reuse in itertools.product([None, APPROVED, STALE, WITHDRAWN], [None, ALLOWED, DENIED, GONE]):
            assert isinstance(decide(Mode.OBSERVE, PASS, prior, reuse), WouldApprove)
            assert decide(Mode.OBSERVE, FAIL, prior, reuse) == WouldNotApprove(FAIL.reasons)

    def test_on_without_an_earlier_approval_approves_only_when_the_policy_passes(self):
        assert isinstance(decide(Mode.ON, PASS, None, None), Approve)
        assert decide(Mode.ON, FAIL, None, None) == WouldNotApprove(FAIL.reasons)

    @pytest.mark.parametrize("reuse", [None, ALLOWED, DENIED, GONE])
    def test_a_pr_that_needs_a_person_is_never_approved_and_loses_a_live_approval(self, reuse):
        human = PolicyResult(False, ("high risk",), human_required=True)
        assert decide(Mode.ON, human, None, reuse) == WouldNotApprove(("high risk",))
        assert decide(Mode.ON, human, STALE, reuse) == WouldNotApprove(("high risk",))
        assert decide(Mode.ON, human, APPROVED, reuse) == Dismiss(APPROVED.review_id, "high risk")

    @pytest.mark.parametrize("prior", [APPROVED, STALE])
    def test_on_keeps_an_earlier_approval_when_the_reuse_rule_allows_it(self, prior):
        assert isinstance(decide(Mode.ON, PASS, prior, ALLOWED), KeepApproval)

    @pytest.mark.parametrize("prior", [APPROVED, STALE])
    def test_on_dismisses_when_the_reuse_rule_denies_it_and_never_approves_the_new_head(self, prior):
        for policy in (PASS, FAIL):
            action = decide(Mode.ON, policy, prior, DENIED)
            assert action == Dismiss(prior.review_id, action.reason)

    @pytest.mark.parametrize("prior", [APPROVED, STALE])
    def test_approved_commit_gone_dismisses_even_if_the_rule_would_allow(self, prior):
        gone_but_allowed = ReuseOutcome(False, Intent.IDENTICAL, True)
        assert isinstance(decide(Mode.ON, PASS, prior, gone_but_allowed), Dismiss)
        assert isinstance(decide(Mode.ON, PASS, prior, GONE), Dismiss)

    @pytest.mark.parametrize("prior", [APPROVED, STALE])
    def test_no_reuse_answer_fails_safe_to_dismiss(self, prior):
        assert isinstance(decide(Mode.ON, PASS, prior, None), Dismiss)

    def test_after_sift_withdrew_an_approval_it_never_approves_again(self):
        for policy, reuse in itertools.product([PASS, FAIL], [None, ALLOWED, DENIED, GONE]):
            action = decide(Mode.ON, policy, WITHDRAWN, reuse)
            assert isinstance(action, WouldNotApprove) and "person must approve" in action.reasons[0]


class TestReuseOutcome:
    def test_the_rule_sees_the_intent_and_whether_this_review_passed(self):
        rule = parse_reuse_rule("diff <= same_intent AND review = pass")
        assert reuse_outcome(rule, commit_present=True, intent=Intent.SAME_INTENT, review_passed=True).allowed
        assert not reuse_outcome(rule, commit_present=True, intent=Intent.SAME_INTENT, review_passed=False).allowed
        assert not reuse_outcome(rule, commit_present=True, intent=Intent.SMALL_EXTENSION, review_passed=True).allowed


def review(id, state, body="", login=BOT):
    return {"id": id, "state": state, "body": body, "user": {"login": login}}


class TestFindPrior:
    def test_no_markers_means_no_prior(self):
        assert find_prior([review(1, "APPROVED", "lgtm", login="human"), review(2, "COMMENTED", "x")], BOT) is None

    def test_finds_the_latest_approval_by_marker(self):
        reviews = [
            review(1, "APPROVED", approval_marker("a" * 40)),
            review(2, "COMMENTED", "no marker"),
            review(5, "APPROVED", approval_marker("b" * 40)),
        ]
        assert find_prior(reviews, BOT) == PriorApproval(5, "b" * 40, "approved")

    def test_github_dismissal_makes_it_stale_not_withdrawn(self):
        assert find_prior([review(3, "DISMISSED", approval_marker("a" * 40))], BOT).state == "stale"

    def test_a_later_withdrawn_marker_ends_it_for_good(self):
        reviews = [review(3, "DISMISSED", approval_marker("a" * 40)), review(4, "COMMENTED", withdrawn_marker(3))]
        assert find_prior(reviews, BOT) == PriorApproval(3, "a" * 40, "withdrawn")

    def test_markers_from_other_users_are_ignored(self):
        forged = review(9, "APPROVED", approval_marker("f" * 40), login="mallory")
        assert find_prior([forged], BOT) is None
        assert find_prior([forged, review(2, "APPROVED", approval_marker("a" * 40))], BOT).commit == "a" * 40

    def test_a_forged_withdrawn_marker_from_another_user_does_not_count(self):
        reviews = [
            review(3, "APPROVED", approval_marker("a" * 40)),
            review(4, "COMMENTED", withdrawn_marker(3), login="mallory"),
        ]
        assert find_prior(reviews, BOT).state == "approved"

    def test_comment_state_reviews_never_count_as_approvals(self):
        assert find_prior([review(3, "COMMENTED", approval_marker("a" * 40))], BOT) is None


class TestIntent:
    def test_normalize_ignores_blob_hash_lines(self):
        a = "diff --git a/x b/x\nindex 111..222 100644\n--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n"
        b = a.replace("111..222", "333..444")
        assert normalize_diff(a) == normalize_diff(b)

    @pytest.mark.parametrize(
        "answer, intent",
        [
            ({"intent": "same_intent"}, Intent.SAME_INTENT),
            ({"intent": "SMALL_EXTENSION", "reason": "x"}, Intent.SMALL_EXTENSION),
            ({"intent": "new"}, Intent.NEW),
            ({"intent": "identical"}, Intent.NEW),
            ({"intent": "banana"}, Intent.NEW),
            ({"intent": 3}, Intent.NEW),
            ({}, Intent.NEW),
            (None, Intent.NEW),
        ],
    )
    def test_parse_intent_treats_anything_unreadable_as_new(self, answer, intent):
        assert parse_intent(answer) is intent

    @sync
    async def test_identical_diffs_need_no_model_call_and_no_delta(self):
        model = fixed({"intent": "new"})
        fetched = []
        intent = await classify_intent(
            model,
            "m",
            earlier_pr_diff="index 1..2\n+a",
            head_pr_diff="index 3..4\n+a",
            fetch_delta=lambda: fetched.append(1),
        )
        assert intent is Intent.IDENTICAL and model.calls == [] and fetched == []

    @sync
    async def test_changed_diffs_ask_the_model_with_diffs_only(self):
        model = fixed({"intent": "same_intent"})
        intent = await classify_intent(
            model,
            "sum/model",
            earlier_pr_diff="+old line",
            head_pr_diff="+new line",
            fetch_delta=lambda: "-old line\n+new line",
        )
        assert intent is Intent.SAME_INTENT
        ((name, system, user),) = model.calls
        assert model.roles == ["summarizer"]
        assert name == "sum/model" and "untrusted" in system
        assert "+old line" in user and "-old line\n+new line" in user

    @sync
    @pytest.mark.parametrize(
        "earlier, head, delta",
        [
            (None, "+x", "+x"),
            ("+x", None, "+x"),
            ("+a", "+b", None),
            ("+a", "+b", "x" * 70_000),
        ],
    )
    async def test_missing_or_oversized_diffs_are_new_without_a_model_call(self, earlier, head, delta):
        model = fixed({"intent": "same_intent"})
        intent = await classify_intent(
            model, "m", earlier_pr_diff=earlier, head_pr_diff=head, fetch_delta=lambda: delta
        )
        assert intent is Intent.NEW and model.calls == []

    @sync
    async def test_model_failure_or_garbage_is_new(self):
        for answer in (RuntimeError("503"), {"intent": "maybe"}, {}):
            intent = await classify_intent(
                fixed(answer), "m", earlier_pr_diff="+a", head_pr_diff="+b", fetch_delta=lambda: "+b"
            )
            assert intent is Intent.NEW
