"""Command line and GitHub Actions entry point: read the event and environment, call `run`."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from sift import __version__
from sift.agents import AGENTS, AgentModelClient
from sift.approval import Mode
from sift.finder import agent_finder
from sift.github import GitHub
from sift.llm import LiteLLMClient
from sift.report import build_report
from sift.run import (
    Finder,
    ModelFactory,
    RunResult,
    Settings,
    Trigger,
    pr_agent_find,
    run,
    trigger_kind,
    utc_now,
)
from sift.threads import Resolve, ThreadPlan
from sift.usage import RunRecord, cost_text, error_record, render_summary

PR_EVENT_ACTIONS = frozenset({"opened", "synchronize", "ready_for_review", "reopened"})
COMMAND = re.compile(r"^\s*/sift review(\s|$)")
REPOSITORY = re.compile(r"^[\w.-]+/[\w.-]+$")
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
    lines += ["", "=== Earlier threads ===", *_thread_lines(result.plan)]
    lines += ["", f"=== Approval decision ===\n{result.action}",
              "", f"=== Check run ===\n{result.check.conclusion}: {result.check.summary}"]
    return "\n".join(lines) + "\n"


def _thread_lines(plan: ThreadPlan) -> list[str]:
    lines = [f"{'resolve' if isinstance(a, Resolve) else 'reopen'} {a.thread.path}:{a.thread.line}: {a.reply}"
             for a in plan.actions]
    return lines + [f"{len(plan.still_open)} earlier finding(s) still open"]


def record_path(env: Mapping[str, str], *, local: str | None = None) -> Path:
    """Actions runs write under RUNNER_TEMP. A local run writes to the user's cache, named after its PR."""
    if env.get("SIFT_RECORD_PATH"):
        return Path(env["SIFT_RECORD_PATH"])
    if local is not None:
        cache = Path(env.get("XDG_CACHE_HOME") or Path(env.get("HOME") or tempfile.gettempdir()) / ".cache")
        return cache / "sift" / f"sift-run-{local}.json"
    return Path(env.get("RUNNER_TEMP") or ".") / "sift-run.json"


def write_record(record: RunRecord, env: Mapping[str, str], *, local: str | None = None) -> Path:
    """Write the record file, and add its summary to the workflow run page when GitHub gives us one."""
    path = record_path(env, local=local)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(record.to_json(), encoding="utf-8")
    if summary := env.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(render_summary(record))
    return path


def usage_line(record: RunRecord) -> str:
    calls = ", ".join(f"{role} {u.calls} call(s) on {u.model}" for role, u in record.usage.items())
    return f"sift: cost {cost_text(record)}" + (f"; {calls}" if calls else "")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sift", description="Low-noise pull request review. With no command, review the PR of the GitHub "
                                 "Actions event.")
    parser.add_argument("--version", action="version", version=f"sift {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="{review,report}")
    review = commands.add_parser(
        "review", help="review one PR from this machine and print the review",
        description="Review one PR and print the review. Nothing is written to GitHub unless you pass --post.")
    review.add_argument("pr_url", metavar="PR_URL", help="https://github.com/OWNER/REPO/pull/NUMBER")
    review.add_argument("--agent", choices=sorted(AGENTS),
                        help="run the finder, verifier and summarizer on this coding agent's login instead of "
                             "PR-Agent and API keys")
    review.add_argument("--post", action="store_true", help="post the review, threads and check to GitHub")
    report = commands.add_parser("report", help="add up the run records of the last few days",
                                 description="Add up the run records Sift's action uploaded as artifacts.")
    report.add_argument("--repo", required=True, type=repository_name, help="owner/name of the repository")
    report.add_argument("--days", type=positive_int, default=7, help="how many days back to look (default 7)")
    report.add_argument("--output", type=Path, help="write the report to this file instead of printing it")
    return parser


def repository_name(value: str) -> str:
    if not REPOSITORY.match(value):
        raise argparse.ArgumentTypeError(f"{value!r} is not owner/name")
    return value


def positive_int(value: str) -> int:
    if not value.isdigit() or int(value) < 1:
        raise argparse.ArgumentTypeError(f"{value!r} is not a whole number of days")
    return int(value)


def gh_auth_token() -> str | None:
    """The GitHub CLI's token, when it is installed and logged in."""
    try:
        done = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (done.stdout.strip() or None) if done.returncode == 0 else None


def report_command(args: argparse.Namespace, token: str) -> int:
    text = build_report(GitHub(token, args.repo), repository=args.repo, days=args.days, now=utc_now())
    if args.output:
        args.output.write_text(text, encoding="utf-8")
        print(f"sift: wrote the report to {args.output}")
    else:
        print(text)
    return 0


def execute(gh: GitHub, repository: str, trigger: Trigger, settings: Settings, env: Mapping[str, str], *,
            model_factory: ModelFactory, find: Finder = pr_agent_find, local: str | None = None) -> RunResult:
    """Run one review and write its record, an `error` record if it crashes."""
    started_at = utc_now()
    try:
        result = asyncio.run(run(gh, trigger, settings, model_factory=model_factory, find=find))
    except Exception as error:
        write_record(error_record(
            sift_version=__version__, repository=repository, pr_number=trigger.pr_number,
            trigger=trigger_kind(trigger), started_at=started_at.isoformat(timespec="seconds"),
            finished_at=utc_now().isoformat(timespec="seconds"), mode=settings.mode, dry_run=settings.dry_run,
            error=error, billing=settings.billing), env, local=local)
        raise
    print(f"sift: wrote the run record to {write_record(result.record, env, local=local)}")
    return result


def review_command(args: argparse.Namespace, env: Mapping[str, str], token: str) -> int:
    match = PR_URL.match(args.pr_url)
    if not match:
        print(f"sift: {args.pr_url!r} is not a pull request URL", file=sys.stderr)
        return 2
    repository, number = match["repo"], int(match["number"])
    gh = GitHub(token, repository)
    agent = AGENTS[args.agent] if args.agent else None
    settings = Settings(mode=Mode.parse(env.get("SIFT_APPROVALS")),
                        bot_login=env.get("SIFT_BOT_LOGIN") or DEFAULT_BOT_LOGIN, github_token=token,
                        dry_run=not args.post, billing="subscription" if agent else "api")
    model_factory: ModelFactory = (lambda budget: AgentModelClient(budget, agent, base_env=env)) if agent else \
        LiteLLMClient
    find = agent_finder(gh, number, agent, base_env=env) if agent else pr_agent_find
    result = execute(gh, repository, Trigger(pr_number=number, manual=True), settings, env,
                     model_factory=model_factory, find=find, local=f"{repository.replace('/', '-')}-{number}")
    if not args.post:
        print(format_dry_run(result), end="")
    elif result.skipped:
        print(f"sift: skipped: {result.skipped}")
    else:
        print(f"sift: posted a review ({result.event}); approval: {result.action}")
    print(usage_line(result.record))
    return 0


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None, *,
         token_lookup: Callable[[], str | None] = gh_auth_token) -> int:
    args = build_parser().parse_args(argv)
    env = os.environ if env is None else env
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stderr)
    logging.getLogger("httpx").setLevel(logging.WARNING)

    local = args.command in ("review", "report")
    token = env.get("GITHUB_TOKEN") or (token_lookup() if local else None)
    if not token:
        print("sift: GITHUB_TOKEN is not set" + (" and `gh auth token` gave no token; run `gh auth login`"
                                                 if local else ""), file=sys.stderr)
        return 2

    if args.command == "report":
        return report_command(args, token)
    if args.command == "review":
        return review_command(args, env, token)

    name, path = env.get("GITHUB_EVENT_NAME"), env.get("GITHUB_EVENT_PATH")
    repository = env.get("GITHUB_REPOSITORY")
    if not (name and path and repository):
        print("sift: GITHUB_EVENT_NAME, GITHUB_EVENT_PATH and GITHUB_REPOSITORY are required "
              "(or run `sift review PR_URL`)", file=sys.stderr)
        return 2
    parsed = parse_event(name, json.loads(Path(path).read_text(encoding="utf-8")))
    if isinstance(parsed, Ignored):
        print(f"sift: ignoring event: {parsed.reason}")
        return 0
    settings = Settings(mode=Mode.parse(env.get("SIFT_APPROVALS")),
                        bot_login=env.get("SIFT_BOT_LOGIN") or DEFAULT_BOT_LOGIN, github_token=token)
    result = execute(GitHub(token, repository), repository, parsed, settings, env,
                     model_factory=LiteLLMClient)
    if result.skipped:
        print(f"sift: skipped: {result.skipped}")
    else:
        print(f"sift: posted a review ({result.event}); approval: {result.action}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
