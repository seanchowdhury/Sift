"""Command line and GitHub Actions entry point: read the event and environment, call `run`."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from sift import __version__
from sift.approval import Mode
from sift.github import GitHub
from sift.llm import LiteLLMClient
from sift.run import RunResult, Settings, Trigger, run

PR_EVENT_ACTIONS = frozenset({"opened", "synchronize", "ready_for_review", "reopened"})
COMMAND = re.compile(r"^\s*/sift review(\s|$)")
PR_URL = re.compile(r"^https?://[^/]+/(?P<repo>[^/]+/[^/]+)/pull/(?P<number>\d+)")
DEFAULT_BOT_LOGIN = "github-actions[bot]"


@dataclass(frozen=True)
class Ignored:
    reason: str


def parse_event(name: str, payload: Mapping) -> Trigger | Ignored:
    if name == "pull_request":
        if payload.get("action") not in PR_EVENT_ACTIONS:
            return Ignored(f"pull_request action {payload.get('action')!r} is not reviewed")
        return Trigger(pr_number=payload["pull_request"]["number"], manual=False)
    if name == "issue_comment":
        issue, comment = payload.get("issue") or {}, payload.get("comment") or {}
        if payload.get("action") != "created" or "pull_request" not in issue:
            return Ignored("not a new comment on a pull request")
        if not COMMAND.match(comment.get("body") or ""):
            return Ignored("the comment is not a `/sift review` command")
        return Trigger(pr_number=issue["number"], manual=True, actor=(comment.get("user") or {}).get("login"))
    return Ignored(f"event {name!r} is not handled")


def format_dry_run(result: RunResult) -> str:
    if result.skipped:
        return f"Skipped: {result.skipped}\n"
    assert result.review is not None and result.check is not None
    lines = [f"=== Review (event: {result.event}) ===", result.review.body]
    for comment in result.review.comments:
        where = f"{comment.path}:{comment.start_line}-{comment.line}" if comment.start_line else \
            f"{comment.path}:{comment.line}"
        lines += ["", f"--- inline comment on {where} ---", comment.body]
    lines += ["", f"=== Approval decision ===\n{result.action}",
              "", f"=== Check run ===\n{result.check.conclusion}: {result.check.summary}"]
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sift", description="Low-noise pull request review.")
    parser.add_argument("--pr-url", help="review this PR (local use); without it, read the GitHub Actions event")
    parser.add_argument("--dry-run", action="store_true", help="print the review and approval decision, post nothing")
    parser.add_argument("--version", action="version", version=f"sift {__version__}")
    return parser


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    env = os.environ if env is None else env
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stderr)

    token = env.get("GITHUB_TOKEN")
    if not token:
        print("sift: GITHUB_TOKEN is not set", file=sys.stderr)
        return 2

    if args.pr_url:
        match = PR_URL.match(args.pr_url)
        if not match:
            print(f"sift: {args.pr_url!r} is not a pull request URL", file=sys.stderr)
            return 2
        repository, trigger = match["repo"], Trigger(pr_number=int(match["number"]), manual=True)
    else:
        name, path = env.get("GITHUB_EVENT_NAME"), env.get("GITHUB_EVENT_PATH")
        repository = env.get("GITHUB_REPOSITORY")
        if not (name and path and repository):
            print("sift: GITHUB_EVENT_NAME, GITHUB_EVENT_PATH and GITHUB_REPOSITORY are required "
                  "(or pass --pr-url)", file=sys.stderr)
            return 2
        parsed = parse_event(name, json.loads(Path(path).read_text(encoding="utf-8")))
        if isinstance(parsed, Ignored):
            print(f"sift: ignoring event: {parsed.reason}")
            return 0
        trigger = parsed

    settings = Settings(
        mode=Mode.parse(env.get("SIFT_APPROVALS")),
        bot_login=env.get("SIFT_BOT_LOGIN") or DEFAULT_BOT_LOGIN,
        github_token=token,
        dry_run=args.dry_run,
    )
    result = asyncio.run(run(GitHub(token, repository), trigger, settings,
                             model_factory=lambda budget: LiteLLMClient(budget)))
    if args.dry_run:
        print(format_dry_run(result))
    elif result.skipped:
        print(f"sift: skipped: {result.skipped}")
    else:
        print(f"sift: posted a review ({result.event}); approval: {result.action}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
