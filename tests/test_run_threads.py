"""Resolving Sift's own earlier threads across pushes, end to end through `run`."""

from __future__ import annotations

from conftest import make_candidate, make_file, make_pr, sync
from fake_github import BOT, FakeGitHub, backend_of, finder_returning, source_file, verifier_by_title
from fakes import FakeModel

from sift.__main__ import format_dry_run
from sift.approval import Mode
from sift.llm import BudgetExceeded
from sift.run import RunResult, Settings, Trigger, run

PATCH = "@@ -1,60 +1,60 @@\n" + "\n".join(f"+do_thing_{n}()" for n in range(1, 61))
OLD_HEAD = "c" * 40
NEW_HEAD = "d" * 40
NEWER_HEAD = "f" * 40
TOUCHES_DB = "diff --git a/app/db.py b/app/db.py\n--- a/app/db.py\n+++ b/app/db.py\n"
TOUCHES_OTHER = "diff --git a/README.md b/README.md\n"
FIXED_SOURCE = source_file().replace("do_thing_5()", "safe_thing_5()")


def blocker(line: int = 5):
    return make_candidate("app/db.py", line, title=f"blocker issue {line}", body=f"Wording{line} word{line}")


def recheck_model(status: str = "fixed", evidence: str = "safe_thing_5()", calls: list | None = None) -> FakeModel:
    """Answers verification like `verifier_by_title`, and a recheck with the given status."""
    verify = verifier_by_title().answer

    def answer(model, system, user):
        if "recheck whether" in system:
            return {"status": status, "evidence": evidence, "reason": "the query is parameterized now"}
        return verify(model, system, user)

    return FakeModel(answer)


def rechecks(model: FakeModel) -> int:
    return sum("recheck whether" in system for _, system, _ in model.calls)


def first_push(**kw) -> FakeGitHub:
    """Push 1 at OLD_HEAD: the finder raises one blocker on line 5 and Sift posts it."""
    gh = FakeGitHub(
        make_pr(head_sha=OLD_HEAD),
        [make_file("app/db.py", PATCH)],
        texts={"app/db.py": source_file(), ".sift.yml": "review:\n  max_inline_findings: 3\n"},
        **kw,
    )
    push(gh, [blocker()])
    assert len(gh.thread_ids()) == 1 and gh.created[0]["event"] == "COMMENT"
    return gh


def push(
    gh,
    candidates=(),
    *,
    head=OLD_HEAD,
    text=None,
    diff=TOUCHES_DB,
    model=None,
    mode=Mode.ON,
    dry_run=False,
) -> RunResult:
    """A new push: a new head, optionally new file text, and what compare says changed since OLD_HEAD."""
    gh.pr = make_pr(head_sha=head)
    if text is not None:
        gh.texts["app/db.py"] = text
    gh.diffs[(OLD_HEAD, head)] = diff
    model = model or recheck_model()
    return sync(run)(
        gh,
        Trigger(7, manual=False),
        Settings(mode=mode, bot_login=BOT, github_token="tok", dry_run=dry_run),
        backend_of(lambda budget: model, finder_returning(candidates)),
    )


def test_a_fixed_finding_is_resolved_with_a_reason_and_approval_follows():
    gh = first_push()
    model = recheck_model()
    result = push(gh, head=NEW_HEAD, text=FIXED_SOURCE, model=model)

    (thread_id,) = gh.thread_ids()
    assert gh.resolve_log == [thread_id] and gh.threads[0]["isResolved"]
    ((comment_id, reply),) = gh.replies
    assert comment_id == gh.comment_log[0]["id"]
    assert reply == "Fixed as of ddddddd: the query is parameterized now"
    assert gh.created[1]["event"] == "APPROVE"
    assert "1 earlier finding(s) fixed and resolved" in gh.created[1]["body"]
    assert (result.record.threads_resolved, result.record.threads_still_open) == (1, 0)
    assert rechecks(model) == 1


def test_the_recheck_is_billed_to_the_verifier_role():
    gh = first_push()
    model = recheck_model()
    model.roles.clear()
    push(gh, head=NEW_HEAD, text=FIXED_SOURCE, model=model)
    assert model.roles == ["summarizer", "verifier", "summarizer"] and rechecks(model) == 1


def test_a_finding_the_model_is_unsure_about_stays_open_and_blocks_approval():
    gh = first_push()
    result = push(gh, head=NEW_HEAD, text=FIXED_SOURCE, model=recheck_model("unsure"))

    assert gh.resolve_log == [] and gh.replies == [] and not gh.threads[0]["isResolved"]
    assert gh.created[1]["event"] == "COMMENT"
    assert "1 finding(s) at minor or above (1 still open from an earlier review)" in gh.created[1]["body"]
    assert "1 earlier finding(s) still open" in gh.created[1]["body"]
    assert (result.record.threads_resolved, result.record.threads_still_open) == (0, 1)


def test_a_fixed_answer_with_a_made_up_quote_does_not_resolve():
    gh = first_push()
    push(gh, head=NEW_HEAD, text=FIXED_SOURCE, model=recheck_model(evidence="never_written()"))
    assert gh.resolve_log == [] and gh.created[1]["event"] == "COMMENT"


def test_an_exhausted_budget_leaves_the_thread_open():
    gh = first_push()
    verify = verifier_by_title().answer
    model = FakeModel(lambda m, s, u: BudgetExceeded("used up") if "recheck whether" in s else verify(m, s, u))
    push(gh, head=NEW_HEAD, text=FIXED_SOURCE, model=model)
    assert gh.resolve_log == [] and gh.created[1]["event"] == "COMMENT"


def test_a_file_the_push_did_not_touch_is_not_rechecked_and_still_blocks():
    gh = first_push()
    model = recheck_model()
    push(gh, head=NEW_HEAD, diff=TOUCHES_OTHER, model=model)
    assert rechecks(model) == 0 and gh.resolve_log == []
    assert gh.created[1]["event"] == "COMMENT" and "still open from an earlier review" in gh.created[1]["body"]


def test_a_push_with_the_same_head_is_not_rechecked():
    gh = first_push()
    model = recheck_model()
    push(gh, head=OLD_HEAD, model=model)
    assert rechecks(model) == 0 and gh.created[1]["event"] == "COMMENT"


def test_a_commit_github_cannot_compare_forces_a_recheck():
    gh = first_push()
    model = recheck_model()
    push(gh, head=NEW_HEAD, text=FIXED_SOURCE, diff=None, model=model)
    assert rechecks(model) == 1 and len(gh.resolve_log) == 1


def test_a_deleted_file_resolves_without_asking_the_model():
    gh = first_push()
    model = recheck_model()
    gh.texts.pop("app/db.py")
    push(gh, head=NEW_HEAD, model=model)
    assert rechecks(model) == 0
    assert gh.replies[0][1] == "Fixed as of ddddddd: the file was removed"


def test_a_missing_file_github_cannot_compare_is_not_called_fixed():
    gh = first_push()
    model = recheck_model()
    gh.texts.pop("app/db.py")
    push(gh, head=NEW_HEAD, diff=None, model=model)
    assert rechecks(model) == 0 and gh.resolve_log == [] and gh.created[1]["event"] == "COMMENT"


def test_a_thumbs_down_dismissal_still_unblocks_an_open_thread():
    gh = first_push(permissions={"maint": "write"})
    gh.reactions[gh.comment_log[0]["id"]] = [{"content": "-1", "user": {"login": "maint"}}]
    model = recheck_model("unsure")
    result = push(gh, head=NEW_HEAD, diff=TOUCHES_OTHER, model=model)
    assert gh.created[1]["event"] == "APPROVE" and rechecks(model) == 0 and gh.resolve_log == []
    assert "still open" not in gh.created[1]["body"] and result.record.threads_still_open == 0


def test_a_file_renamed_away_is_not_called_fixed():
    gh = first_push()
    model = recheck_model()
    gh.texts.pop("app/db.py")
    push(gh, head=NEW_HEAD, diff="diff --git a/app/db.py b/app/store.py\nrename from app/db.py\n", model=model)
    assert rechecks(model) == 0 and gh.resolve_log == [] and gh.created[1]["event"] == "COMMENT"


def test_a_finding_the_finder_raises_again_stays_open_without_a_recheck():
    gh = first_push()
    model = recheck_model()
    push(gh, [blocker()], head=NEW_HEAD, model=model)
    assert rechecks(model) == 0 and gh.resolve_log == [] and gh.created[1]["comments"] == []
    assert gh.created[1]["event"] == "COMMENT" and "1 earlier finding(s) still open" in gh.created[1]["body"]


def test_a_finding_that_comes_back_after_sift_resolved_it_reopens_the_thread():
    gh = first_push()
    push(gh, head=NEW_HEAD, text=FIXED_SOURCE)
    assert gh.threads[0]["isResolved"]

    push(gh, [blocker()], head=NEWER_HEAD, text=source_file(), model=recheck_model())
    (thread_id,) = gh.thread_ids()
    assert gh.unresolve_log == [thread_id] and not gh.threads[0]["isResolved"]
    assert gh.replies[-1][1] == "This is back in fffffff."
    assert gh.created[-1]["event"] == "COMMENT" and gh.created[-1]["comments"] == []


def test_a_thread_sift_resolved_that_stays_fixed_is_left_alone():
    gh = first_push()
    push(gh, head=NEW_HEAD, text=FIXED_SOURCE)
    model = recheck_model()
    push(gh, head=NEWER_HEAD, model=model)
    assert rechecks(model) == 0 and len(gh.resolve_log) == 1 and gh.unresolve_log == []
    assert gh.threads[0]["isResolved"] and len(gh.replies) == 1


def test_the_author_resolving_a_thread_does_not_silence_it_even_with_write_access():
    gh = first_push(permissions={"alice": "admin"})
    gh.resolve_as(gh.thread_ids()[0], "alice")
    result = push(gh, head=NEW_HEAD, diff=TOUCHES_OTHER)
    assert gh.created[1]["event"] == "COMMENT" and gh.resolve_log == [] and gh.replies == []
    assert result.record.threads_still_open == 1


def test_a_reader_resolving_a_thread_does_not_silence_it():
    gh = first_push(permissions={"reader": "read"})
    gh.resolve_as(gh.thread_ids()[0], "reader")
    push(gh, head=NEW_HEAD, diff=TOUCHES_OTHER)
    assert gh.created[1]["event"] == "COMMENT"


def test_an_author_resolved_thread_stops_counting_once_it_is_fixed_but_gets_no_reply():
    gh = first_push()
    gh.resolve_as(gh.thread_ids()[0], "alice")
    push(gh, head=NEW_HEAD, text=FIXED_SOURCE)
    assert gh.created[1]["event"] == "APPROVE" and gh.resolve_log == [] and gh.replies == []


def test_a_writer_resolving_a_thread_dismisses_the_finding_like_a_thumbs_down():
    gh = first_push(permissions={"maint": "write"})
    gh.resolve_as(gh.thread_ids()[0], "maint")
    model = recheck_model()
    result = push(gh, [blocker()], head=NEW_HEAD, model=model)
    assert gh.created[1]["event"] == "APPROVE" and gh.created[1]["comments"] == []
    assert rechecks(model) == 0 and gh.resolve_log == [] and gh.unresolve_log == []
    assert "1 dismissed" in gh.created[1]["body"] and result.record.threads_still_open == 0


def test_a_failure_reading_threads_makes_the_review_incomplete_and_withholds_approval():
    gh = first_push()
    gh.threads_unreadable = True
    result = push(gh, head=NEW_HEAD, text=FIXED_SOURCE)
    assert gh.created[1]["event"] == "COMMENT"
    assert "earlier review threads could not be read" in gh.created[1]["body"]
    assert "earlier review threads could not be read" in result.record.incomplete


def test_a_failed_resolve_is_logged_and_the_review_is_still_posted():
    gh = first_push()
    gh.thread_writes_fail = True
    result = push(gh, head=NEW_HEAD, text=FIXED_SOURCE)
    assert len(gh.created) == 2 and gh.replies == [] and result.record.threads_resolved == 0
    assert "fixed and resolved" not in gh.created[1]["body"]
    assert "1 earlier finding(s) fixed, but Sift could not resolve their threads" in gh.created[1]["body"]


def test_a_dry_run_plans_the_resolve_and_applies_nothing():
    gh = first_push()
    result = push(gh, head=NEW_HEAD, text=FIXED_SOURCE, dry_run=True)
    assert gh.resolve_log == [] and gh.replies == [] and len(gh.created) == 1
    assert result.record.threads_resolved == 0
    text = format_dry_run(result)
    assert "resolve app/db.py:5: Fixed as of ddddddd" in text and "0 earlier finding(s) still open" in text
    assert "1 earlier finding(s) fixed and resolved" in text


def test_a_comment_a_person_wrote_is_never_touched():
    gh = first_push()
    gh.threads.append(
        {
            "id": "TP",
            "isResolved": False,
            "isOutdated": False,
            "path": "app/db.py",
            "line": 9,
            "originalLine": 9,
            "resolvedBy": None,
            "comments": {
                "nodes": [
                    {
                        "databaseId": 7,
                        "diffHunk": "",
                        "originalCommit": {"oid": OLD_HEAD},
                        "body": "**Blocker** · mine <!-- sift:fp=aaaaaaaaaaaa -->",
                    }
                ]
            },
        }
    )
    push(gh, head=NEW_HEAD, text=FIXED_SOURCE)
    assert gh.resolve_log == [gh.threads[0]["id"]]


def test_a_new_run_hides_sifts_older_review_and_the_finding_it_resolved():
    gh = first_push()
    old_review, old_comment = gh.review_log[0]["node_id"], gh.comment_log[0]["node_id"]
    gh.review_log.append(
        {"id": 1, "node_id": "RHUMAN", "state": "COMMENTED", "body": "lgtm", "user": {"login": "maint"}}
    )
    push(gh, head=NEW_HEAD, text=FIXED_SOURCE)
    assert gh.minimized == [(old_review, "OUTDATED"), (old_comment, "RESOLVED")]


def test_the_newest_review_lists_and_links_every_finding_still_open():
    gh = first_push()
    comment_id = gh.comment_log[0]["id"]
    push(gh, head=NEW_HEAD, text=FIXED_SOURCE, model=recheck_model("unsure"))
    body = gh.created[1]["body"]
    assert "**1 open finding(s) to address**" in body and "1 earlier finding(s) still open:" in body
    assert f"[`app/db.py:5`]({gh.pr.url}#discussion_r{comment_id}) · blocker issue 5" in body
    assert gh.minimized == [(gh.review_log[0]["node_id"], "OUTDATED")]


def test_a_failure_to_hide_older_reviews_does_not_fail_the_run():
    gh = first_push()
    gh.minimize_fails = True
    result = push(gh, head=NEW_HEAD, text=FIXED_SOURCE)
    assert len(gh.created) == 2 and result.record.threads_resolved == 1


def test_a_dry_run_hides_nothing():
    gh = first_push()
    push(gh, head=NEW_HEAD, text=FIXED_SOURCE, dry_run=True)
    assert gh.minimized == []


def test_the_newest_review_lists_new_and_earlier_open_findings_together():
    gh = first_push()
    push(gh, [blocker(20)], head=NEW_HEAD, text=FIXED_SOURCE, model=recheck_model("unsure"))
    body = gh.created[1]["body"]
    assert "**2 open finding(s) to address**" in body
    assert "New in this review:\n- **Blocker** `app/db.py:20` · blocker issue 20" in body
    assert "1 earlier finding(s) still open:\n- **Blocker** [`app/db.py:5`]" in body
