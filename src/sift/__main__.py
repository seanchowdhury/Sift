"""Command line and GitHub Actions entry point: read the event and environment, call `run`."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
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
from sift.report import build_report
from sift.run import RunResult, Settings, Trigger, run, trigger_kind, utc_now
from sift.threads import Resolve, ThreadPlan
from sift.usage import RunRecord, error_record, render_summary

PR_EVENT_ACTIONS = frozenset({"opened", "synchronize", "ready_for_review", "reopened"})
COMMAND = re.compile(r"^\s*/sift review(\s|$)")
BUDGET_FLAG = re.compile(r"--budget\b(?:=|\s+)?\$?(?P<usd>\S*)")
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
        body = comment.get("body") or ""
        if not COMMAND.match(body):
            return Ignored("the comment is not a `/sift review` command")
        flag = BUDGET_FLAG.search(body.strip().splitlines()[0])
        budget = usd(flag["usd"]) if flag else None
        if flag and budget is None:
            return Ignored(f"`--budget {flag['usd']}` is not a positive dollar amount, such as `--budget 4`")
        return Trigger(
            pr_number=issue["number"], manual=True, actor=(comment.get("user") or {}).get("login"), budget_usd=budget
        )
    return Ignored(f"event {name!r} is not handled")


def usd(text: str) -> float | None:
    """A positive dollar amount, or None."""
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) and value > 0 else None


def format_dry_run(result: RunResult) -> str:
    if result.skipped:
        return f"Skipped: {result.skipped}\n"
    assert result.review is not None and result.check is not None
    lines = [f"=== Review (event: {result.event}) ===", result.review.body]
    for comment in result.review.comments:
        where = (
            f"{comment.path}:{comment.start_line}-{comment.line}"
            if comment.start_line
            else f"{comment.path}:{comment.line}"
        )
        lines += ["", f"--- inline comment on {where} ---", comment.body]
    lines += ["", "=== Earlier threads ===", *_thread_lines(result.plan)]
    lines += [
        "",
        f"=== Approval decision ===\n{result.action}",
        "",
        f"=== Check run ===\n{result.check.conclusion}: {result.check.summary}",
    ]
    return "\n".join(lines) + "\n"


def _thread_lines(plan: ThreadPlan) -> list[str]:
    lines = [
        f"{'resolve' if isinstance(a, Resolve) else 'reopen'} {a.thread.path}:{a.thread.line}: {a.reply}"
        for a in plan.actions
    ]
    return lines + [f"{len(plan.still_open)} earlier finding(s) still open"]


def record_path(env: Mapping[str, str]) -> Path:
    if env.get("SIFT_RECORD_PATH"):
        return Path(env["SIFT_RECORD_PATH"])
    return Path(env.get("RUNNER_TEMP") or ".") / "sift-run.json"


def write_record(record: RunRecord, env: Mapping[str, str]) -> Path:
    """Write the record file, and add its summary to the workflow run page when GitHub gives us one."""
    path = record_path(env)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(record.to_json(), encoding="utf-8")
    if summary := env.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(render_summary(record))
    return path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sift", description="Low-noise pull request review.")
    parser.add_argument("--pr-url", help="review this PR (local use); without it, read the GitHub Actions event")
    parser.add_argument("--dry-run", action="store_true", help="print the review and approval decision, post nothing")
    parser.add_argument(
        "--budget", type=budget_usd, help="spend up to this many dollars on this review, up to budget.max_override_usd"
    )
    parser.add_argument("--version", action="version", version=f"sift {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="{report}")
    report = commands.add_parser(
        "report",
        help="add up the run records of the last few days",
        description="Add up the run records Sift's action uploaded as artifacts.",
    )
    report.add_argument("--repo", required=True, type=repository_name, help="owner/name of the repository")
    report.add_argument("--days", type=positive_int, default=7, help="how many days back to look (default 7)")
    report.add_argument("--output", type=Path, help="write the report to this file instead of printing it")
    return parser


def repository_name(value: str) -> str:
    if not REPOSITORY.match(value):
        raise argparse.ArgumentTypeError(f"{value!r} is not owner/name")
    return value


def budget_usd(value: str) -> float:
    parsed = usd(value.removeprefix("$"))
    if parsed is None:
        raise argparse.ArgumentTypeError(f"{value!r} is not a positive dollar amount")
    return parsed


def positive_int(value: str) -> int:
    if not value.isdigit() or int(value) < 1:
        raise argparse.ArgumentTypeError(f"{value!r} is not a whole number of days")
    return int(value)


def report_command(args: argparse.Namespace, token: str) -> int:
    text = build_report(GitHub(token, args.repo), repository=args.repo, days=args.days, now=utc_now())
    if args.output:
        args.output.write_text(text, encoding="utf-8")
        print(f"sift: wrote the report to {args.output}")
    else:
        print(text)
    return 0


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    env = os.environ if env is None else env
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stderr)
    logging.getLogger("httpx").setLevel(logging.WARNING)

    token = env.get("GITHUB_TOKEN")
    if not token:
        print("sift: GITHUB_TOKEN is not set", file=sys.stderr)
        return 2

    if args.command == "report":
        return report_command(args, token)

    if args.pr_url:
        match = PR_URL.match(args.pr_url)
        if not match:
            print(f"sift: {args.pr_url!r} is not a pull request URL", file=sys.stderr)
            return 2
        repository = match["repo"]
        trigger = Trigger(pr_number=int(match["number"]), manual=True, budget_usd=args.budget)
    else:
        name, path = env.get("GITHUB_EVENT_NAME"), env.get("GITHUB_EVENT_PATH")
        repository = env.get("GITHUB_REPOSITORY")
        if not (name and path and repository):
            print(
                "sift: GITHUB_EVENT_NAME, GITHUB_EVENT_PATH and GITHUB_REPOSITORY are required (or pass --pr-url)",
                file=sys.stderr,
            )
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
    started_at = utc_now()
    try:
        result = asyncio.run(
            run(GitHub(token, repository), trigger, settings, model_factory=lambda budget: LiteLLMClient(budget))
        )
    except Exception as error:
        write_record(
            error_record(
                sift_version=__version__,
                repository=repository,
                pr_number=trigger.pr_number,
                trigger=trigger_kind(trigger),
                started_at=started_at.isoformat(timespec="seconds"),
                finished_at=utc_now().isoformat(timespec="seconds"),
                mode=settings.mode,
                dry_run=args.dry_run,
                error=error,
            ),
            env,
        )
        raise
    record_file = write_record(result.record, env)
    if args.dry_run:
        print(format_dry_run(result))
    elif result.skipped:
        print(f"sift: skipped: {result.skipped}")
    else:
        print(f"sift: posted a review ({result.event}); approval: {result.action}")
    print(f"sift: wrote the run record to {record_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
