"""Merge duplicates, skip repeats and dismissed findings, rank, and cap.

Major and blocker findings always post inline. The inline cap applies only to lower severities: they fill
the slots the major ones leave, and the rest go to the summary. REVIEW.md rule findings have their own cap and
come after defects, so they never crowd out a real bug.

Fingerprints come from the quoted code, not line numbers, so they survive pushes that
only move lines. Sift reads the fingerprints hidden in its own earlier comments, so
nothing is posted twice and nothing a person dismissed comes back.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from sift.config import ReviewConfig
from sift.domain import Candidate, Confirmed, Finding, Rejected, Severity, Triage, Verified

LINE_SLACK = 3
TEXT_SIMILARITY = 0.35
ALWAYS_INLINE = Severity.MAJOR
SEVERITY_WEIGHT = {Severity.BLOCKER: 8.0, Severity.MAJOR: 4.0, Severity.MINOR: 2.0, Severity.NIT: 1.0}

FINGERPRINT_MARKER = re.compile(r"<!--\s*sift:fp=([0-9a-f]{12})\s*-->")

_WORD = re.compile(r"[a-z0-9_]+")
_STOP = frozenset("the a an is are be to of in on for and or if this that it with when not can may will".split())


def fingerprint_marker(fingerprint: str) -> str:
    return f"<!-- sift:fp={fingerprint} -->"


def _tokens(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 2}


def _similarity(a: str, b: str) -> float:
    ta, tb = _tokens(a), _tokens(b)
    return len(ta & tb) / len(ta | tb) if ta and tb else 0.0


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def fingerprint(path: str, evidence: str) -> str:
    return hashlib.sha256(f"{path}\n{_squash(evidence)}".encode()).hexdigest()[:12]


@dataclass(frozen=True)
class _Entry:
    candidate: Candidate
    confirmed: Confirmed
    fingerprint: str

    @property
    def strength(self) -> tuple[bool, int, float, int]:
        """A defect outranks any rule finding, so a group that holds a real bug is led by it and stays blocking."""
        confirmed = self.confirmed
        return confirmed.rule is None, confirmed.severity, confirmed.confidence, self.candidate.finder_confidence or 0


def same_cause(a: Candidate, b: Candidate, evidence: tuple[str, str] | None = None) -> bool:
    """Whether two candidates are one defect: lines that touch in one file, and the same quoted evidence once
    verified, or alike words in their titles and bodies. Triage and the pre-verify merge share this test."""
    sa, sb = a.span, b.span
    if sa.path != sb.path or sa.start > sb.end + LINE_SLACK or sb.start > sa.end + LINE_SLACK:
        return False
    if evidence is not None and _squash(evidence[0]) == _squash(evidence[1]):
        return True
    return _similarity(f"{a.title} {a.body}", f"{b.title} {b.body}") >= TEXT_SIMILARITY


def _same_cause(a: _Entry, b: _Entry) -> bool:
    return same_cause(a.candidate, b.candidate, (a.confirmed.evidence, b.confirmed.evidence))


def _groups(entries: Sequence[_Entry]) -> list[list[_Entry]]:
    """Greedy merge: the strongest entry leads each group of findings with one root cause."""
    groups: list[list[_Entry]] = []
    for entry in sorted(entries, key=lambda e: e.strength, reverse=True):
        for group in groups:
            if _same_cause(group[0], entry):
                group.append(entry)
                break
        else:
            groups.append([entry])
    return groups


def _finding(group: list[_Entry]) -> Finding:
    lead = group[0]
    others = dict.fromkeys(e.candidate.lens for e in group[1:] if e.candidate.lens != lead.candidate.lens)
    return Finding(
        candidate=lead.candidate,
        confirmed=lead.confirmed,
        fingerprint=lead.fingerprint,
        score=SEVERITY_WEIGHT[lead.confirmed.severity] * lead.confirmed.confidence,
        also_found_by=tuple(others),
    )


def _order(finding: Finding) -> tuple[float, str, int]:
    return -finding.score, finding.span.path, finding.span.start


def triage(
    verified: Sequence[Verified], review: ReviewConfig, previous: Collection[str], dismissed: Collection[str]
) -> Triage:
    """`previous` holds fingerprints of Sift's earlier comments on this PR, `dismissed` those with a thumbs-down."""
    entries: list[_Entry] = []
    rejected = 0
    for item in verified:
        verdict = item.verdict
        if isinstance(verdict, Rejected) or verdict.category in review.disabled:
            rejected += 1
        else:
            entries.append(_Entry(item.candidate, verdict, fingerprint(item.candidate.span.path, verdict.evidence)))

    fresh: list[Finding] = []
    carried: list[Finding] = []
    dismissed_count = 0
    for group in _groups(entries):
        fingerprints = {e.fingerprint for e in group}
        if fingerprints & set(dismissed):
            dismissed_count += 1
        elif fingerprints & set(previous):
            carried.append(_finding(group))
        else:
            fresh.append(_finding(group))

    defects = [f for f in fresh if f.rule is None]
    eligible = sorted((f for f in defects if f.severity >= review.min_severity), key=_order)
    below = [f for f in defects if f.severity < review.min_severity]
    rules = sorted((f for f in fresh if f.rule is not None), key=_order)
    major = [f for f in eligible if f.severity >= ALWAYS_INLINE]
    lesser = [f for f in eligible if f.severity < ALWAYS_INLINE]
    slots, rule_cap = max(review.max_inline_findings - len(major), 0), review.max_rule_findings
    return Triage(
        inline=tuple(sorted(major + lesser[:slots], key=_order) + rules[:rule_cap]),
        summary=tuple(sorted(lesser[slots:] + below + rules[rule_cap:], key=_order)),
        carried=tuple(sorted(carried, key=_order)),
        dismissed=dismissed_count,
        rejected=rejected,
    )
