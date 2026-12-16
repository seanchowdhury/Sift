from __future__ import annotations

from dataclasses import replace

from fakes import FakeModel

from sift.backend import Backend
from sift.config import parse_config
from sift.github import GitHubError
from sift.harness import Charge, FinderResult

BOT = "sift-app[bot]"
HEAD = "e" * 40
BASE = "b" * 40


def source_file(lines: int = 60) -> str:
    return "\n".join(f"do_thing_{n}()" for n in range(1, lines + 1))


class FakeGitHub:
    """An in-memory GitHub that records writes and feeds them back as reads on later runs."""

    def __init__(self, pr, files, *, texts: dict[str, str] | None = None, permissions: dict[str, str] | None = None):
        self.pr = pr
        self.files = files
        self.texts = texts or {}
        self.permissions = permissions or {}
        self.commit_shas: list[str] = [pr.head_sha]
        self.diffs: dict[tuple[str, str], str | None] = {}
        self.review_log: list[dict] = []
        self.comment_log: list[dict] = []
        self.reactions: dict[int, list[dict]] = {}
        self.reject_approvals = False
        self.prior_id: int | None = None
        self.reject_dismissals = False
        self.created: list[dict] = []
        self.dismissed: list[tuple[int, str]] = []
        self.checks: list[dict] = []
        self.threads: list[dict] = []
        self.replies: list[tuple[int, str]] = []
        self.resolve_log: list[str] = []
        self.unresolve_log: list[str] = []
        self.threads_unreadable = False
        self.thread_writes_fail = False
        self.minimize_fails = False
        self.minimized: list[tuple[str, str]] = []
        self.issue_comment_log: list[dict] = []
        self.issues: dict[int, tuple[str, str]] = {}
        self.issue_reactions: dict[int, list[dict]] = {}
        self.open_numbers: list[int] = [pr.number]
        self.events: list[dict] = []
        self.label_log: list[tuple[str, str]] = []
        self.label_writes_fail = False
        self.events_unreadable = False
        self.clock = "2026-01-01T00:00:00Z"
        self._next_id = 100

    def _id(self) -> int:
        self._next_id += 1
        return self._next_id

    def pull_request(self, number):
        return self.pr

    def issue(self, number):
        return self.issues.get(number)

    def changed_files(self, number):
        return self.files

    def file_text(self, path, ref):
        return self.texts.get(path)

    def permission(self, login):
        return self.permissions.get(login, "none")

    def reviews(self, number):
        return list(self.review_log)

    def review_comments(self, number):
        return list(self.comment_log)

    def comment_reactions(self, comment_id):
        return self.reactions.get(comment_id, [])

    def issue_comments(self, number):
        return [dict(c) for c in self.issue_comment_log]

    def issue_events(self, number):
        if self.events_unreadable:
            raise GitHubError(500, "events unavailable")
        return list(self.events)

    def label_by(self, label: str, login: str) -> None:
        """A person adds `label` to the PR by hand."""
        self.pr = replace(self.pr, labels=(*self.pr.labels, label))
        self.events.append({"event": "labeled", "label": {"name": label}, "actor": {"login": login}})

    def add_label(self, number, label):
        if self.label_writes_fail:
            raise GitHubError(403, "labels are read-only")
        self.label_log.append(("add", label))
        self.pr = replace(self.pr, labels=(*self.pr.labels, label))
        self.events.append({"event": "labeled", "label": {"name": label}, "actor": {"login": BOT}})

    def remove_label(self, number, label):
        if self.label_writes_fail:
            raise GitHubError(403, "labels are read-only")
        self.label_log.append(("remove", label))
        self.pr = replace(self.pr, labels=tuple(name for name in self.pr.labels if name != label))

    def issue_comment_reactions(self, comment_id):
        return self.issue_reactions.get(comment_id, [])

    def open_pull_numbers(self):
        return list(self.open_numbers)

    def create_issue_comment(self, number, body):
        self.issue_comment_log.append(
            {"id": self._id(), "body": body, "user": {"login": BOT}, "updated_at": self.clock}
        )

    def update_issue_comment(self, comment_id, body):
        comment = next(c for c in self.issue_comment_log if c["id"] == comment_id)
        comment.update(body=body, updated_at=self.clock)

    def pr_commit_shas(self, number):
        return list(self.commit_shas)

    def compare_diff(self, base, head):
        return self.diffs.get((base, head))

    def create_review(self, number, *, commit_id, body, event, comments):
        if event == "APPROVE" and self.reject_approvals:
            raise GitHubError(422, "Can not approve your own pull request")
        review_id = self._id()
        self.created.append(
            {"id": review_id, "commit_id": commit_id, "body": body, "event": event, "comments": comments}
        )
        self.review_log.append(
            {
                "id": review_id,
                "node_id": f"R{review_id}",
                "state": "APPROVED" if event == "APPROVE" else "COMMENTED",
                "body": body,
                "user": {"login": BOT},
            }
        )
        for comment in comments:
            comment_id = self._id()
            self.comment_log.append(
                {"id": comment_id, "node_id": f"C{comment_id}", "body": comment["body"], "user": {"login": BOT}}
            )
            self.threads.append(
                {
                    "id": f"T{comment_id}",
                    "isResolved": False,
                    "isOutdated": False,
                    "path": comment["path"],
                    "line": comment["line"],
                    "originalLine": comment["line"],
                    "resolvedBy": None,
                    "comments": {
                        "nodes": [
                            {
                                "databaseId": comment_id,
                                "body": comment["body"],
                                "diffHunk": f"@@ -1 +1 @@\n+do_thing_{comment['line']}()",
                                "originalCommit": {"oid": commit_id},
                            }
                        ]
                    },
                }
            )
        return {"id": review_id}

    def minimize(self, node_id, classifier):
        if self.minimize_fails:
            raise GitHubError(200, "GraphQL: Resource not accessible by integration")
        self.minimized.append((node_id, classifier))

    def review_threads(self, number):
        if self.threads_unreadable:
            raise GitHubError(200, "GraphQL: Resource not accessible by integration")
        return [dict(t) for t in self.threads]

    def _thread(self, thread_id):
        return next(t for t in self.threads if t["id"] == thread_id)

    def resolve_thread(self, thread_id):
        if self.thread_writes_fail:
            raise GitHubError(403, "Resource not accessible by integration")
        self.resolve_log.append(thread_id)
        self._thread(thread_id).update(isResolved=True, resolvedBy={"login": BOT.removesuffix("[bot]")})

    def unresolve_thread(self, thread_id):
        if self.thread_writes_fail:
            raise GitHubError(403, "Resource not accessible by integration")
        self.unresolve_log.append(thread_id)
        self._thread(thread_id).update(isResolved=False, resolvedBy=None)

    def reply_to_comment(self, number, comment_id, body):
        self.replies.append((comment_id, body))

    def resolve_as(self, thread_id: str, login: str) -> None:
        """A person resolves a thread in the GitHub UI."""
        self._thread(thread_id).update(isResolved=True, resolvedBy={"login": login})

    def thread_ids(self) -> list[str]:
        return [t["id"] for t in self.threads]

    def dismiss_review(self, number, review_id, message):
        if self.reject_dismissals:
            raise GitHubError(403, "Resource not accessible by integration")
        self.dismissed.append((review_id, message))
        for review in self.review_log:
            if review["id"] == review_id:
                review["state"] = "DISMISSED"

    def create_check_run(self, *, head_sha, name, conclusion, title, summary):
        self.checks.append(
            {"head_sha": head_sha, "name": name, "conclusion": conclusion, "title": title, "summary": summary}
        )
        return {}

    def seed_approval(self, commit: str, state: str = "APPROVED") -> int:
        review_id = self._id()
        self.review_log.append(
            {"id": review_id, "state": state, "user": {"login": BOT}, "body": f"ok <!-- sift:approval sha={commit} -->"}
        )
        return review_id


FINDER_MODEL = parse_config(None).roles.finder


def finder_returning(candidates, *, prompt_tokens=0, completion_tokens=0, usd=0.0, model=FINDER_MODEL, **result_args):
    """A finder that finds `candidates`. Given tokens, it also reports one pass that spent them."""
    charges = (Charge("pr-agent", model, prompt_tokens, completion_tokens, usd, "api"),) if prompt_tokens else ()

    async def find(pr, cfg, hidden, source, token):
        return FinderResult(candidates=tuple(candidates), charges=charges, **result_args)

    return find


def backend_of(model_factory, finder, billing="api") -> Backend:
    return Backend("test", model_factory, finder, billing)


def verifier_by_title(intent: str = "new", **billing) -> FakeModel:
    """Confirms every candidate (severity is the first word of its title, evidence the line it points at)
    and answers intent questions with `intent`."""

    def answer(model, system, user):
        if "how the newer state relates" in system:
            return {"intent": intent}
        if "explain a pull request" in system:
            return {"does": "It changes the widgets.", "why": "", "look": ""}
        if "how risky it is to merge" in system:
            return {"level": "normal", "reason": "It changes ordinary code."}
        title = user.split("Finding at lines ")[1].split(": ", 1)[1].split("\n")[0]
        line = user.split("Finding at lines ")[1].split("-")[0]
        return {
            "verdict": "confirmed",
            "severity": title.split()[0],
            "category": "logic",
            "confidence": 0.9,
            "evidence": f"do_thing_{line}()",
            "reason": "yes",
        }

    return FakeModel(answer, **billing)


class FakeCalibrationGitHub:
    """An in-memory GitHub with the reads `sift calibrate` makes on merged PRs. Writes nothing."""

    def __init__(self, pr, *, comments=(), threads=(), reviews=(), commits=(), diffs=None, texts=None, merged=()):
        self.pr = pr
        self.comments = list(comments)
        self.threads = list(threads)
        self.review_list = list(reviews)
        self.commits = list(commits)
        self.diffs = diffs or {}
        self.texts = texts or {}
        self.merged = list(merged)
        self.compared: list[tuple[str, str]] = []

    def pull_request(self, number):
        return self.pr

    def review_comments(self, number):
        return self.comments

    def review_threads(self, number):
        return self.threads

    def reviews(self, number):
        return self.review_list

    def pr_commits(self, number):
        return self.commits

    def compare_diff(self, base, head):
        self.compared.append((base, head))
        return self.diffs.get((base, head))

    def file_text(self, path, ref):
        return self.texts.get(path)

    def merged_pull_numbers(self, since):
        return self.merged
