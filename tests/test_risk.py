import pytest
from conftest import make_file, make_pr, sync
from fakes import FakeModel, fixed

from sift.config import ConfigError, parse_config
from sift.risk import (
    MAX_RISK_PATCH_CHARS,
    Risk,
    RiskLevel,
    combine,
    model_risk,
    path_risk,
    read_risk,
    risk_prompt,
    rules_risk,
)


def test_a_pr_with_no_risk_label_is_normal():
    assert read_risk(make_pr(labels=("bug", "sift:multi-agent"))) is RiskLevel.NORMAL


@pytest.mark.parametrize("level", list(RiskLevel))
def test_the_risk_label_gives_the_level(level):
    assert read_risk(make_pr(labels=("bug", level.label))) is level


def test_the_label_is_read_regardless_of_case():
    assert read_risk(make_pr(labels=("Sift:Risk:High",))) is RiskLevel.HIGH


def test_two_risk_labels_give_the_higher_level():
    assert read_risk(make_pr(labels=("sift:risk:low", "sift:risk:high"))) is RiskLevel.HIGH


@pytest.mark.parametrize("label", ["sift:risk:critical", "sift:risk: low", " sift:risk:low", "sift:risk:low "])
def test_only_the_three_exact_risk_labels_count(label):
    assert read_risk(make_pr(labels=(label,))) is RiskLevel.NORMAL


def test_labels_name_the_level():
    assert [level.label for level in RiskLevel] == ["sift:risk:low", "sift:risk:normal", "sift:risk:high"]


def test_any_file_on_a_high_path_makes_the_pr_high():
    assert path_risk(["docs/a.md", "billing/charge.py"], low=["docs/**"], high=["billing/**"]) is RiskLevel.HIGH


def test_a_pr_is_low_only_when_every_file_is_on_a_low_path():
    assert path_risk(["docs/a.md", "README.md"], low=["docs/**", "*.md"], high=[]) is RiskLevel.LOW
    assert path_risk(["docs/a.md", "src/app.py"], low=["docs/**"], high=[]) is RiskLevel.NORMAL


def test_no_rules_or_no_files_give_normal():
    assert path_risk(["src/app.py"], low=[], high=[]) is RiskLevel.NORMAL
    assert path_risk([], low=["docs/**"], high=[]) is RiskLevel.NORMAL


def test_risk_rules_are_parsed_from_config():
    cfg = parse_config("risk:\n  low: ['docs/**']\n  high: ['billing/**']\n")
    assert cfg.risk.low == ("docs/**",)
    assert cfg.risk.high == ("billing/**",)
    assert parse_config(None).risk.low == parse_config(None).risk.high == ()


@pytest.mark.parametrize("text", ["risk: [docs]", "risk:\n  low: docs/**", "risk:\n  critical: []"])
def test_bad_risk_config_is_rejected(text):
    with pytest.raises(ConfigError):
        parse_config(text)


def test_approve_up_to_defaults_to_normal_and_refuses_high():
    assert parse_config(None).risk.approve_up_to is RiskLevel.NORMAL
    assert parse_config("risk:\n  approve_up_to: low\n").risk.approve_up_to is RiskLevel.LOW
    for bad in ("high", "critical", "1"):
        with pytest.raises(ConfigError):
            parse_config(f"risk:\n  approve_up_to: {bad}\n")


def test_the_model_sees_the_whole_diff_but_never_the_pr_text():
    prompt, complete = risk_prompt([make_file("docs/a.md", "+hello")])
    assert complete and "+hello" in prompt and "docs/a.md" in prompt


def test_a_low_answer_about_a_diff_seen_in_part_becomes_normal():
    files = [make_file("docs/a.md", "+x" * (MAX_RISK_PATCH_CHARS // 2 + 1)), make_file("docs/b.md", None)]
    assert risk_prompt(files)[1] is False
    level, reason = sync(model_risk)(fixed({"level": "low", "reason": "docs"}), "m", files)
    assert level is RiskLevel.NORMAL and "too large or binary" in reason


@pytest.mark.parametrize("answer", [{"level": "critical"}, {"reason": "x"}, ["low"], RuntimeError("down")])
def test_an_unusable_model_answer_gives_none(answer):
    assert sync(model_risk)(FakeModel(lambda *_: answer), "m", [make_file("a.py", "+x")]) is None


def test_combine_takes_the_higher_level_and_never_lowers_the_rules():
    low = rules_risk(["docs/a.md"], ["docs/**"], [])
    high = rules_risk(["pay/x.py"], [], ["pay/**"])
    normal = rules_risk(["app.py"], [], [])
    assert combine(low, (RiskLevel.LOW, "docs")).level is RiskLevel.LOW
    assert combine(low, (RiskLevel.NORMAL, "code")).level is RiskLevel.NORMAL
    assert combine(low, None) == Risk(
        RiskLevel.NORMAL, ("every changed file matches `risk.low`", "the risk check gave no answer")
    )
    assert combine(normal, None) == Risk(RiskLevel.NORMAL, ("the risk check gave no answer",))
    assert combine(normal, (RiskLevel.LOW, "docs")).level is RiskLevel.NORMAL
    assert combine(normal, (RiskLevel.HIGH, "auth")) == Risk(RiskLevel.HIGH, ("the risk check: auth",))
    assert combine(high, (RiskLevel.LOW, "docs")) == high
