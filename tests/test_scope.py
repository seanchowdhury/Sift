from conftest import make_file, make_pr

from sift.config import ScopeConfig
from sift.scope import decide_scope

CODE = [make_file("src/app.py")]


def test_ordinary_pr_is_reviewed_with_its_reviewable_files():
    files = [make_file("src/app.py"), make_file("yarn.lock"), make_file("old.py", status="removed")]
    decision = decide_scope(make_pr(), files, ScopeConfig())
    assert decision.review
    assert [f.path for f in decision.files] == ["src/app.py"]


def test_fork_pr_is_skipped_even_for_a_manual_run():
    pr = make_pr(head_repo="mallory/widgets")
    assert not decide_scope(pr, CODE, ScopeConfig()).review
    assert not decide_scope(pr, CODE, ScopeConfig(), manual=True).review


def test_deleted_fork_repo_counts_as_fork():
    assert not decide_scope(make_pr(head_repo=None), CODE, ScopeConfig()).review


def test_draft_is_skipped_unless_manual_or_configured_off():
    pr = make_pr(draft=True)
    assert not decide_scope(pr, CODE, ScopeConfig()).review
    assert decide_scope(pr, CODE, ScopeConfig(), manual=True).review
    assert decide_scope(pr, CODE, ScopeConfig(skip_drafts=False)).review


def test_bot_and_listed_authors_are_skipped_unless_manual():
    bot = make_pr(author="dependabot[bot]", author_is_bot=True)
    assert not decide_scope(bot, CODE, ScopeConfig()).review
    assert decide_scope(bot, CODE, ScopeConfig(), manual=True).review
    assert decide_scope(bot, CODE, ScopeConfig(skip_bots=False)).review
    listed = make_pr(author="Carol")
    assert not decide_scope(listed, CODE, ScopeConfig(skip_authors=("carol",))).review
    assert decide_scope(listed, CODE, ScopeConfig(skip_authors=("carol",)), manual=True).review


def test_pr_with_only_ignored_or_deleted_files_is_skipped():
    files = [make_file("package-lock.json"), make_file("dist/a.js"), make_file("gone.py", status="removed")]
    decision = decide_scope(make_pr(), files, ScopeConfig())
    assert not decision.review and "ignored" in decision.reason


def test_custom_ignore_patterns_apply():
    decision = decide_scope(
        make_pr(), [make_file("docs/a.md"), make_file("src/a.py")], ScopeConfig(ignore=("docs/**",))
    )
    assert [f.path for f in decision.files] == ["src/a.py"]


def test_too_many_files_is_skipped_with_a_reason():
    files = [make_file(f"src/f{i}.py") for i in range(4)]
    decision = decide_scope(make_pr(), files, ScopeConfig(max_files=3))
    assert not decision.review and "max_files" in decision.reason


WHITESPACE_ONLY = "@@ -1,2 +1,2 @@\n-x = 1   \n+x = 1\n y = 2"


def test_mechanical_files_are_left_out_and_deleted_ones_stay_visible_to_the_finder():
    files = [
        make_file("src/app.py"),
        make_file("src/tidy.py", WHITESPACE_ONLY),
        make_file("src/gone.py", status="removed"),
        make_file("yarn.lock"),
    ]
    decision = decide_scope(make_pr(), files, ScopeConfig())
    assert [f.path for f in decision.files] == ["src/app.py"]
    assert [f.path for f in decision.mechanical] == ["src/tidy.py"]
    assert [f.path for f in decision.finder_files] == ["src/app.py", "src/gone.py"]


def test_a_pr_that_only_reformats_is_skipped():
    decision = decide_scope(make_pr(), [make_file("src/tidy.py", WHITESPACE_ONLY)], ScopeConfig())
    assert not decision.review and "whitespace" in decision.reason


def test_max_files_counts_only_files_that_changed_for_real():
    files = [make_file(f"src/f{i}.py", WHITESPACE_ONLY) for i in range(10)] + [make_file("src/real.py")]
    assert decide_scope(make_pr(), files, ScopeConfig(max_files=3)).review
