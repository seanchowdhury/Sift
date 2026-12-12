"""Outside context for a review: what the PR says it is for.

The verifier uses it to say why a finding matters, and the summarizer to say what the PR does and why.
A `ContextProvider` returns plain text, so a source such as Jira can sit beside the PR description later.
Everything here is written by people outside Sift's control, so it reaches a model only as untrusted data.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from sift.domain import PullRequestFacts
from sift.github import GitHubError

log = logging.getLogger("sift")

MAX_LINKED_ISSUES = 3
MAX_CONTEXT_CHARS = 6000

_LINKED = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?|refs?|see|part of)\s*:?\s+#(\d+)\b", re.IGNORECASE)

IssueReader = Callable[[int], tuple[str, str] | None]
"""(title, body) of an issue in the PR's repository, or None when there is none."""


class ContextProvider(Protocol):
    def context(self, pr: PullRequestFacts) -> str: ...


def linked_issues(text: str, own_number: int) -> list[int]:
    """Issue numbers the text links with words such as "Fixes #12", in order, each once, never the PR itself."""
    numbers = (int(n) for n in _LINKED.findall(text))
    return [n for n in dict.fromkeys(numbers) if n != own_number][:MAX_LINKED_ISSUES]


@dataclass(frozen=True)
class PrDescription:
    """The PR's title and description, and the issues it links."""

    read_issue: IssueReader

    def context(self, pr: PullRequestFacts) -> str:
        parts = [f"PR title: {pr.title}"] if pr.title else []
        if pr.body.strip():
            parts.append(f"PR description:\n{pr.body.strip()}")
        for number in linked_issues(pr.body, pr.number):
            try:
                issue = self.read_issue(number)
            except GitHubError as error:
                log.warning("could not read linked issue #%d: %s", number, error)
                continue
            if issue:
                title, body = issue
                parts.append(f"Linked issue #{number}: {title}\n{body.strip()}".rstrip())
        return "\n\n".join(parts)[:MAX_CONTEXT_CHARS]
