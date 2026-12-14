"""Jira tickets linked from a PR, as read-only context for the reviewers.

Sift reads the tickets itself, with the reviewer's own Jira token, and hands their text to the models inside the
untrusted context block. No model gets a Jira tool, so a PR cannot steer one into the tracker. A ticket is linked
when its key, such as `PAY-123`, appears in the PR's title, description or branch name.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

import httpx

MAX_TICKETS = 3
_KEY = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9_]+)-([1-9][0-9]*)(?![A-Za-z0-9])")


class JiraError(RuntimeError):
    pass


@dataclass(frozen=True)
class JiraAuth:
    """The `Authorization` header for Jira. Kept out of `repr`, so it never reaches a log."""

    header: str = field(repr=False)


def jira_auth(env: Mapping[str, str]) -> JiraAuth | None:
    """Basic auth for Jira Cloud when `JIRA_EMAIL` is set, else a bearer personal access token for Jira Server or
    Data Center. None when `JIRA_API_TOKEN` is not set."""
    token = env.get("JIRA_API_TOKEN")
    if not token:
        return None
    if email := env.get("JIRA_EMAIL"):
        return JiraAuth("Basic " + base64.b64encode(f"{email}:{token}".encode()).decode())
    return JiraAuth(f"Bearer {token}")


def ticket_keys(texts: Iterable[str], projects: Sequence[str], limit: int = MAX_TICKETS) -> list[str]:
    """Ticket keys in the texts, in order, each once. With `projects`, only keys of those projects count, so words
    such as `UTF-8` or `SHA-256` are never looked up."""
    allowed = {p.upper() for p in projects}
    keys = (
        f"{project}-{number}"
        for text in texts
        for project, number in _KEY.findall(text)
        if not allowed or project in allowed
    )
    return list(dict.fromkeys(keys))[:limit]


@dataclass(frozen=True)
class Ticket:
    key: str
    summary: str
    description: str
    url: str


Get = Callable[[str, Mapping[str, str]], Awaitable[httpx.Response]]
"""(url, headers) -> the response. `run` passes its `jira_get`, which makes the network call; a test, a fake."""


def project_of(key: str) -> str:
    return key.rpartition("-")[0]


async def read_ticket(base_url: str, key: str, auth: JiraAuth, get: Get) -> Ticket | None:
    """One ticket through Jira's REST API v2, which Cloud, Server and Data Center all serve, with the description
    as plain text. None when there is no such ticket, or this login cannot see it. A ticket moved to another
    project comes back under its current key, which is what `Ticket.key` holds."""
    base = base_url.rstrip("/")
    response = await get(
        f"{base}/rest/api/2/issue/{key}?fields=summary,description",
        {"Authorization": auth.header, "Accept": "application/json"},
    )
    if response.status_code == 404:
        return None
    if response.status_code in (401, 403):
        raise JiraError(f"Jira refused the token ({response.status_code}); check JIRA_API_TOKEN and JIRA_EMAIL")
    if response.status_code != 200:
        raise JiraError(f"Jira answered {response.status_code} for {key}")
    try:
        data = response.json()
    except ValueError:
        raise JiraError(f"Jira's answer for {key} is not JSON") from None
    fields = data.get("fields") if isinstance(data, dict) else None
    if not isinstance(fields, dict):
        raise JiraError(f"Jira's answer for {key} has no fields")
    current = data.get("key")
    if not isinstance(current, str) or not _KEY.fullmatch(current):
        raise JiraError(f"Jira's answer for {key} has no ticket key")
    summary, description = fields.get("summary"), fields.get("description")
    return Ticket(
        current,
        summary if isinstance(summary, str) else "",
        description if isinstance(description, str) else "",
        f"{base}/browse/{current}",
    )
