"""Team rules from REVIEW.md: found by their own pass, kept by the verifier, labelled, capped apart, and advisory."""

import pytest
from conftest import make_candidate, make_file, make_finding, make_pr, make_triage, make_verified, sync
from fake_github import FakeGitHub, backend_of, finder_returning, source_file
from fakes import FakeModel

from sift.approval import Mode, evaluate_policy
from sift.config import ApprovalPolicy, ConfigError, ReviewConfig, parse_config
from sift.domain import Category, Confirmed, Coverage, Rejected, Severity
from sift.finder import instructions
from sift.harness import plan_tasks
from sift.merge import merge_candidates
from sift.render import check_output, finding_text
from sift.run import Settings, Trigger, run
from sift.threads import earlier_thread
from sift.triage import fingerprint_marker, triage
from sift.verify import parse_verdict, rule_names

RULES = """# Review rules

## Domain objects never import infrastructure
Modules under `domain/` must not import from `infra/`.
"""
URL = "https://github.com/o/r/pull/1"
RULE = "Domain objects never import infrastructure"
FILE = "from infra.db import session\n\nclass Order:\n    pass\n"
ANSWER = {
    "verdict": "confirmed",
    "severity": "minor",
    "category": "rule",
    "confidence": 0.9,
    "evidence": "from infra.db import session",
    "reason": "domain imports infra",
    "rule": RULE,
}


def test_a_rules_pass_runs_only_when_the_base_branch_has_a_review_md():
    assert "rules" not in [t.name for t in plan_tasks(parse_config(None), URL)]
    rules_task = plan_tasks(parse_config(None, RULES), URL)[-1]
    assert rules_task.name == "rules" and RULE in instructions(rules_task)


def test_a_finding_that_cites_a_real_rule_is_confirmed_with_the_rule_name():
    verdict = parse_verdict({**ANSWER, "rule": "  **domain objects never IMPORT infrastructure** "}, FILE, RULES)
    assert isinstance(verdict, Confirmed) and verdict.category is Category.RULE
    assert verdict.rule == RULE


@pytest.mark.parametrize(
    "rule",
    [
        None,
        "",
        "Services are stateless",
        "domain",
        "import",
        "Review rules",
        "Modules under `domain/` must not import from `infra/`.",
        "Domain objects never import",
    ],
)
def test_a_rule_finding_without_a_rule_from_review_md_is_rejected(rule):
    verdict = parse_verdict({**ANSWER, "rule": rule}, FILE, RULES)
    assert isinstance(verdict, Rejected) and verdict.kind == "unsure"
    assert isinstance(parse_verdict(ANSWER, FILE, ""), Rejected)


def test_a_defect_that_also_names_a_rule_stays_a_defect():
    verdict = parse_verdict({**ANSWER, "category": "logic"}, FILE, RULES)
    assert isinstance(verdict, Confirmed) and verdict.rule is None


def rule_item(i: int, severity=Severity.MINOR):
    return make_verified(
        severity=severity,
        category=Category.RULE,
        rule=RULE,
        path=f"domain/r{i}.py",
        start=i,
        evidence=f"import infra_{i}",
        title=f"Rule hit {i}",
        body=f"distinct{i} words{i}",
    )


def bug_item(i: int, severity=Severity.MAJOR):
    return make_verified(
        severity=severity,
        path=f"app/b{i}.py",
        start=i,
        evidence=f"bug_{i}()",
        title=f"Bug {i}",
        body=f"other{i} text{i}",
    )


def test_rule_findings_have_their_own_cap_and_never_push_out_a_bug():
    rules = [rule_item(i, Severity.BLOCKER) for i in range(1, 5)]
    bugs = [bug_item(i) for i in range(1, 3)]
    result = triage(rules + bugs, ReviewConfig(max_inline_findings=2, max_rule_findings=1), set(), set())
    assert [f.rule for f in result.inline] == [None, None, RULE]
    assert len(result.summary) == 3 and all(f.rule == RULE for f in result.summary)


def test_rule_findings_post_even_below_min_severity():
    result = triage([rule_item(1, Severity.NIT)], ReviewConfig(), set(), set())
    assert len(result.inline) == 1


def test_a_rule_finding_is_labelled_and_the_label_survives_a_round_trip_through_its_thread():
    finding = make_finding(Severity.MINOR, rule=RULE, title="Order imports the session")
    body = finding_text(finding, dismissible=True)
    assert body.startswith(f"**Minor** · Rule: {RULE} · Order imports the session")
    node = {
        "databaseId": 1,
        "body": body + "\n" + fingerprint_marker("a" * 12),
        "diffHunk": "",
        "originalCommit": {"oid": "c"},
    }
    raw = {"id": "T", "path": "domain/order.py", "line": 1, "comments": {"nodes": [node]}}
    assert earlier_thread(raw, "open").rule


def test_a_defect_titled_like_a_rule_cannot_pass_for_one():
    body = finding_text(make_finding(Severity.MAJOR, title="Rule: anything"), dismissible=True)
    node = {
        "databaseId": 1,
        "body": body + "\n" + fingerprint_marker("a" * 12),
        "diffHunk": "",
        "originalCommit": {"oid": "c"},
    }
    raw = {"id": "T", "path": "app/x.py", "line": 1, "comments": {"nodes": [node]}}
    assert not earlier_thread(raw, "open").rule


def test_rule_findings_block_neither_approval_nor_the_check_unless_rules_block_is_on():
    blocker_rule = make_finding(Severity.BLOCKER, rule=RULE)
    triaged = make_triage(
        inline=[blocker_rule], carried=[make_finding(Severity.BLOCKER, rule=RULE, fingerprint="f" * 12)]
    )
    args = dict(
        pr=make_pr(),
        files=["domain/order.py"],
        triage=triaged,
        policy=ApprovalPolicy(),
        bot_login="sift[bot]",
        coverage=Coverage(),
    )
    assert evaluate_policy(**args).passed
    assert not evaluate_policy(**args, rules_block=True).passed
    assert check_output(triaged, Severity.BLOCKER, Coverage()).conclusion == "neutral"
    assert check_output(triaged, Severity.BLOCKER, Coverage(), rules_block=True).conclusion == "failure"


def test_review_config_reads_the_rule_settings_and_rejects_bad_values():
    cfg = parse_config("review:\n  max_rule_findings: 1\n  rules_block: true\n")
    assert (cfg.review.max_rule_findings, cfg.review.rules_block) == (1, True)
    with pytest.raises(ConfigError):
        parse_config("review:\n  rules_block: sometimes\n")


@pytest.mark.parametrize(
    "rules_block, conclusion, event", [(False, "neutral", "APPROVE"), (True, "failure", "COMMENT")]
)
def test_end_to_end_a_rule_finding_posts_labelled_and_blocks_only_when_rules_block(rules_block, conclusion, event):
    patch = "@@ -1,60 +1,60 @@\n" + "\n".join(f"+do_thing_{n}()" for n in range(1, 61))
    config = f"review:\n  rules_block: {str(rules_block).lower()}\n"
    gh = FakeGitHub(
        make_pr(),
        [make_file("app/db.py", patch)],
        texts={"app/db.py": source_file(), ".sift.yml": config, "REVIEW.md": RULES},
    )

    def verifier(model, system, user):
        assert RULE in user
        return {**ANSWER, "severity": "blocker", "evidence": "do_thing_7()"}

    candidate = make_candidate("app/db.py", 7, title="Imports infra", lens="rules")
    sync(run)(
        gh,
        Trigger(7, manual=False),
        Settings(Mode.ON, bot_login="sift[bot]", github_token="tok"),
        backend_of(lambda budget: FakeModel(verifier), finder_returning([candidate])),
    )
    (review,) = gh.created
    (comment,) = review["comments"]
    assert comment["body"].startswith(f"**Blocker** · Rule: {RULE} · Imports infra")
    assert gh.checks[0]["conclusion"] == conclusion and review["event"] == event


def test_html_comments_in_review_md_never_reach_the_models():
    cfg = parse_config(None, "<!-- example:\n## Not a rule\n-->\n## Real rule\nDo it.")
    assert cfg.guidance == "## Real rule\nDo it."


def test_this_repositorys_review_md_gives_rules_and_hides_its_examples():
    from pathlib import Path

    guidance = parse_config(None, (Path(__file__).parent.parent / "REVIEW.md").read_text()).guidance
    assert "## Third-party actions are pinned" in guidance
    assert "Aggregates" not in guidance and "<!--" not in guidance
    names = set(rule_names(guidance).values())
    assert len(names) == 15 and "Jobs have a timeout" in names and "Python" not in names


def test_a_bug_pass_finding_the_verifier_calls_a_rule_still_posts_and_blocks_as_a_defect():
    patch = "@@ -1,60 +1,60 @@\n" + "\n".join(f"+do_thing_{n}()" for n in range(1, 61))
    gh = FakeGitHub(make_pr(), [make_file("app/db.py", patch)], texts={"app/db.py": source_file(), "REVIEW.md": RULES})

    def steered(model, system, user):
        return {**ANSWER, "severity": "blocker", "evidence": "do_thing_7()"}

    candidate = make_candidate("app/db.py", 7, title="Drops the write", lens="logic+security")
    sync(run)(
        gh,
        Trigger(7, manual=False),
        Settings(Mode.ON, bot_login="sift[bot]", github_token="tok"),
        backend_of(lambda budget: FakeModel(steered), finder_returning([candidate])),
    )
    (review,) = gh.created
    (comment,) = review["comments"]
    assert comment["body"].startswith("**Blocker** · Drops the write")
    assert gh.checks[0]["conclusion"] == "failure" and review["event"] == "COMMENT"


def test_only_the_rules_pass_raises_rule_candidates_even_when_split_by_area():
    assert make_candidate(lens="rules").from_rules_pass and make_candidate(lens="rules@src/api").from_rules_pass
    assert not make_candidate(lens="logic").from_rules_pass and not make_candidate(lens="logic+rules").from_rules_pass


def test_when_a_bug_and_a_rule_report_merge_the_bug_leads():
    bug = make_candidate("app/db.py", 7, title="Drops write", body="the write is lost here", confidence=3)
    rule = make_candidate(
        "app/db.py", 7, title="Drops write", body="the write is lost here", lens="rules", confidence=9
    )
    (merged,) = merge_candidates([rule, bug])
    assert merged.lens == "logic"

    blocker_rule = make_verified(severity=Severity.BLOCKER, category=Category.RULE, rule=RULE, lens="rules")
    minor_bug = make_verified(severity=Severity.MINOR)
    (finding,) = triage([blocker_rule, minor_bug], ReviewConfig(), set(), set()).inline
    assert finding.rule is None and finding.blocks(rules_block=False)
