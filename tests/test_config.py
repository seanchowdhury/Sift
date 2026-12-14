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
  focus: [logic, security]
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
    assert cfg.review.level == "deep" and cfg.review.focus == ("logic", "security")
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
        "review:\n  focus: [magic]",
        "review:\n  lenses: [logic]",
        "review:\n  type: swarm",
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


def test_the_user_config_overrides_the_repository_key_by_key():
    repo = "roles:\n  finder: openai/team-model\n  verifier: openai/team-verifier\nscope:\n  ignore: [docs/]\n"
    user = "roles:\n  finder: anthropic/my-model\nscope:\n  ignore: [fixtures/]\n"
    cfg = parse_config(repo, user=user)
    assert cfg.roles.finder == "anthropic/my-model"
    assert cfg.roles.verifier == "openai/team-verifier"
    assert cfg.scope.ignore == ("fixtures/",)


def test_the_user_config_applies_when_the_repository_has_none():
    assert parse_config(None, user="roles:\n  finder: anthropic/my-model\n").roles.finder == "anthropic/my-model"


@pytest.mark.parametrize("user", ["a: [unclosed", "- a list", "roles:\n  finder: no-slash", "nope: 1"])
def test_a_bad_user_config_is_rejected_and_named(user):
    with pytest.raises(ConfigError):
        parse_config(None, user=user)
    with pytest.raises(ConfigError, match="~/.sift/config.yml"):
        parse_config(None, user="- a list")


def test_a_budget_comment_is_capped_by_max_override_usd():
    budget = parse_config("budget:\n  max_usd_per_review: 0.5\n  max_override_usd: 3\n").budget
    assert budget.limit(None) == 0.5
    assert budget.limit(2) == 2
    assert budget.limit(0.1) == 0.1
    assert budget.limit(50) == 3


def test_orchestration_defaults_to_the_deep_label_a_three_dollar_cap_and_two_agents():
    cfg = parse_config(None)
    assert (cfg.orchestrate.label, cfg.orchestrate.max_usd_per_review, cfg.orchestrate.max_files_per_task) == (
        "sift:multi-agent",
        3.0,
        25,
    )
    assert [(a.harness, a.model, a.concerns) for a in cfg.orchestrate.agents] == [
        ("pr-agent", None, ()),
        ("claude-code", "anthropic/claude-sonnet-5-5", ("logic", "security", "api_contract")),
    ]
    assert (cfg.context.max_chars, cfg.context.providers) == (8000, ("pr-description",))


def test_orchestrate_agents_are_parsed_with_per_harness_defaults():
    cfg = parse_config(
        """
orchestrate:
  label: review:deep
  max_usd_per_review: 2
  max_files_per_task: 10
  agents:
    - harness: claude-code
    - harness: codex
      model: openai/some-model
      concerns: [tests, concurrency]
context:
  max_chars: 500
"""
    )
    claude, codex = cfg.orchestrate.agents
    assert (cfg.orchestrate.label, cfg.orchestrate.max_usd_per_review, cfg.context.max_chars) == (
        "review:deep",
        2.0,
        500,
    )
    assert (claude.model, claude.concerns) == ("anthropic/claude-sonnet-5-5", ("logic", "security", "api_contract"))
    assert (codex.model, codex.concerns) == ("openai/some-model", ("tests", "concurrency"))


@pytest.mark.parametrize(
    "text",
    [
        "orchestrate:\n  labels: x",
        "orchestrate:\n  max_usd_per_review: 0",
        "orchestrate:\n  max_files_per_task: 0",
        "orchestrate:\n  agents: []",
        "orchestrate:\n  agents: [{harness: gemini}]",
        "orchestrate:\n  agents: [{harness: codex}]",
        "orchestrate:\n  agents: [{harness: codex, model: anthropic/x}]",
        "orchestrate:\n  agents: [{harness: claude-code, concerns: [speed]}]",
        "orchestrate:\n  agents: [{harness: claude-code, extra: 1}]",
        "orchestrate:\n  agents: [{harness: claude-code, allow_unconfined_reads: true}]",
        "orchestrate:\n  agents: [{harness: pr-agent}, {harness: pr-agent}]",
        "context:\n  providers: [jira]",
        "context:\n  max_chars: 0",
        "context:\n  other: 1",
    ],
)
def test_bad_orchestration_config_is_rejected(text):
    with pytest.raises(ConfigError):
        parse_config(text)


def test_a_codex_agent_needs_no_opt_in_because_its_commands_are_sandboxed():
    cfg = parse_config("orchestrate:\n  agents: [{harness: codex, model: openai/x}]")
    assert cfg.orchestrate.agents[0].harness == "codex"
