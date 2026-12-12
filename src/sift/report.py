"""The weekly usage report: read the run records that Sift's action uploaded as artifacts and add them up.

Only `fetch_records` touches the network. `aggregate` and `render_report` are pure.
"""

from __future__ import annotations

import io
import zipfile
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sift.github import GitHub, GitHubError
from sift.usage import Billing, RecordError, RunRecord, UnsupportedVersion, usage_role

ARTIFACT_PREFIX = "sift-run-"
MAX_RECORD_BYTES = 1_000_000


@dataclass(frozen=True)
class Fetched:
    records: tuple[RunRecord, ...]
    unreadable: int = 0
    unsupported: int = 0


def in_window(artifacts: Iterable[dict], since: datetime) -> tuple[list[dict], int]:
    """The live `sift-run-*` artifacts created since `since`, and how many had no usable creation time."""
    chosen: list[dict] = []
    unreadable = 0
    for artifact in artifacts:
        if not str(artifact.get("name", "")).startswith(ARTIFACT_PREFIX) or artifact.get("expired"):
            continue
        try:
            created = datetime.fromisoformat(artifact["created_at"])
        except (KeyError, TypeError, ValueError):
            unreadable += 1
            continue
        if created >= since:
            chosen.append(artifact)
    return chosen, unreadable


def read_records(archive: bytes) -> list[RunRecord]:
    """Every `.json` file in an artifact zip, parsed as a run record."""
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
            names = [n for n in zipped.namelist() if n.endswith(".json")]
            if not names:
                raise RecordError("the artifact holds no JSON file")
            texts = []
            for name in names:
                with zipped.open(name) as member:
                    data = member.read(MAX_RECORD_BYTES + 1)
                if len(data) > MAX_RECORD_BYTES:
                    raise RecordError(f"{name} in the artifact is too large to be a run record")
                texts.append(data.decode("utf-8", errors="replace"))
    except zipfile.BadZipFile as error:
        raise RecordError(f"the artifact is not a zip file: {error}") from error
    return [RunRecord.from_json(text) for text in texts]


def fetch_records(gh: GitHub, since: datetime) -> Fetched:
    chosen, unreadable = in_window(gh.artifacts(), since)
    records: list[RunRecord] = []
    unsupported = 0
    for artifact in chosen:
        try:
            records.extend(read_records(gh.artifact_zip(artifact["id"])))
        except UnsupportedVersion:
            unsupported += 1
        except RecordError:
            unreadable += 1
        except GitHubError as error:
            if error.status not in (404, 410):
                raise
            unreadable += 1
    return Fetched(tuple(records), unreadable, unsupported)


@dataclass(frozen=True)
class RoleRow:
    role: str
    model: str
    billing: Billing
    calls: int
    prompt_tokens: int
    completion_tokens: int
    usd: float


@dataclass(frozen=True)
class PullRequestRow:
    pr_number: int
    runs: int
    posted_inline: int
    usd: float
    last_approval_action: str


@dataclass(frozen=True)
class Report:
    runs: int
    prs_reviewed: int
    skipped: int
    errors: int
    posted_inline: int
    incomplete: int
    total_usd: float
    subscription_usd: float
    roles: tuple[RoleRow, ...]
    approvals: dict[str, int]
    pull_requests: tuple[PullRequestRow, ...]


def _last_approval_action(runs: Sequence[RunRecord]) -> str:
    reviewed = [r for r in runs if r.outcome == "reviewed"]
    return max(reviewed, key=lambda r: r.finished_at).approval_action if reviewed else "none"


def aggregate(records: Sequence[RunRecord]) -> Report:
    outcomes = Counter(r.outcome for r in records)
    reviewed = [r for r in records if r.outcome == "reviewed"]

    spent: dict[tuple[str, str, Billing], RoleRow] = {}
    for record in records:
        for key, usage in record.usage.items():
            role = usage_role(key)
            row = spent.get((role, usage.model, usage.billing)) or RoleRow(
                role, usage.model, usage.billing, 0, 0, 0, 0.0
            )
            spent[(role, usage.model, usage.billing)] = RoleRow(
                role,
                usage.model,
                usage.billing,
                row.calls + usage.calls,
                row.prompt_tokens + usage.prompt_tokens,
                row.completion_tokens + usage.completion_tokens,
                row.usd + usage.usd,
            )

    by_pr: dict[int, list[RunRecord]] = defaultdict(list)
    for record in records:
        by_pr[record.pr_number].append(record)

    return Report(
        runs=len(records),
        prs_reviewed=len({r.pr_number for r in reviewed}),
        skipped=outcomes["skipped"],
        errors=outcomes["error"],
        posted_inline=sum(r.posted_inline for r in records),
        incomplete=sum(1 for r in reviewed if r.incomplete),
        total_usd=sum(r.total_usd for r in records),
        subscription_usd=sum(r.subscription_usd for r in records),
        roles=tuple(row for _, row in sorted(spent.items())),
        approvals=dict(sorted(Counter(r.approval_action for r in reviewed).items())),
        pull_requests=tuple(
            PullRequestRow(
                number,
                len(runs),
                sum(r.posted_inline for r in runs),
                sum(r.total_usd for r in runs),
                _last_approval_action(runs),
            )
            for number, runs in sorted(by_pr.items())
        ),
    )


def render_report(report: Report, *, repository: str, days: int, unreadable: int = 0, unsupported: int = 0) -> str:
    lines = [f"## Sift usage for {repository}, last {days} days", ""]
    if unreadable or unsupported:
        lines += [
            f"Left out: {unreadable} unreadable record(s) and {unsupported} record(s) from another schema version.",
            "",
        ]
    if not report.runs:
        return "\n".join(lines + ["No Sift runs in this period.", ""])
    lines += [
        "| Totals | |",
        "|---|---:|",
        f"| Runs | {report.runs} |",
        f"| PRs reviewed | {report.prs_reviewed} |",
        f"| Skipped runs | {report.skipped} |",
        f"| Errored runs | {report.errors} |",
        f"| Findings posted inline | {report.posted_inline} |",
        f"| Incomplete reviews | {report.incomplete} |",
        f"| Total cost | ${report.total_usd:.4f} |",
        *([f"| Subscription cost, not billed | ${report.subscription_usd:.4f} |"] if report.subscription_usd else []),
        "",
    ]
    if report.roles:
        lines += [
            "### Cost by role and model",
            "",
            "| Role | Model | Billing | Calls | Tokens in | Tokens out | Cost |",
            "|---|---|---|---:|---:|---:|---:|",
        ]
        lines += [
            f"| {r.role} | {r.model} | {r.billing} | {r.calls} | {r.prompt_tokens:,} | {r.completion_tokens:,} "
            f"| ${r.usd:.4f} |"
            for r in report.roles
        ]
        lines.append("")
    if report.approvals:
        lines += ["### Approval actions", "", "| Action | Reviews |", "|---|---:|"]
        lines += [f"| {action} | {count} |" for action, count in report.approvals.items()]
        lines.append("")
    lines += [
        "### Pull requests",
        "",
        "| PR | Runs | Findings posted | Cost | Last approval action |",
        "|---|---:|---:|---:|---|",
    ]
    lines += [
        f"| #{p.pr_number} | {p.runs} | {p.posted_inline} | ${p.usd:.4f} | {p.last_approval_action} |"
        for p in report.pull_requests
    ]
    return "\n".join(lines) + "\n"


def build_report(gh: GitHub, *, repository: str, days: int, now: datetime) -> str:
    fetched = fetch_records(gh, now - timedelta(days=days))
    return render_report(
        aggregate(fetched.records),
        repository=repository,
        days=days,
        unreadable=fetched.unreadable,
        unsupported=fetched.unsupported,
    )
