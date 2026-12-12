import pytest

from sift.config import DEFAULT_FINDER, DEFAULT_REUSE, ConfigError, parse_config
from sift.domain import DEFAULT_OFF, Category, Severity


def test_empty_config_gives_documented_defaults():
    cfg = parse_config(None)
    assert cfg.roles.finder == DEFAULT_FINDER
    assert cfg.review.max_inline_findings == 5
    assert cfg.review.min_severity is Severity.MINOR
    assert cfg.review.disabled == DEFAULT_OFF
    assert cfg.approval.max_lines_changed == 200
    assert cfg.approval.reuse == DEFAULT_REUSE
    assert cfg.check.fail_on is Severity.BLOCKER
    assert cfg.scope.skip_drafts and cfg.scope.skip_bots


def test_full_config_is_parsed():
    cfg = parse_config(
        """
version: 1
roles:
  finder: openai/some-model
review:
  level: deep
  max_inline_findings: 3
  min_severity: major
  lenses: [logic, security]
  enable: [tests]
scope:
  ignore: ["docs/**"]
  skip_drafts: false
  max_files: 20
approval:
  max_severity: nit
  max_lines_changed: null
  allowed_paths: ["src/**"]
  protected_paths: ["infra/**"]
  allowed_authors: [alice]
  required_labels: [ready]
  reuse: "diff = identical"
budget:
  max_usd_per_review: 0.25
check:
  fail_on: never
""",
        guidance="  Be nice.  ",
    )
    assert cfg.roles.finder == "openai/some-model"
    assert cfg.review.level == "deep" and cfg.review.lenses == ("logic", "security")
    assert cfg.review.enable == {Category.TESTS}
    assert Category.TESTS not in cfg.review.disabled and Category.STYLE in cfg.review.disabled
    assert cfg.scope.skip_drafts is False and "docs/**" in cfg.scope.all_ignores
    assert cfg.approval.max_lines_changed is None
    assert "infra/**" in cfg.approval.all_protected_paths and ".github/workflows/**" in cfg.approval.all_protected_paths
    assert cfg.check.fail_on is None
    assert cfg.budget.max_usd_per_review == 0.25
    assert cfg.guidance == "Be nice."


@pytest.mark.parametrize(
    "text",
    [
        "unknown_key: 1",
        "review:\n  max_inline: 3",
        "approval:\n  max_severty: major",
        "version: 2",
        "- a list",
        "review:\n  level: extreme",
        "review:\n  lenses: [magic]",
        "review:\n  enable: [vibes]",
        "review:\n  max_inline_findings: -1",
        "review:\n  max_inline_findings: true",
        "review:\n  min_severity: loud",
        "scope:\n  skip_drafts: yes please",
        "scope:\n  max_files: 0",
        "roles:\n  finder: gpt",
        "approval:\n  reuse: 'diff <= banana'",
        "approval:\n  reuse: 'review = maybe'",
        "approval:\n  allowed_paths: src",
        "budget:\n  max_usd_per_review: 0",
        "budget:\n  max_override_usd: -1",
        "budget:\n  max_override_usd: true",
        "check:\n  fail_on: sometimes",
        "review: [1, 2]",
        "a: [unclosed",
    ],
)
def test_bad_config_is_rejected(text):
    with pytest.raises(ConfigError):
        parse_config(text)


def test_a_budget_comment_is_capped_by_max_override_usd():
    budget = parse_config("budget:\n  max_usd_per_review: 0.5\n  max_override_usd: 3\n").budget
    assert budget.limit(None) == 0.5
    assert budget.limit(2) == 2
    assert budget.limit(0.1) == 0.1
    assert budget.limit(50) == 3
