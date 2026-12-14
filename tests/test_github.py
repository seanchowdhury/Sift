import base64
import json

import httpx
import pytest
import respx

from sift.github import GitHub, GitHubError

API = "https://api.github.test"
REPO = "acme/widgets"


@pytest.fixture
def gh():
    with respx.mock(base_url=API, assert_all_called=False) as mock:
        yield GitHub("tok", REPO, api_url=API), mock


def test_pull_request_maps_the_fields_sift_needs(gh):
    client, mock = gh
    mock.get(f"/repos/{REPO}/pulls/7").respond(
        json={
            "title": "T",
            "user": {"login": "dependabot[bot]", "type": "Bot"},
            "draft": True,
            "base": {"sha": "b1", "repo": {"full_name": REPO}},
            "head": {"sha": "h1", "repo": None},
            "labels": [{"name": "ready"}],
            "additions": 3,
            "deletions": 4,
            "html_url": "https://github.com/acme/widgets/pull/7",
        }
    )
    pr = client.pull_request(7)
    assert (pr.author, pr.author_is_bot, pr.draft) == ("dependabot[bot]", True, True)
    assert (pr.labels, pr.lines_changed) == (("ready",), 7)
    assert pr.is_fork and pr.head_sha == "h1" and pr.base_repo == REPO


def test_requests_are_authenticated(gh):
    client, mock = gh
    route = mock.get(f"/repos/{REPO}/pulls/1/reviews").respond(json=[])
    client.reviews(1)
    assert route.calls[0].request.headers["Authorization"] == "Bearer tok"


def test_lists_are_paginated_until_a_short_page(gh):
    client, mock = gh
    route = mock.get(f"/repos/{REPO}/pulls/1/comments")
    route.side_effect = [
        httpx.Response(200, json=[{"id": i} for i in range(100)]),
        httpx.Response(200, json=[{"id": 100}]),
    ]
    assert len(client.review_comments(1)) == 101
    assert [c.request.url.params["page"] for c in route.calls] == ["1", "2"]


def test_file_text_decodes_base64_and_returns_none_for_404(gh):
    client, mock = gh
    mock.get(f"/repos/{REPO}/contents/a.py").respond(
        json={"type": "file", "encoding": "base64", "content": base64.b64encode(b"print('hi')\n").decode()}
    )
    mock.get(f"/repos/{REPO}/contents/missing.py").respond(404, json={"message": "Not Found"})
    assert client.file_text("a.py", "sha") == "print('hi')\n"
    assert client.file_text("missing.py", "sha") is None


def test_compare_diff_asks_for_the_diff_media_type_and_maps_unavailable_to_none(gh):
    client, mock = gh
    route = mock.get(f"/repos/{REPO}/compare/a...b").respond(text="diff --git a/x b/x\n")
    mock.get(f"/repos/{REPO}/compare/a...gone").respond(404, json={"message": "Not Found"})
    assert client.compare_diff("a", "b").startswith("diff --git")
    assert route.calls[0].request.headers["Accept"] == "application/vnd.github.diff"
    assert client.compare_diff("a", "gone") is None


def test_permission_reads_the_role_name_and_unknown_user_is_none(gh):
    client, mock = gh
    mock.get(f"/repos/{REPO}/collaborators/alice/permission").respond(
        json={"role_name": "maintain", "permission": "write"}
    )
    mock.get(f"/repos/{REPO}/collaborators/ghost/permission").respond(404, json={"message": "x"})
    assert client.permission("alice") == "maintain" and client.permission("ghost") == "none"


def test_create_review_sends_commit_event_and_comments(gh):
    client, mock = gh
    route = mock.post(f"/repos/{REPO}/pulls/7/reviews").respond(json={"id": 1})
    client.create_review(7, commit_id="h1", body="b", event="COMMENT", comments=[{"path": "a", "line": 1, "body": "c"}])
    assert json.loads(route.calls[0].request.content) == {
        "commit_id": "h1",
        "body": "b",
        "event": "COMMENT",
        "comments": [{"path": "a", "line": 1, "body": "c"}],
    }


def test_create_check_run_is_completed_and_named(gh):
    client, mock = gh
    route = mock.post(f"/repos/{REPO}/check-runs").respond(json={"id": 1})
    client.create_check_run(head_sha="h1", name="sift", conclusion="neutral", title="t", summary="s")
    sent = json.loads(route.calls[0].request.content)
    assert sent["name"] == "sift" and sent["status"] == "completed" and sent["conclusion"] == "neutral"


def test_errors_carry_status_and_message(gh):
    client, mock = gh
    mock.post(f"/repos/{REPO}/pulls/7/reviews").respond(422, json={"message": "Can not approve your own pull request"})
    with pytest.raises(GitHubError) as caught:
        client.create_review(7, commit_id="h", body="b", event="APPROVE", comments=[])
    assert caught.value.status == 422 and "own pull request" in str(caught.value)


def test_dismiss_review_uses_the_dismissals_endpoint(gh):
    client, mock = gh
    route = mock.put(f"/repos/{REPO}/pulls/7/reviews/55/dismissals").respond(json={})
    client.dismiss_review(7, 55, "why")
    assert json.loads(route.calls[0].request.content) == {"message": "why", "event": "DISMISS"}


def graphql_page(nodes, *, more=False, cursor=None):
    return {
        "data": {
            "repository": {
                "pullRequest": {
                    "reviewThreads": {"pageInfo": {"hasNextPage": more, "endCursor": cursor}, "nodes": nodes}
                }
            }
        }
    }


def test_review_threads_queries_the_first_comment_and_follows_the_cursor(gh):
    client, mock = gh
    route = mock.post("/graphql")
    route.side_effect = [
        httpx.Response(200, json=graphql_page([{"id": "T1"}], more=True, cursor="c1")),
        httpx.Response(200, json=graphql_page([{"id": "T2"}])),
    ]
    assert [t["id"] for t in client.review_threads(7)] == ["T1", "T2"]
    first, second = (json.loads(call.request.content) for call in route.calls)
    assert first["variables"] == {"owner": "acme", "name": "widgets", "number": 7, "after": None}
    assert second["variables"]["after"] == "c1"
    for field in (
        "reviewThreads(first: 100",
        "isResolved",
        "isOutdated",
        "originalLine",
        "resolvedBy { login }",
        "comments(first: 1)",
        "databaseId",
        "diffHunk",
        "originalCommit { oid }",
    ):
        assert field in first["query"]
    assert route.calls[0].request.headers["Authorization"] == "Bearer tok"


def test_graphql_errors_in_a_200_answer_raise(gh):
    client, mock = gh
    mock.post("/graphql").respond(200, json={"data": None, "errors": [{"message": "Resource not accessible"}]})
    with pytest.raises(GitHubError, match="Resource not accessible"):
        client.review_threads(7)


def test_a_missing_pull_request_and_http_errors_raise(gh):
    client, mock = gh
    route = mock.post("/graphql")
    route.side_effect = [
        httpx.Response(200, json={"data": {"repository": {"pullRequest": None}}}),
        httpx.Response(502, text="bad gateway"),
    ]
    with pytest.raises(GitHubError, match="not found"):
        client.review_threads(7)
    with pytest.raises(GitHubError) as caught:
        client.review_threads(7)
    assert caught.value.status == 502


def test_the_graphql_endpoint_comes_from_the_environment_when_no_api_url_is_given(monkeypatch):
    monkeypatch.setenv("GITHUB_GRAPHQL_URL", "https://ghe.test/api/graphql")
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post("https://ghe.test/api/graphql").respond(json=graphql_page([]))
        assert GitHub("tok", REPO).review_threads(7) == []
        assert route.called


def test_resolve_and_unresolve_send_the_thread_id_through_their_mutations(gh):
    client, mock = gh
    route = mock.post("/graphql").respond(json={"data": {"thread": {}}})
    client.resolve_thread("T1")
    client.unresolve_thread("T1")
    resolve, unresolve = (json.loads(call.request.content) for call in route.calls)
    assert "resolveReviewThread(input: {threadId: $id})" in resolve["query"] and resolve["variables"] == {"id": "T1"}
    assert "unresolveReviewThread(input: {threadId: $id})" in unresolve["query"]


def test_reply_to_comment_posts_to_the_replies_endpoint(gh):
    client, mock = gh
    route = mock.post(f"/repos/{REPO}/pulls/7/comments/55/replies").respond(json={"id": 9})
    client.reply_to_comment(7, 55, "Fixed.")
    assert json.loads(route.calls[0].request.content) == {"body": "Fixed."}


def test_merged_pull_numbers_stops_at_prs_updated_before_since(gh):
    from datetime import UTC, datetime

    client, mock = gh
    since = datetime(2026, 1, 1, tzinfo=UTC)
    page = [
        {"number": 3, "merged_at": "2026-01-05T00:00:00Z", "updated_at": "2026-01-06T00:00:00Z"},
        {"number": 2, "merged_at": None, "updated_at": "2026-01-04T00:00:00Z"},
        {"number": 1, "merged_at": "2025-12-20T00:00:00Z", "updated_at": "2026-01-02T00:00:00Z"},
        "junk",
    ] + [{"number": 100 + n, "merged_at": None, "updated_at": "2025-12-01T00:00:00Z"} for n in range(97)]
    route = mock.get(f"/repos/{REPO}/pulls").respond(json=page)
    assert client.merged_pull_numbers(since) == [3]
    assert len(route.calls) == 1 and route.calls[0].request.url.params["state"] == "closed"
