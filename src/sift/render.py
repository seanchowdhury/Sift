"""Turn the pipeline's results into GitHub text: inline comments, the review body, the check run."""

from __future__ import annotations

import math
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from sift.approval import (
    Action,
    Approve,
    Dismiss,
    KeepApproval,
    Nothing,
    WouldApprove,
    WouldNotApprove,
    approval_marker,
    withdrawn_marker,
)
from sift.domain import Coverage, Finding, PrSummary, Severity, Span, Triage
from sift.triage import fingerprint_marker

_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
_MENTION = re.compile(r"@(?=[\w-])")
RULE_LABEL = "Rule:"


def patch_lines(patch: str | None) -> frozenset[int]:
    """New-file line numbers a diff shows (added and context lines), where GitHub accepts a comment."""
    visible: set[int] = set()
    line = 0
    for text in (patch or "").splitlines():
        hunk = _HUNK.match(text)
        if hunk:
            line = int(hunk.group(1))
        elif line and text.startswith(("+", " ")):
            visible.add(line)
            line += 1
    return frozenset(visible)


@dataclass(frozen=True)
class InlineComment:
    path: str
    line: int
    start_line: int | None
    body: str

    def as_api(self) -> dict:
        payload: dict = {"path": self.path, "line": self.line, "side": "RIGHT", "body": self.body}
        if self.start_line is not None:
            payload |= {"start_line": self.start_line, "start_side": "RIGHT"}
        return payload


def anchor(span: Span, visible: frozenset[int]) -> tuple[int, int | None] | None:
    """Pick `(line, start_line)` inside the diff for a finding's span, or None when it is outside."""
    shown = [n for n in range(span.start, span.end + 1) if n in visible]
    if not shown:
        return None
    if len(shown) == span.end - span.start + 1 and len(shown) > 1:
        return span.end, span.start
    return shown[0], None


def clean(text: str) -> str:
    """Keep model text from pinging people or forging Sift's hidden markers."""
    return _MENTION.sub("@​", text.replace("<!--", "&lt;!--"))


MIN_SECRET_LENGTH = 8
REDACTED = "[redacted]"


def secret_values(env: Mapping[str, str], extra: Iterable[str] = ()) -> frozenset[str]:
    """Values in `env` that look like credentials (`*_API_KEY`, `*_TOKEN`, `*_SECRET*`), plus `extra`.
    Values shorter than 8 characters are left out: redacting them would mangle ordinary text."""
    named = (
        value
        for name, value in env.items()
        if name.upper().endswith(("_API_KEY", "_TOKEN")) or "_SECRET" in name.upper()
    )
    return frozenset(v for v in (*named, *extra) if len(v) >= MIN_SECRET_LENGTH)


def redact(text: str, secrets: Collection[str]) -> str:
    """Replace every known secret in `text` with `[redacted]`, longest first so a secret holding another goes whole."""
    for secret in sorted(secrets, key=len, reverse=True):
        text = text.replace(secret, REDACTED)
    return text


def redact_review(review: RenderedReview, secrets: Collection[str]) -> RenderedReview:
    return RenderedReview(
        redact(review.body, secrets), tuple(replace(c, body=redact(c.body, secrets)) for c in review.comments)
    )


def redact_check(output: CheckOutput, secrets: Collection[str]) -> CheckOutput:
    return replace(output, title=redact(output.title, secrets), summary=redact(output.summary, secrets))


def _fence(code: str) -> str:
    longest = max((len(m) for m in re.findall(r"`+", code)), default=0)
    return "`" * max(3, longest + 1)


def _badge(severity: Severity) -> str:
    return severity.label.capitalize()


def _title(finding: Finding) -> str:
    """`Rule: <name> · <title>` for a finding that cites a REVIEW.md rule, the title alone otherwise."""
    title = clean(finding.candidate.title)
    if finding.rule:
        return f"{RULE_LABEL} {clean(finding.rule)} · {title}"
    return title.replace(RULE_LABEL, "Rule\\:", 1) if title.startswith(RULE_LABEL) else title


def _technical(finding: Finding) -> str:
    candidate = finding.candidate
    parts = [clean(candidate.body)]
    if candidate.suggestion:
        fence = _fence(candidate.suggestion)
        parts.append(f"Suggested change:\n\n{fence}\n{clean(candidate.suggestion)}\n{fence}")
    return "\n\n".join(parts)


def finding_text(finding: Finding, *, dismissible: bool) -> str:
    """With an explanation, the plain version leads and the technical detail folds away. Without one (explain off,
    or the verifier gave none), the technical text shows as before, with the suggestion folded."""
    candidate = finding.candidate
    parts = [f"**{_badge(finding.severity)}** · {_title(finding)}"]
    plain = finding.confirmed.explanation
    if plain:
        parts += [
            clean(plain.problem),
            f"**What could happen:** {clean(plain.scenario)}",
            f"**Why it matters:** {clean(plain.impact)}",
            f"<details><summary>Technical detail</summary>\n\n{_technical(finding)}\n</details>",
        ]
    else:
        parts.append(clean(candidate.body))
        if candidate.suggestion:
            fence = _fence(candidate.suggestion)
            parts.append(
                f"<details><summary>Suggested change</summary>\n\n{fence}\n{clean(candidate.suggestion)}"
                f"\n{fence}\n</details>"
            )
    found_by = ", ".join((candidate.lens, *finding.also_found_by))
    hint = " React with 👎 to dismiss this finding." if dismissible else ""
    parts.append(f"<sub>Found by: {found_by}.{hint}</sub>")
    return "\n\n".join(parts)


def summary_text(summary: PrSummary) -> str:
    lines = [f"**What this PR does:** {clean(summary.does)}"]
    if summary.why:
        lines.append(f"**Why:** {clean(summary.why)}")
    if summary.look:
        lines.append(f"**Where to look:** {clean(summary.look)}")
    return "\n\n".join(lines)


def inline_comment(finding: Finding, visible: frozenset[int]) -> InlineComment | None:
    placed = anchor(finding.span, visible)
    if placed is None:
        return None
    line, start = placed
    return InlineComment(
        finding.span.path,
        line,
        start,
        finding_text(finding, dismissible=True) + "\n" + fingerprint_marker(finding.fingerprint),
    )


@dataclass(frozen=True)
class RenderedReview:
    body: str
    comments: tuple[InlineComment, ...]


def _approval_text(action: Action) -> str:
    match action:
        case Approve(reason):
            return f"**Approved.** {reason.capitalize()}."
        case KeepApproval(reason):
            return f"**Earlier approval kept.** {reason.capitalize()}."
        case Dismiss(_, reason):
            return f"**Earlier approval withdrawn.** {reason.capitalize()}. A person must approve this PR."
        case WouldApprove(reason):
            return f"**Sift would approve this PR.** No approval was submitted ({reason})."
        case WouldNotApprove(reasons):
            return "**Sift would not approve this PR:**\n" + "\n".join(f"- {r}" for r in reasons)
        case Nothing():
            return ""


def _marker_for(action: Action, approval_sha: str | None) -> str:
    if isinstance(action, Dismiss):
        return withdrawn_marker(action.review_id)
    return approval_marker(approval_sha) if approval_sha else ""


def one_line(finding: Finding) -> str:
    return f"- **{_badge(finding.severity)}** `{finding.span}` · {_title(finding)}"


def render_review(
    triage: Triage,
    action: Action,
    coverage: Coverage,
    *,
    files_reviewed: int,
    visible: Mapping[str, frozenset[int]],
    approval_sha: str | None = None,
    threads_resolved: int = 0,
    threads_unresolved: int = 0,
    earlier_open: Sequence[str] = (),
    mechanical: int = 0,
    unpriced: Sequence[str] = (),
    summary: PrSummary | None = None,
    summary_failed: bool = False,
    plan_note: str = "",
) -> RenderedReview:
    """`approval_sha` is the commit named in the hidden approval marker, set only when this review approves.

    `threads_resolved` counts fixed threads Sift resolved, `threads_unresolved` fixed ones it could not resolve, and
    `earlier_open` holds one markdown line per earlier finding that still counts, so this review shows the whole
    current state and Sift can hide its older reviews. `mechanical` counts files left out because they were only
    renamed or changed only in whitespace. `unpriced` names models with no known price, whose cost neither the
    estimate nor the budget counted. `summary` is the plain-English account of the PR that
    opens the review, and `summary_failed` says the summarizer gave none. `plan_note` says how an orchestrated
    review was planned, and is empty for a single review.
    """
    comments: list[InlineComment] = []
    outside: list[Finding] = []
    for finding in triage.inline:
        comment = inline_comment(finding, visible.get(finding.span.path, frozenset()))
        if comment:
            comments.append(comment)
        else:
            outside.append(finding)

    posted = len(triage.inline)
    if coverage.no_pass_completed:
        headline = "Sift could not review this PR: no finder pass completed. Check the workflow logs."
    elif posted:
        headline = f"Sift reviewed {files_reviewed} file(s) and found {posted} issue(s) worth a comment."
    elif triage.summary or triage.carried or earlier_open:
        headline = f"Sift reviewed {files_reviewed} file(s) and found nothing new worth a comment."
    elif not coverage.complete:
        headline = (
            f"Sift reviewed {files_reviewed} file(s) but could not finish, "
            "so no findings does not mean the PR is clean."
        )
    else:
        headline = f"Sift reviewed {files_reviewed} file(s) and found nothing worth a comment."
    sections = [summary_text(summary), headline] if summary else [headline]

    if outside:
        sections.append(
            "**Findings on lines outside the diff**\n\n"
            + "\n\n".join(
                f"`{f.span}`\n\n{finding_text(f, dismissible=False)}\n{fingerprint_marker(f.fingerprint)}"
                for f in outside
            )
        )
    if triage.summary:
        sections.append(
            f"<details><summary>{len(triage.summary)} more finding(s) not posted inline</summary>\n\n"
            + "\n".join(one_line(f) for f in triage.summary)
            + "\n\n</details>"
        )
    open_now = [one_line(f) for f in triage.inline] + list(earlier_open)
    if open_now:
        parts = [f"**{len(open_now)} open finding(s) to address**"]
        if triage.inline:
            parts.append("New in this review:\n" + "\n".join(one_line(f) for f in triage.inline))
        if earlier_open:
            parts.append(f"{len(earlier_open)} earlier finding(s) still open:\n" + "\n".join(earlier_open))
        sections.append("\n\n".join(parts))
    if coverage.problems:
        sections.append("**This review is incomplete:** " + "; ".join(coverage.problems) + ".")
    approval = _approval_text(action)
    if approval:
        sections.append(approval)

    notes = []
    if threads_resolved:
        notes.append(f"{threads_resolved} earlier finding(s) fixed and resolved")
    if threads_unresolved:
        notes.append(
            f"{threads_unresolved} earlier finding(s) fixed, but Sift could not resolve their threads "
            "(the token needs `contents: write`)"
        )
    if triage.dismissed:
        notes.append(f"{triage.dismissed} dismissed")
    if triage.rejected:
        notes.append(f"{triage.rejected} rejected on verification")
    if mechanical:
        notes.append(f"{mechanical} file(s) left out: renamed or changed only in whitespace")
    if summary_failed:
        notes.append("the plain-English PR summary could not be written (see the workflow logs)")
    if unpriced:
        its = "its" if len(unpriced) == 1 else "their"
        notes.append(f"no price known for {', '.join(unpriced)}, so {its} cost was not counted against the budget")
    if plan_note:
        notes.append(plan_note)
    if notes:
        sections.append("<sub>" + " · ".join(notes) + "</sub>")
    marker = _marker_for(action, approval_sha)
    if marker:
        sections.append(marker)
    return RenderedReview(body="\n\n".join(sections), comments=tuple(comments))


OVER_BUDGET_MARKER = "<!-- sift:over-budget -->"
OVERRIDE_HEADROOM = 1.25  # the estimate is within 30% on past runs; suggest a budget a little above it
_OVERRIDE = re.compile(r"<!-- sift:override head=(?P<head>[0-9a-f]{40}) budget=(?P<usd>[0-9.]+) -->")


@dataclass(frozen=True)
class Override:
    """What a thumbs-up on an over-budget comment approves: one review of `head_sha` with `budget_usd`."""

    head_sha: str
    budget_usd: float


def override_marker(override: Override) -> str:
    return f"<!-- sift:override head={override.head_sha} budget={override.budget_usd:g} -->"


def parse_override(body: str) -> Override | None:
    """The override a thumbs-up on this comment would approve, or None when it offers none."""
    match = _OVERRIDE.search(body)
    if not match:
        return None
    try:
        budget = float(match["usd"])
    except ValueError:
        return None
    return Override(match["head"], budget) if math.isfinite(budget) and budget > 0 else None


def claimed_comment(body: str, approver: str, override: Override) -> str:
    """The over-budget comment once a thumbs-up started its review. Without the override marker, a later
    thumbs-up does nothing until Sift posts a new estimate."""
    note = (
        f"**{approver} approved this with a thumbs-up. Sift is reviewing it with a ${override.budget_usd:.2f} budget.**"
    )
    return _OVERRIDE.sub(note, body, count=1)


def over_budget_comment(
    estimate_usd: float, limit_usd: float, max_override_usd: float, *, mechanical: int, head_sha: str
) -> str:
    """The PR comment for a review Sift did not start because its estimate is over the budget."""
    parts = [
        f"Sift did not review this PR. It estimates the review at about **${estimate_usd:.2f}**, "
        f"over the **${limit_usd:.2f}** this run may spend."
    ]
    if mechanical:
        parts.append(
            f"That already leaves out {mechanical} file(s) that were only renamed or changed only in whitespace."
        )
    suggested = min(math.ceil(estimate_usd * OVERRIDE_HEADROOM), max_override_usd)
    if estimate_usd <= max_override_usd:
        command = f"/sift review --budget {suggested:g}"
        parts.append(
            f"Someone with write access can run it anyway with up to ${suggested:g}: react 👍 to this comment "
            f"(Sift checks for one every few minutes), or comment:\n\n```\n{command}\n```"
        )
        parts.append(f"<sub>A comment can allow up to ${max_override_usd:.2f} (`budget.max_override_usd`).</sub>")
        parts.append(override_marker(Override(head_sha, float(suggested))))
    else:
        parts.append(
            f"That is more than a comment can allow (${max_override_usd:.2f}, `budget.max_override_usd` in "
            "`.sift.yml` on the base branch). Split the PR, or raise that limit."
        )
    parts.append(OVER_BUDGET_MARKER)
    return "\n\n".join(parts)


CheckConclusion = Literal["success", "neutral", "failure"]


@dataclass(frozen=True)
class CheckOutput:
    conclusion: CheckConclusion
    title: str
    summary: str


def check_output(
    triage: Triage, fail_on: Severity | None, coverage: Coverage, *, rules_block: bool = False
) -> CheckOutput:
    survivors = triage.survivors
    if fail_on is not None and any(f.blocks(rules_block) and f.severity >= fail_on for f in survivors):
        conclusion: CheckConclusion = "failure"
    elif survivors or not coverage.complete:
        conclusion = "neutral"
    else:
        conclusion = "success"

    if coverage.no_pass_completed:
        title = "Could not review"
    elif survivors:
        title = f"{len(survivors)} finding(s)"
    else:
        title = "No findings" if coverage.complete else "Incomplete review"
    lines = [title + "."]
    lines += [one_line(f) for f in survivors]
    if not coverage.complete:
        lines.append("Incomplete review: " + "; ".join(coverage.problems) + ".")
    return CheckOutput(conclusion, title, "\n".join(lines))
