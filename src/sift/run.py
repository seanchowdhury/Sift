"""The one orchestration shell: all GitHub and model I/O happens here, around the pure core."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from sift import __version__
from sift import finder as finder_module
from sift import spend as spend_module
from sift.approval import (
    Action,
    Approve,
    Dismiss,
    Intent,
    KeepApproval,
    Mode,
    PriorApproval,
    ReuseOutcome,
    WouldApprove,
    WouldNotApprove,
    classify_intent,
    decide,
    evaluate_policy,
    find_prior,
    parse_reuse_rule,
    reuse_outcome,
)
from sift.config import CONFIG_PATH, GUIDANCE_PATH, ConfigError, SiftConfig, parse_config
from sift.domain import ChangedFile, Coverage, PullRequestFacts, Rejected, Triage, Verified
from sift.finder import FinderResult
from sift.github import GitHubError
from sift.llm import Budget, ModelClient, finder_cost_usd
from sift.render import CheckConclusion, CheckOutput, RenderedReview, check_output, patch_lines, render_review
from sift.scope import decide_scope
from sift.triage import FINGERPRINT_MARKER, triage
from sift.usage import NO_ACTION, RunRecord, TriggerKind, build_record
from sift.verify import verify_all

log = logging.getLogger("sift")

CHECK_NAME = "sift"
WRITE_ROLES = frozenset({"admin", "maintain", "write"})

Finder = Callable[[str, SiftConfig, str], Awaitable[FinderResult]]
ModelFactory = Callable[[Budget], ModelClient]
Clock = Callable[[], datetime]


class GitHubApi(Protocol):
    def pull_request(self, number: int) -> PullRequestFacts: ...
    def changed_files(self, number: int) -> list[ChangedFile]: ...
    def file_text(self, path: str, ref: str) -> str | None: ...
    def permission(self, login: str) -> str: ...
    def reviews(self, number: int) -> list[dict]: ...
    def review_comments(self, number: int) -> list[dict]: ...
    def comment_reactions(self, comment_id: int) -> list[dict]: ...
    def pr_commit_shas(self, number: int) -> list[str]: ...
    def compare_diff(self, base: str, head: str) -> str | None: ...
    def create_review(self, number: int, *, commit_id: str, body: str, event: str, comments: list[dict]) -> dict: ...
    def dismiss_review(self, number: int, review_id: int, message: str) -> None: ...
    def create_check_run(self, *, head_sha: str, name: str, conclusion: str, title: str, summary: str) -> dict: ...
    def issue_comments(self, number: int) -> list[dict]: ...
    def create_issue_comment(self, number: int, body: str) -> dict: ...
    def artifacts(self) -> Iterator[dict]: ...
    def artifact_zip(self, artifact_id: int) -> bytes: ...


@dataclass(frozen=True)
class Trigger:
    pr_number: int
    manual: bool
    actor: str | None = None


@dataclass(frozen=True)
class Settings:
    mode: Mode
    bot_login: str
    github_token: str
    dry_run: bool = False


@dataclass(frozen=True)
class Findings:
    triage: Triage
    coverage: Coverage
    visible: Mapping[str, frozenset[int]]
    files_reviewed: int


@dataclass(frozen=True)
class RunResult:
    record: RunRecord
    skipped: str | None = None
    review: RenderedReview | None = None
    event: str = "COMMENT"
    action: Action = NO_ACTION
    check: CheckOutput | None = None


def trigger_kind(trigger: Trigger) -> TriggerKind:
    if not trigger.manual:
        return "pull_request"
    return "comment" if trigger.actor is not None else "cli"


def utc_now() -> datetime:
    return datetime.now(UTC)


def _is_bot(item: Mapping, bot_login: str) -> bool:
    return (item.get("user") or {}).get("login", "").lower() == bot_login.lower()


def _earlier_fingerprints(gh: GitHubApi, pr: PullRequestFacts, reviews: Sequence[Mapping],
                          comments: Sequence[Mapping], bot_login: str) -> tuple[set[str], set[str]]:
    """Fingerprints of Sift's earlier findings on this PR, and those a thumbs-down dismissed.

    Only a user with write access who is not the PR author can dismiss, so an author cannot
    silence a finding that blocks their own approval.
    """
    previous: set[str] = set()
    dismissed: set[str] = set()
    can_dismiss: dict[str, bool] = {}

    def may_dismiss(reaction: Mapping) -> bool:
        login = (reaction.get("user") or {}).get("login", "")
        if reaction.get("content") != "-1" or login.lower() in (pr.author.lower(), bot_login.lower()):
            return False
        if login not in can_dismiss:
            can_dismiss[login] = gh.permission(login) in WRITE_ROLES
        return can_dismiss[login]

    for review in filter(lambda r: _is_bot(r, bot_login), reviews):
        previous.update(FINGERPRINT_MARKER.findall(review.get("body") or ""))
    for comment in filter(lambda c: _is_bot(c, bot_login), comments):
        found = FINGERPRINT_MARKER.findall(comment.get("body") or "")
        if not found:
            continue
        previous.update(found)
        if any(may_dismiss(r) for r in gh.comment_reactions(comment["id"])):
            dismissed.update(found)
    return previous, dismissed


def _post_check(gh: GitHubApi, pr: PullRequestFacts, output: CheckOutput) -> None:
    try:
        gh.create_check_run(head_sha=pr.head_sha, name=CHECK_NAME, conclusion=output.conclusion,
                            title=output.title, summary=output.summary)
    except GitHubError as error:
        log.warning("could not post the `%s` check run: %s", CHECK_NAME, error)


def _skip(gh: GitHubApi, pr: PullRequestFacts, settings: Settings, reason: str, *,
          conclusion: CheckConclusion, title: str) -> CheckOutput:
    check = CheckOutput(conclusion, title, reason)
    if not settings.dry_run and not pr.is_fork:
        _post_check(gh, pr, check)
    return check


def _over_budget(gh: GitHubApi, pr: PullRequestFacts, cfg: SiftConfig, settings: Settings, trigger: Trigger,
                 now: datetime) -> tuple[str, CheckOutput] | None:
    """Why the monthly budget stops this review, and the check that says so. None when it may go ahead.

    A skip is never silent: the `sift` check says why, and so does a PR comment, posted once per PR per month
    unless someone asked for the review with `/sift review`.
    """
    assert cfg.budget.monthly_usd is not None
    try:
        spend = spend_module.month_spend(gh, now)
    except GitHubError as error:
        reason, title = spend_module.unreadable_reason(error), "Budget unknown"
        month = spend_module.month_start(now)
    else:
        decision = spend_module.decide(spend, cfg.budget.monthly_usd, cfg.budget.max_usd_per_review)
        log.info("monthly budget: $%.4f of $%.2f spent, next review about $%.4f", decision.spent_usd,
                 decision.limit_usd, decision.estimate_usd)
        if decision.allowed:
            return None
        reason, title, month = decision.reason or "", "Monthly budget reached", spend.month_start
    check = _skip(gh, pr, settings, reason, conclusion="neutral", title=title)
    if not settings.dry_run and not pr.is_fork:
        try:
            comments = [] if trigger.manual else gh.issue_comments(pr.number)
            if not spend_module.noticed_this_month(comments, settings.bot_login, month):
                gh.create_issue_comment(pr.number, spend_module.budget_notice(reason, month))
        except GitHubError as error:
            log.warning("could not post the budget comment: %s", error)
    return reason, check


async def _reuse_outcome(gh: GitHubApi, pr: PullRequestFacts, prior: PriorApproval, cfg: SiftConfig,
                         client: ModelClient, policy_passed: bool) -> ReuseOutcome:
    rule = parse_reuse_rule(cfg.approval.reuse)
    if prior.commit == pr.head_sha:
        return reuse_outcome(rule, commit_present=True, intent=Intent.IDENTICAL, review_passed=policy_passed)
    if prior.commit not in gh.pr_commit_shas(pr.number):
        return ReuseOutcome(commit_present=False, intent=Intent.NEW, allowed=False)
    intent = await classify_intent(
        client, cfg.roles.summarizer,
        earlier_pr_diff=gh.compare_diff(pr.base_sha, prior.commit),
        head_pr_diff=gh.compare_diff(pr.base_sha, pr.head_sha),
        fetch_delta=lambda: gh.compare_diff(prior.commit, pr.head_sha),
    )
    return reuse_outcome(rule, commit_present=True, intent=intent, review_passed=policy_passed)


def _coverage(finder_result: FinderResult, verified: Sequence, reviewable: set[str]) -> Coverage:
    rejections = [v.verdict for v in verified if isinstance(v.verdict, Rejected)]
    return Coverage(
        failed_passes=finder_result.failed_passes,
        no_pass_completed=finder_result.failed_passes > 0 and finder_result.completed_passes == 0,
        unreviewed_files=tuple(sorted(finder_result.unreviewed_files & reviewable)),
        budget_exhausted=any(r.kind == "budget" for r in rejections),
        verifier_errors=sum(r.kind == "error" for r in rejections),
    )


async def _default_find(pr_url: str, cfg: SiftConfig, token: str) -> FinderResult:
    return await finder_module.find(pr_url, cfg, token)


async def run(gh: GitHubApi, trigger: Trigger, settings: Settings, *, model_factory: ModelFactory,
              find: Finder = _default_find, now: Clock = utc_now) -> RunResult:
    started_at = now()
    pr = gh.pull_request(trigger.pr_number)

    def finish(*, skipped: str | None = None, review: RenderedReview | None = None, event: str = "COMMENT",
               action: Action = NO_ACTION, check: CheckOutput | None = None, budget: Budget | None = None,
               findings: Findings | None = None, candidates: int = 0, verified: Sequence[Verified] = ()) -> RunResult:
        record = build_record(
            sift_version=__version__, repository=pr.base_repo, pr_number=pr.number, head_sha=pr.head_sha,
            trigger=trigger_kind(trigger), started_at=started_at.isoformat(timespec="seconds"),
            finished_at=now().isoformat(timespec="seconds"), mode=settings.mode, dry_run=settings.dry_run,
            usage=budget.usage if budget else {}, skipped=skipped,
            files_reviewed=findings.files_reviewed if findings else 0, candidates=candidates, verified=verified,
            triage=findings.triage if findings else None, coverage=findings.coverage if findings else Coverage(),
            action=action, check=check)
        return RunResult(record, skipped, review, event, action, check)

    if trigger.manual and trigger.actor is not None:
        role = gh.permission(trigger.actor)
        if role not in WRITE_ROLES:
            return finish(skipped=f"{trigger.actor} has {role} permission; `/sift review` needs write access")

    files = gh.changed_files(pr.number)
    try:
        cfg = parse_config(gh.file_text(CONFIG_PATH, pr.base_sha), gh.file_text(GUIDANCE_PATH, pr.base_sha))
    except ConfigError as error:
        reason = f"{CONFIG_PATH} on the base branch is invalid: {error}"
        return finish(skipped=reason, check=_skip(gh, pr, settings, reason, conclusion="failure",
                                                  title="Invalid config"))

    scope = decide_scope(pr, files, cfg.scope, manual=trigger.manual)
    if not scope.review:
        return finish(skipped=scope.reason, check=_skip(gh, pr, settings, scope.reason, conclusion="neutral",
                                                        title="Skipped"))
    reviewable = {f.path for f in scope.files}

    if cfg.budget.monthly_usd is not None and (stopped := _over_budget(gh, pr, cfg, settings, trigger, started_at)):
        return finish(skipped=stopped[0], check=stopped[1])

    budget = Budget(cfg.budget.max_usd_per_review)
    client = model_factory(budget)
    finder_result = await find(pr.url, cfg, settings.github_token)
    if finder_result.prompt_tokens or finder_result.completion_tokens:
        budget.charge("finder", cfg.roles.finder, prompt_tokens=finder_result.prompt_tokens,
                      completion_tokens=finder_result.completion_tokens, calls=finder_result.completed_passes,
                      usd=finder_cost_usd(cfg.roles.finder, finder_result.prompt_tokens,
                                          finder_result.completion_tokens))

    verified = await verify_all(
        finder_result.candidates, model=cfg.roles.verifier, client=client,
        read_file=lambda path: gh.file_text(path, pr.head_sha), reviewable=reviewable, guidance=cfg.guidance)
    coverage = _coverage(finder_result, verified, reviewable)

    reviews, comments = gh.reviews(pr.number), gh.review_comments(pr.number)
    previous, dismissed = _earlier_fingerprints(gh, pr, reviews, comments, settings.bot_login)
    result = triage(verified, cfg.review, previous, dismissed)

    changed_paths = [p for f in files for p in (f.path, f.previous_path) if p]
    policy = evaluate_policy(pr, changed_paths, result, cfg.approval, settings.bot_login, coverage)
    prior = find_prior(reviews, settings.bot_login)
    reuse = None
    if settings.mode is Mode.ON and prior is not None and prior.state != "withdrawn":
        reuse = await _reuse_outcome(gh, pr, prior, cfg, client, policy.passed)
    action = decide(settings.mode, policy, prior, reuse)

    findings = Findings(result, coverage, {f.path: patch_lines(f.patch) for f in scope.files}, len(scope.files))
    check = check_output(result, cfg.check.fail_on, coverage)
    if settings.dry_run:
        rendered, event = _render(findings, action, prior, pr)
    else:
        rendered, event, action = _publish(gh, pr, findings, action, prior, check)
    return finish(review=rendered, event=event, action=action, check=check, budget=budget, findings=findings,
                  candidates=len(finder_result.candidates), verified=verified)


def _approval_event(action: Action, prior: PriorApproval | None, pr: PullRequestFacts) -> tuple[str, str | None]:
    """The review event, and the commit named in the hidden approval marker (None unless approving)."""
    if isinstance(action, Approve):
        return "APPROVE", pr.head_sha
    if isinstance(action, KeepApproval) and prior is not None and prior.state == "stale":
        return "APPROVE", prior.commit
    return "COMMENT", None


def _render(findings: Findings, action: Action, prior: PriorApproval | None,
            pr: PullRequestFacts) -> tuple[RenderedReview, str]:
    event, approval_sha = _approval_event(action, prior, pr)
    rendered = render_review(findings.triage, action, findings.coverage, files_reviewed=findings.files_reviewed,
                             visible=findings.visible, approval_sha=approval_sha)
    return rendered, event


def _publish(gh: GitHubApi, pr: PullRequestFacts, findings: Findings, action: Action, prior: PriorApproval | None,
             check: CheckOutput) -> tuple[RenderedReview, str, Action]:
    """Post the review and the check. Returns what was posted, and the action that actually happened."""
    if isinstance(action, Dismiss) and prior is not None and prior.state == "approved":
        try:
            gh.dismiss_review(pr.number, action.review_id, f"Sift: {action.reason}.")
        except GitHubError as error:
            action = WouldNotApprove((f"could not withdraw the earlier approval: {error}",))

    def post(current: Action) -> tuple[RenderedReview, str]:
        rendered, event = _render(findings, current, prior, pr)
        gh.create_review(pr.number, commit_id=pr.head_sha, body=rendered.body, event=event,
                         comments=[c.as_api() for c in rendered.comments])
        return rendered, event

    try:
        rendered, event = post(action)
    except GitHubError as error:
        if _approval_event(action, prior, pr)[0] != "APPROVE":
            raise
        log.warning("could not submit the approval: %s", error)
        action = WouldApprove(f"submitting the approval failed: {error}")
        rendered, event = post(action)
    _post_check(gh, pr, check)
    return rendered, event, action
