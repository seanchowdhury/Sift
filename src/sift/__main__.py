"""Command line and GitHub Actions entry point: read the event and environment, call `run`."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sift import __version__
from sift.agents import AGENTS, AgentRunner, subprocess_agent
from sift.approval import Mode
from sift.backend import Backend, BackendError, api_backend, backend_for
from sift.calibrate import DEFAULT_CALIBRATE_USD, Paths, ReplaySetup, apply_learned, calibrate, load_records
from sift.calibration import render_pr, render_trend
from sift.config import USER_CONFIG_PATH, USER_GUIDANCE_PATH, ConfigError, parse_config
from sift.github import GitHub, GitHubError
from sift.jira import jira_auth
from sift.llm import Budget
from sift.render import secret_values
from sift.report import build_report
from sift.run import RunResult, Settings, Trigger, approved_overrides, claim_override, run, trigger_kind, utc_now
from sift.threads import Resolve, ThreadPlan
from sift.usage import RunRecord, error_record, render_summary

PR_EVENT_ACTIONS = frozenset({"opened", "synchronize", "ready_for_review", "reopened"})
# Events with no PR: Sift looks for a thumbs-up on an over-budget comment, since a reaction fires no event.
POLL_EVENTS = frozenset({"schedule", "workflow_dispatch"})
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


def actions_record_path(env: Mapping[str, str]) -> Path:
    """Where an Actions run writes its record: SIFT_RECORD_PATH, else under RUNNER_TEMP."""
    if env.get("SIFT_RECORD_PATH"):
        return Path(env["SIFT_RECORD_PATH"])
    return Path(env.get("RUNNER_TEMP") or ".") / "sift-run.json"


def local_record_path(env: Mapping[str, str], repository: str, number: int) -> Path:
    """Where `sift review` writes its record: SIFT_RECORD_PATH, else the user's cache, named after the PR."""
    if env.get("SIFT_RECORD_PATH"):
        return Path(env["SIFT_RECORD_PATH"])
    cache = Path(env.get("XDG_CACHE_HOME") or Path(env.get("HOME") or tempfile.gettempdir()) / ".cache")
    return cache / "sift" / f"sift-run-{repository.replace('/', '-')}-{number}.json"


def write_record(record: RunRecord, path: Path, env: Mapping[str, str]) -> None:
    """Write the record file, and add its summary to the workflow run page when GitHub gives us one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(record.to_json(), encoding="utf-8")
    if summary := env.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(render_summary(record))


def usage_line(record: RunRecord, backend: Backend) -> str:
    """The run's real spend and, separately, what a subscription would have charged."""
    calls = ", ".join(f"{key} {u.calls} call(s) on {u.model}" for key, u in record.usage.items())
    spend = f"sift: spent ${record.total_usd:.4f}"
    if record.subscription_usd:
        spend += f"; ${record.subscription_usd:.4f} notional on {backend.name} ({backend.note})"
    return spend + (f"; {calls}" if calls else "")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sift",
        description="Low-noise pull request review. With no command, review the PR of the GitHub Actions event.",
    )
    parser.add_argument("--version", action="version", version=f"sift {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="{review,report,calibrate}")
    review = commands.add_parser(
        "review",
        help="review one PR from this machine and print the review",
        description="Review one PR and print the review. Nothing is written to GitHub unless you pass --post.",
    )
    review.add_argument("pr_url", metavar="PR_URL", help="https://github.com/OWNER/REPO/pull/NUMBER")
    review.add_argument(
        "--agent",
        choices=sorted(AGENTS),
        help="run the finder, verifier and summarizer on this coding agent's login instead of PR-Agent and API keys",
    )
    review.add_argument("--post", action="store_true", help="post the review, threads and check to GitHub")
    review.add_argument(
        "--budget", type=budget_usd, help="spend up to this many dollars on this review, up to budget.max_override_usd"
    )
    report = commands.add_parser(
        "report",
        help="add up the run records of the last few days",
        description="Add up the run records Sift's action uploaded as artifacts.",
    )
    report.add_argument("--repo", required=True, type=repository_name, help="owner/name of the repository")
    report.add_argument("--days", type=positive_int, default=7, help="how many days back to look (default 7)")
    report.add_argument("--output", type=Path, help="write the report to this file instead of printing it")
    calibrate = commands.add_parser(
        "calibrate",
        help="learn from what authors changed after Sift reviewed their merged PRs",
        description=(
            "Compare Sift's findings on merged PRs with what the authors changed after review, store the result "
            "under ~/.sift/calibration and suggest rule changes in ~/.sift/learned.md. --report shows the trend; "
            "--apply walks through the suggestions and adds the ones you accept to ~/.sift/review.md."
        ),
    )
    calibrate.add_argument("--repo", type=repository_name, help="owner/name of the repository")
    calibrate.add_argument("--pr", type=positive_int, action="append", help="a merged PR number; repeat for more")
    calibrate.add_argument(
        "--since", type=since_date, help="every PR merged since then: 30d, or a date like 2026-11-01"
    )
    calibrate.add_argument("--agent", choices=sorted(AGENTS), help="run the judge on this coding agent's login")
    calibrate.add_argument(
        "--max-usd",
        type=budget_usd,
        default=DEFAULT_CALIBRATE_USD,
        help="stop spending at this many dollars (default 2)",
    )
    action = calibrate.add_mutually_exclusive_group()
    action.add_argument("--report", action="store_true", help="show how Sift has done over time; calls no model")
    action.add_argument("--apply", action="store_true", help="walk through ~/.sift/learned.md and accept or reject")
    calibrate.add_argument(
        "--replay",
        action="store_true",
        help="first review each PR again, dry run, as it was when first opened or taken out of draft (needs --agent)",
    )
    calibrate.add_argument("--output", type=Path, help="with --report, write the report to this file")
    return parser


def since_date(value: str) -> datetime:
    """`30d` (days before now) or an ISO date, as a UTC datetime."""
    if value.endswith("d") and value[:-1].isdigit():
        return utc_now() - timedelta(days=int(value[:-1]))
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"{value!r} is not a number of days like 30d or a date like 2026-11-01"
        ) from None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def budget_usd(value: str) -> float:
    amount = usd(value)
    if amount is None:
        raise argparse.ArgumentTypeError(f"{value!r} is not a positive dollar amount, such as 4")
    return amount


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


def sift_home(env: Mapping[str, str]) -> Path:
    return Path(env.get("HOME") or Path.home()) / ".sift"


def calibrate_offline(args: argparse.Namespace, env: Mapping[str, str], ask: Callable[[str], str]) -> int:
    """`--report` and `--apply`, which need neither GitHub nor a model."""
    paths = Paths(sift_home(env))
    if args.apply:
        return apply_learned(paths, ask, print, now=utc_now())
    text = render_trend(load_records(paths, args.repo), scope=args.repo or "every repository")
    if args.output:
        args.output.write_text(text, encoding="utf-8")
        print(f"sift: wrote the report to {args.output}")
    else:
        print(text)
    return 0


def calibrate_command(args: argparse.Namespace, env: Mapping[str, str], token: str, agent_runner: AgentRunner) -> int:
    if not args.repo or not (args.pr or args.since):
        print("sift: calibrate needs --repo and either --pr or --since (or --report, --apply)", file=sys.stderr)
        return 2
    if args.replay and not args.agent:
        print(
            "sift: --replay needs --agent, because PR-Agent reviews a PR's current diff, not the one it first had",
            file=sys.stderr,
        )
        return 2
    try:
        backend = backend_for(args.agent, env, agent_runner)
        user_config = read_user_config(env)
        user_guidance = read_user_file(env, "review.md")
        cfg = parse_config(None, user=user_config)
    except BackendError as error:
        print(f"sift: {error}", file=sys.stderr)
        return 2
    except ConfigError as error:
        print(f"sift: {USER_CONFIG_PATH} is invalid: {error}", file=sys.stderr)
        return 2
    gh = GitHub(token, args.repo)
    try:
        numbers = list(dict.fromkeys(args.pr or [])) or gh.merged_pull_numbers(args.since)
    except GitHubError as error:
        print(f"sift: could not list the merged PRs of {args.repo}: {error}", file=sys.stderr)
        return 1
    if not numbers:
        print(f"sift: no PRs merged in {args.repo} since {args.since:%Y-%m-%d}")
        return 0
    print(f"sift: calibrating {len(numbers)} PR(s) of {args.repo} with {cfg.roles.verifier} on {backend.name}")
    budget = Budget(args.max_usd)
    paths = Paths(sift_home(env))
    outcome = calibrate(
        gh,
        backend.model_factory(budget),
        budget,
        model=cfg.roles.verifier,
        repository=args.repo,
        numbers=numbers,
        paths=paths,
        now=utc_now(),
        replay_setup=ReplaySetup(
            token,
            settings_from(env, token, dry_run=True, user_config=user_config, user_guidance=user_guidance),
            backend,
        )
        if args.replay
        else None,
    )
    for record in outcome.records:
        print(render_pr(record))
    for skip in outcome.skipped:
        print(f"PR #{skip.pr_number}: skipped, {skip.reason}")
    print()
    print(render_trend(load_records(paths, args.repo), scope=args.repo), end="")
    if outcome.learn_failed:
        print("sift: the judge gave no answer when asked for rule suggestions; run calibrate again to retry")
    if outcome.suggestions:
        print(f"sift: {len(outcome.suggestions)} suggestion(s) in {paths.learned}; run `sift calibrate --apply`")
    spent = sum(u.usd for u in budget.usage.values())
    print(
        f"sift: spent ${spent:.4f}"
        + (f" notional on {backend.name} ({backend.note})" if backend.billing == "subscription" else "")
    )
    return 0


def bot_login(env: Mapping[str, str]) -> str:
    return env.get("SIFT_BOT_LOGIN") or DEFAULT_BOT_LOGIN


def settings_from(
    env: Mapping[str, str],
    token: str,
    *,
    dry_run: bool,
    user_config: str | None = None,
    user_guidance: str | None = None,
) -> Settings:
    return Settings(
        mode=Mode.parse(env.get("SIFT_APPROVALS")),
        bot_login=bot_login(env),
        github_token=token,
        dry_run=dry_run,
        secrets=secret_values(env, [token]),
        user_config=user_config,
        user_guidance=user_guidance,
        jira=jira_auth(env),
    )


def read_user_file(env: Mapping[str, str], name: str) -> str | None:
    """The text of ~/.sift/<name>, or None when there is no such file. Raises ConfigError when it cannot be read."""
    home = env.get("HOME")
    if not home:
        return None
    try:
        return (Path(home) / ".sift" / name).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as error:
        raise ConfigError(f"cannot read it: {error}") from None


def read_user_config(env: Mapping[str, str]) -> str | None:
    """The text of ~/.sift/config.yml, or None when there is no such file. Raises ConfigError when it is invalid."""
    text = read_user_file(env, "config.yml")
    if text is not None:
        parse_config(None, user=text)
    return text


def execute(
    gh: GitHub,
    repository: str,
    trigger: Trigger,
    settings: Settings,
    backend: Backend,
    record_file: Path,
    env: Mapping[str, str],
) -> RunResult:
    """Run one review and write its record, an `error` record if it crashes."""
    started_at = utc_now()
    try:
        result = asyncio.run(run(gh, trigger, settings, backend))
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
                dry_run=settings.dry_run,
                error=error,
            ),
            record_file,
            env,
        )
        raise
    write_record(result.record, record_file, env)
    print(f"sift: wrote the run record to {record_file}")
    return result


def print_outcome(result: RunResult) -> None:
    if result.skipped:
        print(f"sift: skipped: {result.skipped}")
    else:
        print(f"sift: posted a review ({result.event}); approval: {result.action}")


def review_command(args: argparse.Namespace, env: Mapping[str, str], token: str, agent_runner: AgentRunner) -> int:
    match = PR_URL.match(args.pr_url)
    if not match:
        print(f"sift: {args.pr_url!r} is not a pull request URL", file=sys.stderr)
        return 2
    repository, number = match["repo"], int(match["number"])
    try:
        backend = backend_for(args.agent, env, agent_runner)
    except BackendError as error:
        print(f"sift: {error}", file=sys.stderr)
        return 2
    try:
        user_config = read_user_config(env)
    except ConfigError as error:
        print(f"sift: {USER_CONFIG_PATH} is invalid: {error}", file=sys.stderr)
        return 2
    try:
        user_guidance = read_user_file(env, "review.md")
    except ConfigError as error:
        print(f"sift: {USER_GUIDANCE_PATH} is invalid: {error}", file=sys.stderr)
        return 2
    if user_config is not None:
        print(f"sift: reading {USER_CONFIG_PATH}; its keys override the repository's settings")
    if user_guidance is not None:
        print(f"sift: reading {USER_GUIDANCE_PATH}; its rules join the repository's REVIEW.md")
    result = execute(
        GitHub(token, repository),
        repository,
        Trigger(pr_number=number, manual=True, budget_usd=args.budget),
        settings_from(env, token, dry_run=not args.post, user_config=user_config, user_guidance=user_guidance),
        backend,
        local_record_path(env, repository, number),
        env,
    )
    if args.post:
        print_outcome(result)
    else:
        print(format_dry_run(result), end="")
    print(usage_line(result.record, backend))
    return 0


def thumbs_up_look(gh: GitHub, env: Mapping[str, str]) -> int:
    """Name the PRs a thumbs-up approved, as the `thumbs-up-prs` step output, a JSON list. Reviews nothing: the
    workflow runs one review job per PR, in that PR's concurrency group, with SIFT_THUMBS_UP_PR set."""
    numbers = approved_overrides(gh, bot_login(env))
    print(f"sift: thumbs-up approved the review of PR(s): {numbers}" if numbers else "sift: no thumbs-up to act on")
    if output := env.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as handle:
            handle.write(f"thumbs-up-prs={json.dumps(numbers)}\n")
    return 0


def actions_command(env: Mapping[str, str], token: str) -> int:
    name, path = env.get("GITHUB_EVENT_NAME"), env.get("GITHUB_EVENT_PATH")
    repository = env.get("GITHUB_REPOSITORY")
    if not (name and path and repository):
        print(
            "sift: GITHUB_EVENT_NAME, GITHUB_EVENT_PATH and GITHUB_REPOSITORY are required "
            "(or run `sift review PR_URL`)",
            file=sys.stderr,
        )
        return 2
    gh = GitHub(token, repository)
    if name in POLL_EVENTS:
        claimed = env.get("SIFT_THUMBS_UP_PR")
        if not claimed:
            return thumbs_up_look(gh, env)
        if not claimed.isdigit():
            print(f"sift: SIFT_THUMBS_UP_PR {claimed!r} is not a PR number", file=sys.stderr)
            return 2
        thumbs_up = claim_override(gh, int(claimed), bot_login(env))
        if thumbs_up is None:
            print(f"sift: the thumbs-up on PR {claimed} no longer counts, so Sift did not review it")
            return 0
        trigger = thumbs_up
    else:
        parsed = parse_event(name, json.loads(Path(path).read_text(encoding="utf-8")))
        if isinstance(parsed, Ignored):
            print(f"sift: ignoring event: {parsed.reason}")
            return 0
        trigger = parsed
    result = execute(
        gh,
        repository,
        trigger,
        settings_from(env, token, dry_run=False),
        api_backend(env),
        actions_record_path(env),
        env,
    )
    print_outcome(result)
    return 0


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
    *,
    token_lookup: Callable[[], str | None] = gh_auth_token,
    agent_runner: AgentRunner = subprocess_agent,
    ask: Callable[[str], str] = input,
) -> int:
    args = build_parser().parse_args(argv)
    env = os.environ if env is None else env
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stderr)
    logging.getLogger("httpx").setLevel(logging.WARNING)

    if args.command == "calibrate" and (args.report or args.apply):
        return calibrate_offline(args, env, ask)
    local = args.command in ("review", "report", "calibrate")
    token = env.get("GITHUB_TOKEN") or (token_lookup() if local else None)
    if not token:
        hint = " and `gh auth token` gave no token; run `gh auth login`" if local else ""
        print(f"sift: GITHUB_TOKEN is not set{hint}", file=sys.stderr)
        return 2
    if args.command == "report":
        return report_command(args, token)
    if args.command == "review":
        return review_command(args, env, token, agent_runner)
    if args.command == "calibrate":
        return calibrate_command(args, env, token, agent_runner)
    return actions_command(env, token)


if __name__ == "__main__":
    raise SystemExit(main())
