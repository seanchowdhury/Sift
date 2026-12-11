from __future__ import annotations

import io
import zipfile

from fakes import FakeModel

from sift.finder import FinderResult
from sift.github import GitHubError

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
        self.reject_dismissals = False
        self.created: list[dict] = []
        self.dismissed: list[tuple[int, str]] = []
        self.checks: list[dict] = []
        self.issue_log: list[dict] = []
        self.artifact_log: list[dict] = []
        self.zips: dict[int, bytes] = {}
        self.artifacts_error: GitHubError | None = None
        self._next_id = 100

    def _id(self) -> int:
        self._next_id += 1
        return self._next_id

    def pull_request(self, number):
        return self.pr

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

    def pr_commit_shas(self, number):
        return list(self.commit_shas)

    def compare_diff(self, base, head):
        return self.diffs.get((base, head))

    def create_review(self, number, *, commit_id, body, event, comments):
        if event == "APPROVE" and self.reject_approvals:
            raise GitHubError(422, "Can not approve your own pull request")
        review_id = self._id()
        self.created.append({"id": review_id, "commit_id": commit_id, "body": body, "event": event,
                             "comments": comments})
        self.review_log.append({"id": review_id, "state": "APPROVED" if event == "APPROVE" else "COMMENTED",
                                "body": body, "user": {"login": BOT}})
        for comment in comments:
            self.comment_log.append({"id": self._id(), "body": comment["body"], "user": {"login": BOT}})
        return {"id": review_id}

    def dismiss_review(self, number, review_id, message):
        if self.reject_dismissals:
            raise GitHubError(403, "Resource not accessible by integration")
        self.dismissed.append((review_id, message))
        for review in self.review_log:
            if review["id"] == review_id:
                review["state"] = "DISMISSED"

    def create_check_run(self, *, head_sha, name, conclusion, title, summary):
        self.checks.append({"head_sha": head_sha, "name": name, "conclusion": conclusion, "title": title,
                            "summary": summary})
        return {}

    def issue_comments(self, number):
        return list(self.issue_log)

    def create_issue_comment(self, number, body):
        self.issue_log.append({"id": self._id(), "body": body, "user": {"login": BOT}})
        return {}

    def artifacts(self):
        if self.artifacts_error:
            raise self.artifacts_error
        return iter(self.artifact_log)

    def artifact_zip(self, artifact_id):
        return self.zips[artifact_id]

    def seed_record(self, record, created_at: str | None = None) -> None:
        """Upload a run record the way the action does, as a `sift-run-*` artifact."""
        artifact_id = self._id()
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as zipped:
            zipped.writestr("sift-run.json", record.to_json())
        self.zips[artifact_id] = buffer.getvalue()
        self.artifact_log.insert(0, {"id": artifact_id, "name": f"sift-run-{record.pr_number}-{artifact_id}-1",
                                     "created_at": created_at or record.finished_at, "expired": False})

    def seed_approval(self, commit: str, state: str = "APPROVED") -> int:
        review_id = self._id()
        self.review_log.append({"id": review_id, "state": state, "user": {"login": BOT},
                                "body": f"ok <!-- sift:approval sha={commit} -->"})
        return review_id


def finder_returning(candidates, **result_args):
    async def find(pr_url, cfg, token):
        return FinderResult(candidates=list(candidates), **result_args)
    return find


def verifier_by_title(intent: str = "new", **billing) -> FakeModel:
    """Confirms every candidate (severity is the first word of its title, evidence the line it points at)
    and answers intent questions with `intent`."""
    def answer(model, system, user):
        if "how the newer state relates" in system:
            return {"intent": intent}
        title = user.split("Finding at lines ")[1].split(": ", 1)[1].split("\n")[0]
        line = user.split("Finding at lines ")[1].split("-")[0]
        return {"verdict": "confirmed", "severity": title.split()[0], "category": "logic", "confidence": 0.9,
                "evidence": f"do_thing_{line}()", "reason": "yes"}
    return FakeModel(answer, **billing)

