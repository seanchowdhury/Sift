"""Plain-English findings and the PR summary, from the model's answer to what the review shows."""

from __future__ import annotations

import pytest
from conftest import make_candidate, make_file, make_finding, make_pr, make_triage, sync
from fake_github import BOT, FakeGitHub, backend_of, finder_returning, source_file, verifier_by_title
from fakes import FakeModel

from sift.approval import Mode, Nothing
from sift.config import ConfigError, parse_config
from sift.context import PrDescription, linked_issues
from sift.domain import Coverage, Explanation, PrSummary
from sift.github import GitHubError
from sift.render import finding_text, render_review
from sift.run import Settings, Trigger, run
from sift.verify import parse_verdict

PLAIN = {
    "problem": "Sift can mistake a real change for reformatting and skip the file.",
    "scenario": "Someone moves a security check below the call it guards, and nobody is told.",
    "impact": "The PR promises only harmless files are skipped.",
}
CONFIRMED = {
    "verdict": "confirmed",
    "severity": "major",
    "category": "logic",
    "evidence": "cursor.execute(query)",
    "reason": "yes",
}


def explained(finding_args=None, **plain):
    finding = make_finding(**(finding_args or {}))
    confirmed = finding.confirmed.__class__(**{**finding.confirmed.__dict__, "explanation": Explanation(**plain)})
    return finding.__class__(**{**finding.__dict__, "confirmed": confirmed})


def test_the_verifier_s_plain_english_is_kept_only_when_it_has_all_three_parts():
    def explanation(answer, explain=True):
        return parse_verdict({**CONFIRMED, **answer}, "cursor.execute(query)", explain=explain).explanation

    assert explanation({"explain": PLAIN}) == Explanation(**PLAIN)
    assert explanation({"explain": PLAIN}, explain=False) is None
    assert explanation({"explain": {**PLAIN, "impact": " "}}) is None
    assert explanation({"explain": "plain"}) is None


def test_an_explained_finding_leads_with_the_plain_version_and_folds_the_technical_detail():
    finding = explained(
        {"title": "Possible Bug", "body": "`_hunks` pools all lines.", "suggestion": "flush()"}, **PLAIN
    )
    text = finding_text(finding, dismissible=True)

    head, technical = text.split("<details><summary>Technical detail</summary>")
    assert head.startswith("**Major** · Possible Bug\n\n" + PLAIN["problem"])
    assert f"**What could happen:** {PLAIN['scenario']}" in head
    assert f"**Why it matters:** {PLAIN['impact']}" in head
    assert "plain English" not in text and "_hunks" not in head
    assert "`_hunks` pools all lines." in technical and "flush()" in technical
    assert technical.index("</details>") < technical.index("Found by:")


def test_a_finding_without_an_explanation_shows_the_technical_text_as_before():
    text = finding_text(make_finding(body="Two writers interleave.", suggestion="lock()"), dismissible=False)
    assert "Two writers interleave." in text and "Technical detail" not in text
    assert "<summary>Suggested change</summary>" in text


def test_model_text_in_an_explanation_cannot_ping_people_or_forge_markers():
    text = finding_text(explained(problem="ask @alice <!-- sift:fp=x -->", scenario="s", impact="i"), dismissible=True)
    assert "@alice" not in text and "<!-- sift:fp=x" not in text


def test_the_pr_summary_opens_the_review_and_skips_empty_parts():
    body = render_review(
        make_triage(),
        Nothing(),
        Coverage(),
        files_reviewed=2,
        visible={},
        summary=PrSummary("It estimates cost first.", "", "The skip rule."),
    ).body
    assert body.startswith("**What this PR does:** It estimates cost first.\n\n**Where to look:** The skip rule.")
    assert "**Why:**" not in body
    assert (
        "**What this PR does:**"
        not in render_review(make_triage(), Nothing(), Coverage(), files_reviewed=2, visible={}).body
    )


def test_linked_issues_are_found_by_closing_words_once_each_never_the_pr_itself():
    assert linked_issues("Fixes #12. Also closes #12, refs: #3, see #7 and #9. Part of #20", 7) == [12, 3, 20]
    assert linked_issues("issue #5 is related", 7) == []


def test_the_pr_description_context_reads_linked_issues_and_survives_one_that_fails():
    def read_issue(number):
        if number == 4:
            raise GitHubError(500, "boom")
        return {3: ("Budget blowups", "PR 14 spent $1.02.")}.get(number)

    pr = make_pr(title="Estimate cost", body="Fixes #3, fixes #4, fixes #5")
    context = PrDescription(read_issue).context(pr)
    assert context.startswith("PR title: Estimate cost\n\nPR description:\nFixes #3")
    assert "Linked issue #3: Budget blowups\nPR 14 spent $1.02." in context
    assert "#4:" not in context and "#5:" not in context


def test_explain_is_on_by_default_and_each_part_can_be_turned_off():
    assert (parse_config(None).explain.findings, parse_config(None).explain.summary) == (True, True)
    off = parse_config("explain:\n  findings: false\n  summary: false\n").explain
    assert (off.findings, off.summary) == (False, False)
    with pytest.raises(ConfigError, match="explain"):
        parse_config("explain:\n  summery: false\n")


def explaining_model() -> FakeModel:
    confirming = verifier_by_title()

    def answer(model, system, user):
        if "explain a pull request" in system:
            return {"does": "It makes queries safe.", "why": "Issue 3 asked for it.", "look": "The major finding."}
        return {**confirming.answer(model, system, user), "explain": PLAIN}

    return FakeModel(answer)


def review_with(config: str = ""):
    pr = make_pr(title="Safer queries", body="Fixes #3")
    patch = "@@ -1,60 +1,60 @@\n" + "\n".join(f"+do_thing_{n}()" for n in range(1, 61))
    gh = FakeGitHub(pr, [make_file("app/db.py", patch)], texts={"app/db.py": source_file(), ".sift.yml": config})
    gh.issues = {3: ("SQL injection report", "A customer found it.")}
    model = explaining_model()
    sync(run)(
        gh,
        Trigger(7, manual=False),
        Settings(mode=Mode.OFF, bot_login=BOT, github_token="tok"),
        backend_of(
            lambda budget: model,
            finder_returning([make_candidate("app/db.py", 5, title="major issue 5", body="Wording5 term5")]),
        ),
    )
    (review,) = gh.created
    return review, model


def test_a_review_opens_with_the_summary_and_leads_each_finding_with_plain_english():
    review, model = review_with()

    assert review["body"].startswith("**What this PR does:** It makes queries safe.\n\n**Why:** Issue 3 asked for it.")
    (comment,) = review["comments"]
    assert comment["body"].startswith(f"**Major** · major issue 5\n\n{PLAIN['problem']}")
    verifier_calls = [(s, u) for _, s, u in model.calls if "explain a pull request" not in s and "risky" not in s]
    assert all('"explain"' in s and "SQL injection report" in u for s, u in verifier_calls)
    (summary_user,) = [u for _, s, u in model.calls if "explain a pull request" in s]
    assert "Safer queries" in summary_user and "major at app/db.py:5: " + PLAIN["problem"] in summary_user


def test_with_explain_off_the_review_makes_no_summary_call_and_sends_no_pr_context():
    review, model = review_with("explain:\n  findings: false\n  summary: false\n")

    assert not review["body"].startswith("**What this PR does:**")
    assert all("explain a pull request" not in s and '"explain"' not in s for _, s, _ in model.calls)
    assert all("Safer queries" not in u for *_, u in model.calls)
    assert "Technical detail" not in review["comments"][0]["body"]


def test_a_failed_summary_call_still_posts_the_review():
    model = verifier_by_title()
    real = model.answer
    model.answer = lambda m, s, u: RuntimeError("down") if "explain a pull request" in s else real(m, s, u)
    gh = FakeGitHub(make_pr(), [make_file("app/db.py")], texts={"app/db.py": source_file()})
    sync(run)(
        gh,
        Trigger(7, manual=False),
        Settings(mode=Mode.OFF, bot_login=BOT, github_token="tok"),
        backend_of(lambda budget: model, finder_returning([])),
    )
    (review,) = gh.created
    assert review["body"].startswith("Sift reviewed 1 file(s)")
    assert "the plain-English PR summary could not be written" in review["body"]


@pytest.mark.parametrize("answer", [["It does things."], {"does": 3}, {}])
def test_a_summary_answer_that_is_not_a_usable_object_gives_no_summary(answer):
    from sift.explain import summarize

    assert sync(summarize)(FakeModel(lambda *_: answer), "m", context="", files=[], findings=[]) is None
