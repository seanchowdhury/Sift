"""The GitHub REST calls Sift makes."""

from __future__ import annotations

import base64
import os
from collections.abc import Iterator, Mapping
from datetime import datetime
from typing import Any

import httpx

from sift.domain import ChangedFile, PullRequestFacts

DEFAULT_API = "https://api.github.com"


class GitHubError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(f"GitHub API {status}: {message}")
        self.status = status


REVIEW_THREADS_QUERY = """
query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      reviewThreads(first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id isResolved isOutdated path line originalLine
          resolvedBy { login }
          comments(first: 1) { nodes { databaseId body diffHunk originalCommit { oid } } }
        }
      }
    }
  }
}
"""
MINIMIZE_MUTATION = (
    "mutation($id: ID!, $classifier: ReportedContentClassifiers!) "
    "{ minimizeComment(input: {subjectId: $id, classifier: $classifier}) "
    "{ minimizedComment { isMinimized } } }"
)
THREAD_MUTATION = "mutation($id: ID!) {{ {name}(input: {{threadId: $id}}) {{ thread {{ id isResolved }} }} }}"
MAX_THREAD_PAGES = 30
MAX_PULL_PAGES = 30


def _changed_file(f: dict) -> ChangedFile:
    return ChangedFile(
        path=f["filename"],
        status=f.get("status", "modified"),
        additions=int(f.get("additions") or 0),
        deletions=int(f.get("deletions") or 0),
        patch=f.get("patch"),
        previous_path=f.get("previous_filename"),
    )


def _stamp(value: object) -> datetime | None:
    """A GitHub timestamp, or None when it is missing or malformed."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


class GitHub:
    def __init__(self, token: str, repository: str, *, api_url: str | None = None):
        self.repository = repository
        base_url = api_url or os.environ.get("GITHUB_API_URL", DEFAULT_API)
        self._graphql_url = (None if api_url else os.environ.get("GITHUB_GRAPHQL_URL")) or f"{base_url}/graphql"
        self._client = httpx.Client(
            base_url=base_url,
            transport=httpx.HTTPTransport(retries=2),
            timeout=30.0,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "sift-review",
            },
        )

    def _request(self, method: str, path: str, *, accept: str | None = None, **kwargs: Any) -> httpx.Response:
        response = self._client.request(
            method, f"/repos/{self.repository}{path}", headers={"Accept": accept} if accept else None, **kwargs
        )
        if response.status_code >= 400:
            try:
                message = response.json().get("message", response.text)
            except ValueError:
                message = response.text
            raise GitHubError(response.status_code, message)
        return response

    def _graphql(self, query: str, variables: Mapping[str, Any]) -> dict:
        """POST one GraphQL query. GitHub answers 200 with an `errors` list when a query fails."""
        response = self._client.post(self._graphql_url, json={"query": query, "variables": dict(variables)})
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            body = {}
        if response.status_code >= 400:
            raise GitHubError(response.status_code, str(body.get("message") or response.text))
        if body.get("errors") or not isinstance(body.get("data"), dict):
            errors = body.get("errors") or []
            detail = "; ".join(str(e.get("message", e)) if isinstance(e, dict) else str(e) for e in errors)
            raise GitHubError(response.status_code, f"GraphQL: {detail or 'no data in the answer'}")
        return body["data"]

    def _json(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self._request(method, path, **kwargs)
        return response.json() if response.content else None

    def _paginate(self, path: str, limit: int = 3000, *, key: str | None = None) -> Iterator[dict]:
        """Yield items page by page. `key` names the list inside an object response, as in `{"artifacts": [...]}`."""
        page, seen = 1, 0
        while True:
            batch = self._json("GET", path, params={"per_page": 100, "page": page})
            if key:
                batch = batch[key]
            for item in batch:
                yield item
                seen += 1
                if seen >= limit:
                    return
            if len(batch) < 100:
                return
            page += 1

    def pull_request(self, number: int) -> PullRequestFacts:
        data = self._json("GET", f"/pulls/{number}")
        head_repo = (data["head"].get("repo") or {}).get("full_name")
        return PullRequestFacts(
            number=number,
            author=data["user"]["login"],
            author_is_bot=data["user"].get("type") == "Bot",
            draft=bool(data.get("draft")),
            base_repo=data["base"]["repo"]["full_name"],
            head_repo=head_repo,
            base_sha=data["base"]["sha"],
            head_sha=data["head"]["sha"],
            labels=tuple(label["name"] for label in data.get("labels") or []),
            additions=int(data.get("additions") or 0),
            deletions=int(data.get("deletions") or 0),
            url=data["html_url"],
            title=str(data.get("title") or ""),
            head_ref=str(data["head"].get("ref") or ""),
            body=str(data.get("body") or ""),
            merged_at=data["merged_at"] if isinstance(data.get("merged_at"), str) else None,
            created_at=data["created_at"] if isinstance(data.get("created_at"), str) else None,
        )

    def changed_files(self, number: int) -> list[ChangedFile]:
        return [_changed_file(f) for f in self._paginate(f"/pulls/{number}/files")]

    def compare_files(self, base: str, head: str) -> list[ChangedFile]:
        """The files `base...head` changes, as `changed_files` gives them for a PR. GitHub lists at most 300."""
        data = self._json("GET", f"/compare/{base}...{head}", params={"per_page": 100})
        files = data.get("files") if isinstance(data, dict) else None
        return [_changed_file(f) for f in files or [] if isinstance(f, dict) and isinstance(f.get("filename"), str)]

    def timeline(self, number: int) -> list[dict]:
        """The PR's timeline events, oldest first, such as `ready_for_review` and `convert_to_draft`."""
        return list(self._paginate(f"/issues/{number}/timeline", limit=3000))

    def file_text(self, path: str, ref: str) -> str | None:
        """File contents at a ref, or None when the file does not exist there."""
        try:
            data = self._json("GET", f"/contents/{path}", params={"ref": ref})
        except GitHubError as error:
            if error.status == 404:
                return None
            raise
        if not isinstance(data, dict) or data.get("type") != "file":
            return None
        if data.get("encoding") == "base64" and data.get("content"):
            return base64.b64decode(data["content"]).decode("utf-8", errors="replace")
        return self._request("GET", f"/contents/{path}", params={"ref": ref}, accept="application/vnd.github.raw").text

    def compare_diff(self, base: str, head: str) -> str | None:
        """Unified diff of `base...head` (against the merge base), or None when GitHub cannot produce it."""
        try:
            return self._request("GET", f"/compare/{base}...{head}", accept="application/vnd.github.diff").text
        except GitHubError as error:
            if error.status in (404, 406, 422):
                return None
            raise

    def pr_commit_shas(self, number: int) -> list[str]:
        return [c["sha"] for c in self._paginate(f"/pulls/{number}/commits", limit=250)]

    def pr_commits(self, number: int) -> list[dict]:
        """The PR's commits, oldest first, as GitHub lists them (with `sha` and `parents`)."""
        return list(self._paginate(f"/pulls/{number}/commits", limit=250))

    def merged_pull_numbers(self, since: datetime) -> list[int]:
        """Numbers of the PRs merged at or after `since`, most recently updated first."""
        numbers: list[int] = []
        for page in range(1, MAX_PULL_PAGES + 1):
            params = {"state": "closed", "sort": "updated", "direction": "desc", "per_page": 100, "page": page}
            batch = self._json("GET", "/pulls", params=params)
            if not isinstance(batch, list):
                break
            pulls = [p for p in batch if isinstance(p, dict)]
            for pull in pulls:
                merged = _stamp(pull.get("merged_at"))
                if merged and merged >= since and isinstance(pull.get("number"), int):
                    numbers.append(pull["number"])
            updated = [u for u in (_stamp(p.get("updated_at")) for p in pulls) if u]
            if len(batch) < 100 or (updated and min(updated) < since):
                break
        return numbers

    def reviews(self, number: int) -> list[dict]:
        return list(self._paginate(f"/pulls/{number}/reviews"))

    def review_comments(self, number: int) -> list[dict]:
        return list(self._paginate(f"/pulls/{number}/comments"))

    def review_threads(self, number: int) -> list[dict]:
        """Every inline review thread on the PR, as GraphQL returns it, with only its first comment."""
        owner, name = self.repository.split("/", 1)
        threads: list[dict] = []
        after = None
        for _ in range(MAX_THREAD_PAGES):
            data = self._graphql(REVIEW_THREADS_QUERY, {"owner": owner, "name": name, "number": number, "after": after})
            pull = (data.get("repository") or {}).get("pullRequest")
            if pull is None:
                raise GitHubError(404, f"GraphQL: pull request {number} not found")
            page = pull["reviewThreads"]
            threads.extend(page["nodes"])
            if not page["pageInfo"]["hasNextPage"]:
                return threads
            after = page["pageInfo"]["endCursor"]
        raise GitHubError(200, f"GraphQL: more than {MAX_THREAD_PAGES * 100} review threads")

    def resolve_thread(self, thread_id: str) -> None:
        self._graphql(THREAD_MUTATION.format(name="resolveReviewThread"), {"id": thread_id})

    def unresolve_thread(self, thread_id: str) -> None:
        self._graphql(THREAD_MUTATION.format(name="unresolveReviewThread"), {"id": thread_id})

    def minimize(self, node_id: str, classifier: str) -> None:
        """Collapse a review or comment under a label such as OUTDATED or RESOLVED. Anyone can still expand it."""
        self._graphql(MINIMIZE_MUTATION, {"id": node_id, "classifier": classifier})

    def reply_to_comment(self, number: int, comment_id: int, body: str) -> None:
        self._json("POST", f"/pulls/{number}/comments/{comment_id}/replies", json={"body": body})

    def issue(self, number: int) -> tuple[str, str] | None:
        """An issue's (title, body), or None when the number is not an issue in this repository."""
        try:
            data = self._json("GET", f"/issues/{number}")
        except GitHubError as error:
            if error.status in (404, 410):
                return None
            raise
        if not isinstance(data, dict):
            return None
        return str(data.get("title") or ""), str(data.get("body") or "")

    def issue_comments(self, number: int) -> list[dict]:
        return list(self._paginate(f"/issues/{number}/comments"))

    def issue_comment_reactions(self, comment_id: int) -> list[dict]:
        return list(self._paginate(f"/issues/comments/{comment_id}/reactions", limit=200))

    def open_pull_numbers(self) -> list[int]:
        """Numbers of the repository's open PRs, newest first."""
        numbers = (p.get("number") for p in self._paginate("/pulls", limit=500) if isinstance(p, dict))
        return [n for n in numbers if isinstance(n, int)]

    def create_issue_comment(self, number: int, body: str) -> None:
        self._json("POST", f"/issues/{number}/comments", json={"body": body})

    def update_issue_comment(self, comment_id: int, body: str) -> None:
        self._json("PATCH", f"/issues/comments/{comment_id}", json={"body": body})

    def comment_reactions(self, comment_id: int) -> list[dict]:
        return list(self._paginate(f"/pulls/comments/{comment_id}/reactions", limit=200))

    def permission(self, login: str) -> str:
        """`admin`, `maintain`, `write`, `triage`, `read` or `none`."""
        try:
            data = self._json("GET", f"/collaborators/{login}/permission")
        except GitHubError as error:
            if error.status == 404:
                return "none"
            raise
        return data.get("role_name") or data.get("permission") or "none"

    def create_review(self, number: int, *, commit_id: str, body: str, event: str, comments: list[dict]) -> dict:
        payload: dict[str, Any] = {"commit_id": commit_id, "body": body, "event": event}
        if comments:
            payload["comments"] = comments
        return self._json("POST", f"/pulls/{number}/reviews", json=payload)

    def dismiss_review(self, number: int, review_id: int, message: str) -> None:
        self._json(
            "PUT", f"/pulls/{number}/reviews/{review_id}/dismissals", json={"message": message, "event": "DISMISS"}
        )

    def create_check_run(self, *, head_sha: str, name: str, conclusion: str, title: str, summary: str) -> dict:
        return self._json(
            "POST",
            "/check-runs",
            json={
                "name": name,
                "head_sha": head_sha,
                "status": "completed",
                "conclusion": conclusion,
                "output": {"title": title[:255], "summary": summary[:65000]},
            },
        )

    def artifacts(self) -> Iterator[dict]:
        """The repository's workflow artifacts, newest first."""
        return self._paginate("/actions/artifacts", limit=10_000, key="artifacts")

    def artifact_zip(self, artifact_id: int) -> bytes:
        """The zip of one artifact. GitHub answers with a redirect to storage, which httpx follows without the token."""
        return self._request("GET", f"/actions/artifacts/{artifact_id}/zip", follow_redirects=True).content
