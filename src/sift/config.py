"""Parse `.sift.yml` into frozen config.

The file is read from the PR's base branch, never from the head, so a PR cannot
loosen the rules that judge it. Unknown keys are errors, so a typo in a safety
setting is loud. `sift review` on a person's own machine also reads
`~/.sift/config.yml`, whose keys override the repository's, and `~/.sift/review.md`, whose rules join REVIEW.md's.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import yaml

from sift.approval import parse_reuse_rule
from sift.domain import DEFAULT_OFF, Category, Severity
from sift.risk import RiskLevel

CONFIG_PATH = ".sift.yml"
USER_CONFIG_PATH = "~/.sift/config.yml"
GUIDANCE_PATH = "REVIEW.md"
USER_GUIDANCE_PATH = "~/.sift/review.md"

DEFAULT_FINDER = "openai/gpt-6.3-astra"
DEFAULT_VERIFIER = "anthropic/claude-sonnet-5-5"
DEFAULT_SUMMARIZER = "anthropic/claude-haiku-5-5"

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
REVIEW_TYPES = ("standard", "multi-agent")
LENSES = ("logic", "security", "concurrency", "api_contract")  # the default focus
CONCERN_NAMES = (*LENSES, "tests")  # what a review can focus on, and an orchestrated agent be assigned
HARNESSES = ("pr-agent", "claude-code", "codex")
HARNESS_MODEL_PREFIX = {"claude-code": "anthropic/", "codex": "openai/"}
CONTEXT_PROVIDERS = ("pr-description", "jira")
DEFAULT_AGENT_CONCERNS = ("logic", "security", "api_contract")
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
    type: str = "standard"  # `multi-agent` runs the orchestrated finder on every PR, not only a labeled one
    level: str = "standard"
    max_inline_findings: int = 5
    min_severity: Severity = Severity.MINOR
    focus: tuple[str, ...] | None = None  # None leaves each agent its concerns, and the lens tasks the four lenses
    enable: frozenset[Category] = frozenset()
    max_rule_findings: int = 3
    rules_block: bool = False

    @property
    def concerns(self) -> tuple[str, ...]:
        """What a review with no agent of its own to follow covers: the focus, else the four lenses."""
        return self.focus or LENSES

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
class AgentConfig:
    """One reviewer in an orchestrated review. `pr-agent` with no concerns runs today's lens tasks."""

    harness: str
    model: str | None = None  # a Sift model id; None means the harness's default
    concerns: tuple[str, ...] = ()


DEFAULT_AGENTS = (
    AgentConfig("pr-agent"),
    AgentConfig("claude-code", "anthropic/claude-sonnet-5-5", DEFAULT_AGENT_CONCERNS),
)


@dataclass(frozen=True)
class OrchestrateConfig:
    """The multi-agent finder, used only for a PR that carries `label`."""

    label: str = "sift:multi-agent"
    max_usd_per_review: float = 3.0
    max_files_per_task: int = 25
    agents: tuple[AgentConfig, ...] = DEFAULT_AGENTS

    def limit(self, requested: float | None, budget: BudgetConfig) -> float:
        """The spend limit of one orchestrated run: this cap, or what a `--budget` asked for up to the override cap."""
        return self.max_usd_per_review if requested is None else min(requested, budget.max_override_usd)


@dataclass(frozen=True)
class ContextConfig:
    max_chars: int = 8000
    providers: tuple[str, ...] = ("pr-description",)
    jira_url: str | None = None  # such as https://acme.atlassian.net; the token comes from the environment
    jira_projects: tuple[str, ...] = ()  # project keys a ticket key must start with; empty allows any


@dataclass(frozen=True)
class RiskConfig:
    """Path rules for a PR's risk level. A file matching `high` makes the PR high risk; a PR is low risk only
    when every file it changes matches `low`. `approve_up_to` is the highest level Sift may approve."""

    low: tuple[str, ...] = ()
    high: tuple[str, ...] = ()
    approve_up_to: RiskLevel = RiskLevel.NORMAL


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
    orchestrate: OrchestrateConfig = field(default_factory=OrchestrateConfig)
    context: ContextConfig = field(default_factory=ContextConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)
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
        {
            "type",
            "level",
            "max_inline_findings",
            "min_severity",
            "focus",
            "lenses",
            "enable",
            "max_rule_findings",
            "rules_block",
        },
    )
    if "lenses" in s:
        raise ConfigError("`review.lenses` is now `review.focus`")
    review_type = s.get("type", "standard")
    if review_type not in REVIEW_TYPES:
        raise ConfigError(f"`review.type` must be one of: {', '.join(REVIEW_TYPES)}")
    level = s.get("level", "standard")
    if level not in LEVELS:
        raise ConfigError(f"`review.level` must be one of: {', '.join(LEVELS)}")
    focus = _strings(s.get("focus"), "review.focus") or None
    if focus and set(focus) - set(CONCERN_NAMES):
        raise ConfigError(f"unknown concern in `review.focus`; use: {', '.join(CONCERN_NAMES)}")
    enable = set()
    for name in _strings(s.get("enable"), "review.enable"):
        category = Category.parse(name)
        if category is None:
            raise ConfigError(f"unknown category `{name}` in `review.enable`")
        enable.add(category)
    return ReviewConfig(
        type=review_type,
        level=level,
        max_inline_findings=_int(s.get("max_inline_findings", 5), "review.max_inline_findings"),
        min_severity=_severity(s.get("min_severity", "minor"), "review.min_severity"),
        focus=tuple(dict.fromkeys(focus)) if focus else None,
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


def _parse_agent(raw: Any, where: str) -> AgentConfig:
    if not isinstance(raw, dict):
        raise ConfigError(f"`{where}` must be a mapping")
    unknown = set(raw) - {"harness", "model", "concerns"}
    if unknown:
        raise ConfigError(f"unknown key(s) in `{where}`: {', '.join(sorted(map(str, unknown)))}")
    harness = raw.get("harness")
    if harness not in HARNESSES:
        raise ConfigError(f"`{where}.harness` must be one of: {', '.join(HARNESSES)}")
    model = _model(raw["model"], f"{where}.model") if raw.get("model") is not None else None
    prefix = HARNESS_MODEL_PREFIX.get(harness)
    if prefix and model and not model.startswith(prefix):
        raise ConfigError(f"`{where}.model` must start with `{prefix}` to run on {harness}")
    if harness == "codex" and model is None:
        raise ConfigError(f"`{where}.model` is required for codex, as `openai/<model-id>`")
    concerns = _strings(raw.get("concerns"), f"{where}.concerns")
    if set(concerns) - set(CONCERN_NAMES):
        raise ConfigError(f"unknown concern in `{where}.concerns`; use: {', '.join(CONCERN_NAMES)}")
    if harness != "pr-agent":
        model = model or ("anthropic/claude-sonnet-5-5" if harness == "claude-code" else None)
        concerns = concerns or DEFAULT_AGENT_CONCERNS
    return AgentConfig(harness, model, tuple(dict.fromkeys(concerns)))


def _parse_orchestrate(raw: Mapping[str, Any]) -> OrchestrateConfig:
    s = _section(raw, "orchestrate", {"label", "max_usd_per_review", "max_files_per_task", "agents"})
    defaults = OrchestrateConfig()
    label = s.get("label", defaults.label)
    if not isinstance(label, str) or not label.strip():
        raise ConfigError("`orchestrate.label` must be a non-empty string")
    agents = defaults.agents
    if "agents" in s:
        listed = s["agents"]
        if not isinstance(listed, list) or not listed:
            raise ConfigError("`orchestrate.agents` must be a non-empty list")
        agents = tuple(_parse_agent(a, f"orchestrate.agents[{i}]") for i, a in enumerate(listed))
        names = [a.harness for a in agents]
        if len(set(names)) != len(names):
            raise ConfigError("`orchestrate.agents` lists a harness twice")
    return OrchestrateConfig(
        label=label.strip(),
        max_usd_per_review=_usd(
            s.get("max_usd_per_review", defaults.max_usd_per_review), "orchestrate.max_usd_per_review"
        ),
        max_files_per_task=_int(
            s.get("max_files_per_task", defaults.max_files_per_task), "orchestrate.max_files_per_task", minimum=1
        ),
        agents=agents,
    )


def _parse_context(raw: Mapping[str, Any]) -> ContextConfig:
    s = _section(raw, "context", {"max_chars", "providers", "jira_url", "jira_projects"})
    defaults = ContextConfig()
    providers = _strings(s.get("providers", list(defaults.providers)), "context.providers")
    if set(providers) - set(CONTEXT_PROVIDERS):
        raise ConfigError(f"unknown provider in `context.providers`; use: {', '.join(CONTEXT_PROVIDERS)}")
    jira_url = s.get("jira_url")
    if jira_url is not None and not _site_url(jira_url):
        raise ConfigError("`context.jira_url` must be an https:// URL, such as https://acme.atlassian.net")
    if "jira" in providers and not jira_url:
        raise ConfigError("the `jira` provider needs `context.jira_url`")
    projects = _strings(s.get("jira_projects"), "context.jira_projects")
    if not all(re.fullmatch(r"[A-Z][A-Z0-9_]+", p) for p in projects):
        raise ConfigError("`context.jira_projects` must list project keys in capitals, such as PAY")
    return ContextConfig(
        max_chars=_int(s.get("max_chars", defaults.max_chars), "context.max_chars", minimum=1),
        providers=tuple(dict.fromkeys(providers)),
        jira_url=jira_url,
        jira_projects=projects,
    )


def _parse_risk(raw: Mapping[str, Any]) -> RiskConfig:
    s = _section(raw, "risk", {"low", "high", "approve_up_to"})
    approve_up_to = RiskLevel.parse(s.get("approve_up_to", "normal"))
    if approve_up_to not in (RiskLevel.LOW, RiskLevel.NORMAL):
        raise ConfigError("`risk.approve_up_to` must be low or normal; Sift never approves a high-risk PR")
    return RiskConfig(
        low=_strings(s.get("low"), "risk.low"), high=_strings(s.get("high"), "risk.high"), approve_up_to=approve_up_to
    )


def _site_url(value: Any) -> bool:
    """An https URL with a host and no query or fragment, so a path appended to it stays the request's path."""
    if not isinstance(value, str):
        return False
    try:
        site = urlsplit(value)
    except ValueError:
        return False
    return site.scheme == "https" and bool(site.hostname) and not site.query and not site.fragment


def _mapping(text: str | None, where: str) -> dict[str, Any]:
    try:
        raw = yaml.safe_load(text) if text else None
    except yaml.YAMLError as error:
        raise ConfigError(f"{where} is not valid YAML: {error}") from None
    raw = {} if raw is None else raw
    if not isinstance(raw, dict):
        raise ConfigError(f"{where} must be a mapping")
    return raw


def _overlay(base: Mapping[str, Any], top: Mapping[str, Any]) -> dict[str, Any]:
    """`top` wins key by key. Mappings merge; a list or a scalar replaces the base value whole."""
    merged = dict(base)
    for key, value in top.items():
        below = merged.get(key)
        merged[key] = _overlay(below, value) if isinstance(below, dict) and isinstance(value, dict) else value
    return merged


def parse_config(
    text: str | None, guidance: str | None = None, user: str | None = None, user_guidance: str | None = None
) -> SiftConfig:
    """Parse `.sift.yml` text. Missing or empty text gives the defaults.

    `guidance` is REVIEW.md. Its HTML comments are notes for people and never reach a model.
    `user` is `~/.sift/config.yml`, laid over `.sift.yml` key by key, and `user_guidance` is `~/.sift/review.md`,
    added after REVIEW.md; only `sift review` passes them.
    """
    raw = _mapping(text, CONFIG_PATH)
    if user is not None:
        raw = _overlay(raw, _mapping(user, USER_CONFIG_PATH))
    unknown = set(raw) - {
        "version",
        "roles",
        "review",
        "scope",
        "approval",
        "budget",
        "check",
        "explain",
        "orchestrate",
        "context",
        "risk",
    }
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
        orchestrate=_parse_orchestrate(raw),
        context=_parse_context(raw),
        risk=_parse_risk(raw),
        guidance=join_guidance(guidance, user_guidance),
    )


def join_guidance(repository: str | None, personal: str | None) -> str:
    """REVIEW.md's rules, then the reviewer's own. Both are rule sets of `## Rule name` sections, so the result
    is one too."""
    parts = (_HTML_COMMENT.sub("", text or "").strip() for text in (repository, personal))
    return "\n\n".join(part for part in parts if part)
