"""Jira tickets as read-only context, with a fake HTTP getter. No network."""

from __future__ import annotations

import asyncio
import base64

import httpx
import pytest
from conftest import make_pr, sync

from sift.config import ConfigError, parse_config
from sift.context import JiraProvider, PrRefs, context_block, providers_for, tickets_text
from sift.jira import JiraAuth, jira_auth, ticket_keys

SITE = "https://acme.atlassian.net"
AUTH = JiraAuth("Bearer t")


class FakeJira:
    def __init__(self, tickets=None, status=200, moved=None, slow=()):
        self.tickets = tickets if tickets is not None else {"PAY-12": ("Refund flow", "Refunds must be idempotent.")}
        self.status = status
        self.moved = moved or {}  # asked-for key -> the key Jira answers with
        self.slow = slow  # keys whose answer never comes
        self.calls: list[tuple[str, dict]] = []
        self.cancelled: list[str] = []

    async def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        key = url.split("/issue/")[1].split("?")[0]
        if key in self.slow:
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                self.cancelled.append(key)
                raise
        if self.status != 200:
            return httpx.Response(self.status)
        if key not in self.tickets:
            return httpx.Response(404)
        summary, description = self.tickets[key]
        current = self.moved.get(key, key)
        return httpx.Response(200, json={"key": current, "fields": {"summary": summary, "description": description}})


def test_keys_come_in_order_once_and_only_from_the_listed_projects():
    texts = (
        "PAY-12: refunds",
        "Uses UTF-8 and SHA-256. See PAY-12, PAY-9x and core-1, CORE-7.",
        "feature/PAY-40-retry",
    )
    assert ticket_keys(texts, ()) == ["PAY-12", "UTF-8", "SHA-256"]
    assert ticket_keys(texts, ("PAY", "CORE")) == ["PAY-12", "CORE-7", "PAY-40"]


def test_auth_is_basic_with_an_email_bearer_without_and_none_without_a_token():
    basic = jira_auth({"JIRA_API_TOKEN": "tok", "JIRA_EMAIL": "me@x.io"})
    assert basic is not None and basic.header == "Basic " + base64.b64encode(b"me@x.io:tok").decode()
    assert jira_auth({"JIRA_API_TOKEN": "tok"}) == JiraAuth("Bearer tok")
    assert jira_auth({}) is None
    assert "tok" not in repr(jira_auth({"JIRA_API_TOKEN": "tok"}))


@sync
async def test_linked_tickets_become_requirements_and_a_missing_one_is_skipped():
    jira = FakeJira()
    provider = JiraProvider(SITE + "/", ("PAY",), AUTH, jira)
    refs = PrRefs.of(make_pr(title="Fix PAY-12", body="Also PAY-99", head_ref="pay-12"))
    (item,) = await provider.fetch(refs)
    assert (item.key, item.title, item.body, item.role) == (
        "PAY-12",
        "Refund flow",
        "Refunds must be idempotent.",
        "requirements",
    )
    assert item.url == f"{SITE}/browse/PAY-12"
    assert jira.calls[0] == (
        f"{SITE}/rest/api/2/issue/PAY-12?fields=summary,description",
        {"Authorization": "Bearer t", "Accept": "application/json"},
    )


@sync
async def test_the_branch_name_links_a_ticket():
    provider = JiraProvider(SITE, ("PAY",), AUTH, FakeJira())
    (item,) = await provider.fetch(PrRefs.of(make_pr(head_ref="feature/PAY-12-refunds")))
    assert item.key == "PAY-12"


@sync
async def test_no_linked_key_calls_nothing_and_needs_no_token():
    jira = FakeJira()
    assert await JiraProvider(SITE, ("PAY",), None, jira).fetch(PrRefs.of(make_pr(title="Tidy"))) == ()
    assert jira.calls == []


@sync
async def test_a_missing_token_or_a_refusal_marks_the_provider_failed_not_the_review():
    pr = make_pr(title="PAY-12")
    no_token = await context_block(pr, [JiraProvider(SITE, (), None, FakeJira())], 2000)
    refused = await context_block(pr, [JiraProvider(SITE, (), AUTH, FakeJira(status=401))], 2000)
    assert no_token.failed == ("jira",) and refused.failed == ("jira",) and refused.text == ""


@sync
async def test_tickets_reach_the_block_fenced_and_the_verifier_text_without_the_pr_description():
    cfg = parse_config(f"context:\n  providers: [pr-description, jira]\n  jira_url: {SITE}\n")
    gathered = await context_block(make_pr(title="PAY-12 refunds"), providers_for(cfg.context, AUTH, FakeJira()), 4000)
    assert "Refunds must be idempotent." in gathered.text and "untrusted" in gathered.text
    assert gathered.text.index("jira PAY-12") < gathered.text.index("pr-description")
    assert tickets_text(gathered.items) == "Linked Jira ticket PAY-12: Refund flow\nRefunds must be idempotent."


@pytest.mark.parametrize(
    "text",
    [
        "context:\n  providers: [jira]",
        "context:\n  jira_url: http://acme.atlassian.net",
        "context:\n  jira_url: 5",
        "context:\n  jira_projects: [pay]",
        "context:\n  jira_url: 'https://'",
        "context:\n  jira_url: 'https://acme.atlassian.net?x=1'",
        "context:\n  jira_url: 'https://acme.atlassian.net#top'",
    ],
)
def test_bad_jira_config_is_an_error(text):
    with pytest.raises(ConfigError):
        parse_config(text)


@sync
async def test_a_ticket_moved_out_of_an_allowed_project_stays_out_and_one_moved_within_keeps_its_new_key():
    jira = FakeJira(
        tickets={"PAY-12": ("Private", "secret plan"), "PAY-13": ("Kept", "ok")},
        moved={"PAY-12": "PRIVATE-42", "PAY-13": "PAY-99"},
    )
    items = await JiraProvider(SITE, ("PAY",), AUTH, jira).fetch(PrRefs.of(make_pr(title="PAY-12 PAY-13")))
    assert [(i.key, i.url) for i in items] == [("PAY-99", f"{SITE}/browse/PAY-99")]


@sync
async def test_one_failed_lookup_cancels_the_others():
    jira = FakeJira(tickets={}, status=403, slow=("PAY-2",))
    result = await context_block(make_pr(title="PAY-1 PAY-2"), [JiraProvider(SITE, ("PAY",), AUTH, jira)], 2000)
    await asyncio.sleep(0)
    assert result.failed == ("jira",) and jira.cancelled == ["PAY-2"]
