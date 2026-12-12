"""What one Sift run did and what it cost, as a small versioned JSON record.

The record is built by a pure function from the run's values. `RunRecord.from_json` is the only door
back in: it checks the schema version and the shape of every field, so readers never see a half-valid record.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any, Literal, get_args

from sift.approval import Action, Approve, Dismiss, KeepApproval, Mode, Nothing, WouldApprove, WouldNotApprove
from sift.domain import Coverage, Rejected, Triage, Verified
from sift.render import CheckOutput

SCHEMA_VERSION = 1

Role = Literal["finder", "verifier", "summarizer"]
TriggerKind = Literal["pull_request", "comment", "reaction", "cli"]
Outcome = Literal["reviewed", "skipped", "error"]
Billing = Literal["api", "subscription"]

ROLES: tuple[Role, ...] = get_args(Role)
TRIGGER_KINDS: tuple[TriggerKind, ...] = get_args(TriggerKind)
OUTCOMES: tuple[Outcome, ...] = get_args(Outcome)
BILLINGS: tuple[Billing, ...] = get_args(Billing)


class RecordError(ValueError):
    """A run record that cannot be read."""


class UnsupportedVersion(RecordError):
    pass


def subscription_note(name: str) -> str:
    return f"API-equivalent, billed to your {name} login, not capped"


@dataclass(frozen=True)
class RoleUsage:
    """One ledger row. A `subscription` row's `usd` is notional: what the tokens would cost on the API."""

    model: str
    calls: int
    prompt_tokens: int
    completion_tokens: int
    usd: float
    billing: Billing = "api"


def usage_role(key: str) -> str:
    """The role of a usage key: `finder`, or `finder:<model>/<billing>` when a role used several models."""
    return key.split(":", 1)[0]


@dataclass(frozen=True)
class OrchestrationNote:
    """How an orchestrated review was planned. A single review has none."""

    mode: str
    reason: str
    merged: int = 0  # candidates folded into another before the verifier saw them
    context_failed: tuple[str, ...] = ()  # providers that failed or timed out; the review still counts as complete


@dataclass(frozen=True)
class RunRecord:
    schema_version: int
    sift_version: str
    repository: str
    pr_number: int
    head_sha: str
    trigger: TriggerKind
    started_at: str
    finished_at: str
    outcome: Outcome
    skip_reason: str | None
    files_reviewed: int
    candidates: int
    confirmed: int
    posted_inline: int
    in_summary: int
    repeats: int
    dismissed: int
    rejected: Mapping[str, int]
    incomplete: tuple[str, ...]
    usage: Mapping[str, RoleUsage]
    total_usd: float  # real spend: the rows billed to an API key
    approval_mode: str
    approval_action: str
    approval_reason: str | None
    check_conclusion: str | None
    dry_run: bool
    threads_resolved: int = 0
    threads_still_open: int = 0
    subscription_usd: float = 0.0  # notional spend: the rows a subscription paid for
    orchestration: OrchestrationNote | None = None

    def to_json(self) -> str:
        data = asdict(self)
        if self.orchestration is None:
            del data["orchestration"]  # a single review's record reads as it always has
        return json.dumps(data, indent=2) + "\n"

    @classmethod
    def from_json(cls, text: str) -> RunRecord:
        try:
            data = json.loads(text)
        except ValueError as error:
            raise RecordError(f"the run record is not valid JSON: {error}") from error
        if not isinstance(data, dict):
            raise RecordError("the run record is not a JSON object")
        version = data.get("schema_version")
        if version != SCHEMA_VERSION or isinstance(version, bool):
            raise UnsupportedVersion(
                f"unsupported run record schema_version {version!r}; this Sift reads version {SCHEMA_VERSION}"
            )
        return _parse(data)


_STRINGS = ("sift_version", "repository", "head_sha", "started_at", "finished_at", "approval_mode", "approval_action")
_OPTIONAL_STRINGS = ("skip_reason", "approval_reason", "check_conclusion")
_INTEGERS = (
    "pr_number",
    "files_reviewed",
    "candidates",
    "confirmed",
    "posted_inline",
    "in_summary",
    "repeats",
    "dismissed",
)
_INTEGERS_ADDED_LATER = ("threads_resolved", "threads_still_open")


def _field(data: Mapping[str, Any], name: str, kinds: type | tuple[type, ...]) -> Any:
    if name not in data:
        raise RecordError(f"the run record has no `{name}`")
    value = data[name]
    allowed = kinds if isinstance(kinds, tuple) else (kinds,)
    if not isinstance(value, allowed) or (isinstance(value, bool) and bool not in allowed):
        raise RecordError(f"`{name}` in the run record has the wrong type")
    return value


def _choice(data: Mapping[str, Any], name: str, options: Collection[str]) -> Any:
    value = _field(data, name, str)
    if value not in options:
        raise RecordError(f"`{name}` in the run record is {value!r}, not one of {', '.join(options)}")
    return value


def _role_usage(role: str, raw: Any) -> RoleUsage:
    if not isinstance(raw, dict):
        raise RecordError(f"`usage.{role}` in the run record is not an object")
    return RoleUsage(
        model=_field(raw, "model", str),
        calls=_field(raw, "calls", int),
        prompt_tokens=_field(raw, "prompt_tokens", int),
        completion_tokens=_field(raw, "completion_tokens", int),
        usd=float(_field(raw, "usd", (int, float))),
        billing=_choice(raw, "billing", BILLINGS) if "billing" in raw else "api",
    )


def _orchestration(raw: Any) -> OrchestrationNote:
    if not isinstance(raw, dict):
        raise RecordError("`orchestration` in the run record is not an object")
    return OrchestrationNote(
        _field(raw, "mode", str),
        _field(raw, "reason", str),
        _field(raw, "merged", int) if "merged" in raw else 0,
        tuple(_field(raw, "context_failed", list)) if "context_failed" in raw else (),
    )


def _parse(data: Mapping[str, Any]) -> RunRecord:
    rejected = _field(data, "rejected", dict)
    if not all(isinstance(k, str) and type(v) is int for k, v in rejected.items()):
        raise RecordError("`rejected` in the run record must map names to counts")
    incomplete = _field(data, "incomplete", list)
    if not all(isinstance(p, str) for p in incomplete):
        raise RecordError("`incomplete` in the run record must list strings")
    usage = _field(data, "usage", dict)
    unknown = {key for key in usage if usage_role(key) not in ROLES}
    if unknown:
        raise RecordError(f"`usage` in the run record has unknown roles: {', '.join(sorted(unknown))}")
    fields: dict[str, Any] = {
        **{name: _field(data, name, str) for name in _STRINGS},
        **{name: _field(data, name, (str, type(None))) for name in _OPTIONAL_STRINGS},
        **{name: _field(data, name, int) for name in _INTEGERS},
        **{name: _field(data, name, int) if name in data else 0 for name in _INTEGERS_ADDED_LATER},
    }
    return RunRecord(
        schema_version=SCHEMA_VERSION,
        **fields,
        trigger=_choice(data, "trigger", TRIGGER_KINDS),
        outcome=_choice(data, "outcome", OUTCOMES),
        rejected=dict(rejected),
        incomplete=tuple(incomplete),
        usage={role: _role_usage(role, raw) for role, raw in usage.items()},
        total_usd=float(_field(data, "total_usd", (int, float))),
        subscription_usd=float(_field(data, "subscription_usd", (int, float))) if "subscription_usd" in data else 0.0,
        dry_run=_field(data, "dry_run", bool),
        orchestration=_orchestration(data["orchestration"]) if data.get("orchestration") is not None else None,
    )


_ACTIONS: Mapping[type, str] = {
    Approve: "approve",
    KeepApproval: "keep",
    Dismiss: "dismiss",
    WouldApprove: "would_approve",
    WouldNotApprove: "would_not_approve",
    Nothing: "none",
}


def _action_reason(action: Action) -> str | None:
    if isinstance(action, WouldNotApprove):
        return "; ".join(action.reasons)
    return getattr(action, "reason", None)


NO_COVERAGE = Coverage()
NO_ACTION = Nothing()


def build_record(
    *,
    sift_version: str,
    repository: str,
    pr_number: int,
    head_sha: str,
    trigger: TriggerKind,
    started_at: str,
    finished_at: str,
    mode: Mode,
    dry_run: bool,
    usage: Mapping[str, RoleUsage],
    skipped: str | None = None,
    error: str | None = None,
    files_reviewed: int = 0,
    candidates: int = 0,
    verified: Sequence[Verified] = (),
    triage: Triage | None = None,
    coverage: Coverage = NO_COVERAGE,
    action: Action = NO_ACTION,
    check: CheckOutput | None = None,
    threads_resolved: int = 0,
    threads_still_open: int = 0,
    orchestration: OrchestrationNote | None = None,
) -> RunRecord:
    rejections = Counter[str](v.verdict.kind for v in verified if isinstance(v.verdict, Rejected))
    inline = len(triage.inline) if triage else 0
    return RunRecord(
        schema_version=SCHEMA_VERSION,
        sift_version=sift_version,
        repository=repository,
        pr_number=pr_number,
        head_sha=head_sha,
        trigger=trigger,
        started_at=started_at,
        finished_at=finished_at,
        outcome="error" if error else "skipped" if skipped else "reviewed",
        skip_reason=error or skipped,
        files_reviewed=files_reviewed,
        candidates=candidates,
        confirmed=len(verified) - sum(rejections.values()),
        posted_inline=0 if dry_run else inline,
        in_summary=len(triage.summary) if triage else 0,
        repeats=triage.repeats if triage else 0,
        dismissed=triage.dismissed if triage else 0,
        rejected=dict(rejections),
        incomplete=coverage.problems,
        usage=dict(usage),
        total_usd=round(sum(u.usd for u in usage.values() if u.billing == "api"), 6),
        subscription_usd=round(sum(u.usd for u in usage.values() if u.billing == "subscription"), 6),
        approval_mode=mode.value,
        approval_action=_ACTIONS[type(action)],
        approval_reason=_action_reason(action),
        check_conclusion=check.conclusion if check else None,
        dry_run=dry_run,
        threads_resolved=0 if dry_run else threads_resolved,
        threads_still_open=threads_still_open,
        orchestration=orchestration,
    )


def error_record(
    *,
    sift_version: str,
    repository: str,
    pr_number: int,
    trigger: TriggerKind,
    started_at: str,
    finished_at: str,
    mode: Mode,
    dry_run: bool,
    error: BaseException,
) -> RunRecord:
    """The record of a run that crashed. Only the exception's type is kept; the job log has the rest."""
    return build_record(
        sift_version=sift_version,
        repository=repository,
        pr_number=pr_number,
        head_sha="",
        trigger=trigger,
        started_at=started_at,
        finished_at=finished_at,
        mode=mode,
        dry_run=dry_run,
        usage={},
        error=type(error).__name__,
    )


def _tokens(n: int) -> str:
    return f"{n:,}"


def render_summary(record: RunRecord) -> str:
    """The markdown shown on the workflow run's summary page."""
    lines = [
        f"### Sift run: {record.repository}#{record.pr_number}",
        "",
        f"Outcome: **{record.outcome}**"
        + (f" ({record.skip_reason})" if record.skip_reason else "")
        + (" (dry run)" if record.dry_run else ""),
        "",
    ]
    if record.orchestration:
        note = record.orchestration
        lines += [f"Plan: **{note.mode}**, {note.reason}; {note.merged} candidate(s) merged before verification", ""]
    if record.outcome == "reviewed":
        lines += [
            "| Findings | |",
            "|---|---|",
            f"| Candidates from the finder | {record.candidates} |",
            f"| Confirmed by the verifier | {record.confirmed} |",
            f"| Posted inline | {record.posted_inline} |",
            f"| Listed in the summary | {record.in_summary} |",
            f"| Repeats and dismissed | {record.repeats} and {record.dismissed} |",
            f"| Earlier threads resolved and still open | {record.threads_resolved} and {record.threads_still_open} |",
            "",
            f"Approval ({record.approval_mode}): {record.approval_action}"
            + (f", {record.approval_reason}" if record.approval_reason else ""),
            f"Check: {record.check_conclusion or 'none'}",
        ]
        if record.incomplete:
            lines.append("Incomplete: " + "; ".join(record.incomplete))
        lines.append("")
    if record.usage:
        lines += ["| Role | Model | Calls | Tokens in | Tokens out | Cost |", "|---|---|---:|---:|---:|---:|"]
        lines += [
            f"| {usage_role(key)} | {u.model} | {u.calls} | {_tokens(u.prompt_tokens)} "
            f"| {_tokens(u.completion_tokens)} | ${u.usd:.4f}{'*' if u.billing == 'subscription' else ''} |"
            for key, u in record.usage.items()
        ]
        lines.append("")
    lines.append(f"Total cost: ${record.total_usd:.4f}")
    if record.subscription_usd:
        lines.append(f"Subscription cost (*): ${record.subscription_usd:.4f}, {subscription_note('coding agent')}")
    return "\n".join(lines) + "\n"
