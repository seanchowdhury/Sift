"""Parse `.sift.yml` into frozen config.

The file is read from the PR's base branch, never from the head, so a PR cannot
loosen the rules that judge it. Unknown keys are errors, so a typo in a safety
setting is loud.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import yaml

from sift.approval import parse_reuse_rule
from sift.domain import DEFAULT_OFF, Category, Severity

CONFIG_PATH = ".sift.yml"
GUIDANCE_PATH = "REVIEW.md"

DEFAULT_FINDER = "anthropic/claude-sonnet-5-5"
DEFAULT_VERIFIER = "gemini/gemini-3.8-flash"
DEFAULT_SUMMARIZER = "gemini/gemini-3.8-flash"

BUILTIN_PROTECTED_PATHS = (
    ".github/workflows/**",
    ".github/actions/**",
    CONFIG_PATH,
    GUIDANCE_PATH,
    ".pr_agent.toml",
    "CODEOWNERS",
)

DEFAULT_IGNORE = (
    "*.lock",
    "package-lock.json",
    "pnpm-lock.yaml",
    "go.sum",
    "bun.lockb",
    "npm-shrinkwrap.json",
    "dist/",
    "build/",
    "vendor/",
    "node_modules/",
    "*.min.js",
    "*.min.css",
    "*.generated.*",
    "*_pb2.py",
    "*.pb.go",
)

LEVELS = ("quick", "standard", "deep")
LENSES = ("logic", "security", "concurrency", "api_contract")
DEFAULT_REUSE = "diff <= same_intent AND review = pass"


_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Roles:
    finder: str = DEFAULT_FINDER
    verifier: str = DEFAULT_VERIFIER
    summarizer: str = DEFAULT_SUMMARIZER


@dataclass(frozen=True)
class ReviewConfig:
    level: str = "standard"
    max_inline_findings: int = 5
    min_severity: Severity = Severity.MINOR
    lenses: tuple[str, ...] = LENSES
    enable: frozenset[Category] = frozenset()
    max_rule_findings: int = 3
    rules_block: bool = False

    @property
    def disabled(self) -> frozenset[Category]:
        return DEFAULT_OFF - self.enable


@dataclass(frozen=True)
class ScopeConfig:
    ignore: tuple[str, ...] = ()
    skip_drafts: bool = True
    skip_bots: bool = True
    skip_authors: tuple[str, ...] = ()
    max_files: int = 100

    @property
    def all_ignores(self) -> tuple[str, ...]:
        return DEFAULT_IGNORE + self.ignore


@dataclass(frozen=True)
class ApprovalPolicy:
    max_severity: Severity = Severity.MINOR
    max_lines_changed: int | None = 200
    allowed_paths: tuple[str, ...] = ()
    protected_paths: tuple[str, ...] = ()
    allowed_authors: tuple[str, ...] = ()
    required_labels: tuple[str, ...] = ()
    reuse: str = DEFAULT_REUSE

    @property
    def all_protected_paths(self) -> tuple[str, ...]:
        return BUILTIN_PROTECTED_PATHS + self.protected_paths


@dataclass(frozen=True)
class BudgetConfig:
    max_usd_per_review: float = 1.0
    max_override_usd: float = 10.0

    def limit(self, requested: float | None) -> float:
        """The spend limit of one run: the configured one, or what a `--budget` asked for up to the override cap."""
        return self.max_usd_per_review if requested is None else min(requested, self.max_override_usd)


@dataclass(frozen=True)
class ExplainConfig:
    """Plain-English layers: on each finding (from the verifier's call) and a PR summary (one summarizer call)."""

    findings: bool = True
    summary: bool = True


@dataclass(frozen=True)
class CheckConfig:
    fail_on: Severity | None = Severity.BLOCKER


@dataclass(frozen=True)
class SiftConfig:
    roles: Roles = field(default_factory=Roles)
    review: ReviewConfig = field(default_factory=ReviewConfig)
    scope: ScopeConfig = field(default_factory=ScopeConfig)
    approval: ApprovalPolicy = field(default_factory=ApprovalPolicy)
    budget: BudgetConfig = field(default_factory=BudgetConfig)
    check: CheckConfig = field(default_factory=CheckConfig)
    explain: ExplainConfig = field(default_factory=ExplainConfig)
    guidance: str = ""


def _section(raw: Mapping[str, Any], name: str, allowed: set[str]) -> Mapping[str, Any]:
    value = raw.get(name)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"`{name}` must be a mapping")
    unknown = set(value) - allowed
    if unknown:
        raise ConfigError(f"unknown key(s) in `{name}`: {', '.join(sorted(map(str, unknown)))}")
    return value


def _strings(value: Any, where: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"`{where}` must be a list of strings")
    return tuple(value)


def _int(value: Any, where: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ConfigError(f"`{where}` must be an integer of at least {minimum}")
    return value


def _bool(value: Any, where: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"`{where}` must be true or false")
    return value


def _severity(value: Any, where: str) -> Severity:
    parsed = Severity.parse(value)
    if parsed is None:
        raise ConfigError(f"`{where}` must be one of: blocker, major, minor, nit")
    return parsed


def _model(value: Any, where: str) -> str:
    if not isinstance(value, str) or "/" not in value:
        raise ConfigError(f"`{where}` must look like <provider>/<model-id>")
    return value


def _parse_roles(raw: Mapping[str, Any]) -> Roles:
    section = _section(raw, "roles", {"finder", "verifier", "summarizer"})
    defaults = Roles()
    return Roles(
        **{
            name: _model(section[name], f"roles.{name}") if name in section else getattr(defaults, name)
            for name in ("finder", "verifier", "summarizer")
        }
    )


def _parse_review(raw: Mapping[str, Any]) -> ReviewConfig:
    s = _section(
        raw,
        "review",
        {"level", "max_inline_findings", "min_severity", "lenses", "enable", "max_rule_findings", "rules_block"},
    )
    level = s.get("level", "standard")
    if level not in LEVELS:
        raise ConfigError(f"`review.level` must be one of: {', '.join(LEVELS)}")
    lenses = _strings(s.get("lenses"), "review.lenses") or LENSES
    if set(lenses) - set(LENSES):
        raise ConfigError(f"unknown lens in `review.lenses`; use: {', '.join(LENSES)}")
    enable = set()
    for name in _strings(s.get("enable"), "review.enable"):
        category = Category.parse(name)
        if category is None:
            raise ConfigError(f"unknown category `{name}` in `review.enable`")
        enable.add(category)
    return ReviewConfig(
        level=level,
        max_inline_findings=_int(s.get("max_inline_findings", 5), "review.max_inline_findings"),
        min_severity=_severity(s.get("min_severity", "minor"), "review.min_severity"),
        lenses=lenses,
        enable=frozenset(enable),
        max_rule_findings=_int(s.get("max_rule_findings", 3), "review.max_rule_findings"),
        rules_block=_bool(s.get("rules_block", False), "review.rules_block"),
    )


def _parse_scope(raw: Mapping[str, Any]) -> ScopeConfig:
    s = _section(raw, "scope", {"ignore", "skip_drafts", "skip_bots", "skip_authors", "max_files"})
    return ScopeConfig(
        ignore=_strings(s.get("ignore"), "scope.ignore"),
        skip_drafts=_bool(s.get("skip_drafts", True), "scope.skip_drafts"),
        skip_bots=_bool(s.get("skip_bots", True), "scope.skip_bots"),
        skip_authors=_strings(s.get("skip_authors"), "scope.skip_authors"),
        max_files=_int(s.get("max_files", 100), "scope.max_files", minimum=1),
    )


def _parse_approval(raw: Mapping[str, Any]) -> ApprovalPolicy:
    s = _section(
        raw,
        "approval",
        {
            "max_severity",
            "max_lines_changed",
            "allowed_paths",
            "protected_paths",
            "allowed_authors",
            "required_labels",
            "reuse",
        },
    )
    reuse = s.get("reuse", DEFAULT_REUSE)
    if not isinstance(reuse, str):
        raise ConfigError("`approval.reuse` must be a string")
    try:
        parse_reuse_rule(reuse)
    except ValueError as error:
        raise ConfigError(f"`approval.reuse`: {error}") from None
    max_lines = s.get("max_lines_changed", 200)
    return ApprovalPolicy(
        max_severity=_severity(s.get("max_severity", "minor"), "approval.max_severity"),
        max_lines_changed=None if max_lines is None else _int(max_lines, "approval.max_lines_changed"),
        allowed_paths=_strings(s.get("allowed_paths"), "approval.allowed_paths"),
        protected_paths=_strings(s.get("protected_paths"), "approval.protected_paths"),
        allowed_authors=_strings(s.get("allowed_authors"), "approval.allowed_authors"),
        required_labels=_strings(s.get("required_labels"), "approval.required_labels"),
        reuse=reuse,
    )


def _usd(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ConfigError(f"`{where}` must be a positive number")
    return float(value)


def _parse_budget(raw: Mapping[str, Any]) -> BudgetConfig:
    s = _section(raw, "budget", {"max_usd_per_review", "max_override_usd"})
    defaults = BudgetConfig()
    return BudgetConfig(
        max_usd_per_review=_usd(s.get("max_usd_per_review", defaults.max_usd_per_review), "budget.max_usd_per_review"),
        max_override_usd=_usd(s.get("max_override_usd", defaults.max_override_usd), "budget.max_override_usd"),
    )


def _parse_check(raw: Mapping[str, Any]) -> CheckConfig:
    fail_on = _section(raw, "check", {"fail_on"}).get("fail_on", "blocker")
    return CheckConfig(fail_on=None if fail_on == "never" else _severity(fail_on, "check.fail_on"))


def _parse_explain(raw: Mapping[str, Any]) -> ExplainConfig:
    s = _section(raw, "explain", {"findings", "summary"})
    return ExplainConfig(
        findings=_bool(s.get("findings", True), "explain.findings"),
        summary=_bool(s.get("summary", True), "explain.summary"),
    )


def parse_config(text: str | None, guidance: str | None = None) -> SiftConfig:
    """Parse `.sift.yml` text. Missing or empty text gives the defaults.

    `guidance` is REVIEW.md. Its HTML comments are notes for people and never reach a model.
    """
    try:
        raw = yaml.safe_load(text) if text else None
    except yaml.YAMLError as error:
        raise ConfigError(f"{CONFIG_PATH} is not valid YAML: {error}") from None
    raw = {} if raw is None else raw
    if not isinstance(raw, dict):
        raise ConfigError(f"{CONFIG_PATH} must be a mapping")
    unknown = set(raw) - {"version", "roles", "review", "scope", "approval", "budget", "check", "explain"}
    if unknown:
        raise ConfigError(f"unknown top-level key(s): {', '.join(sorted(map(str, unknown)))}")
    if raw.get("version", 1) != 1:
        raise ConfigError(f"unsupported {CONFIG_PATH} version {raw['version']!r}; this Sift reads version 1")
    return SiftConfig(
        roles=_parse_roles(raw),
        review=_parse_review(raw),
        scope=_parse_scope(raw),
        approval=_parse_approval(raw),
        budget=_parse_budget(raw),
        check=_parse_check(raw),
        explain=_parse_explain(raw),
        guidance=_HTML_COMMENT.sub("", guidance or "").strip(),
    )
