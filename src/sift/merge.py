"""Fold candidates that several reviewers reported for one defect into one, before the verifier sees them."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from sift.domain import Candidate, Span
from sift.triage import same_cause


def _strength(candidate: Candidate) -> tuple[bool, int, int]:
    """A bug report outranks a rules-pass report, so a group holding both is verified as the bug."""
    return not candidate.from_rules_pass, candidate.finder_confidence or 0, len(candidate.body)


def merge_candidates(candidates: Sequence[Candidate]) -> list[Candidate]:
    """One candidate per root cause, strongest first. The most confident report leads each group, so its span
    and words are what the verifier reads, and the others' spans become `related` and their reviewers join
    `found_by`. Like triage, a candidate joins the first group whose lead it matches."""
    groups: list[list[Candidate]] = []
    for candidate in sorted(candidates, key=_strength, reverse=True):
        for group in groups:
            if same_cause(group[0], candidate):
                group.append(candidate)
                break
        else:
            groups.append([candidate])
    return [_merged(group) for group in groups]


def _merged(group: list[Candidate]) -> Candidate:
    lead, others = group[0], group[1:]
    related: dict[Span, None] = dict.fromkeys(lead.related)
    for member in others:
        for span in (member.span, *member.related):
            if span != lead.span:
                related[span] = None
    found_by = dict.fromkeys(name for member in group for name in member.found_by)
    return replace(lead, found_by=tuple(found_by), related=tuple(related)) if others else lead
