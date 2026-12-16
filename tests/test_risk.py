import pytest
from conftest import make_pr

from sift.config import ConfigError, parse_config
from sift.risk import RiskLevel, path_risk, read_risk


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
