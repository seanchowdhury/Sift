"""The one orchestration shell: all GitHub and model I/O happens here, around the pure core."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Protocol

import httpx

from sift import __version__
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
from sift.backend import Backend
from sift.config import CONFIG_PATH, GUIDANCE_PATH, USER_CONFIG_PATH, ConfigError, SiftConfig, parse_config
from sift.context import PrDescription, context_block, providers_for, tickets_text, unavailable_note
from sift.domain import ChangedFile, Coverage, PrSummary, PullRequestFacts, Rejected, Triage, Verified
from sift.estimate import estimate
from sift.explain import summarize
from sift.github import GitHubError
from sift.harness import FinderResult
from sift.jira import JiraAuth
from sift.llm import Budget, BudgetExceeded, ModelClient, token_price_usd
from sift.merge import merge_candidates
from sift.plan import plan as plan_review
from sift.render import (
    OVER_BUDGET_MARKER,
    CheckConclusion,
    CheckOutput,
    Override,
    RenderedReview,
    check_output,
    claimed_comment,
    clean,
    one_line,
    over_budget_comment,
    parse_override,
    patch_lines,
    redact,
    redact_check,
    redact_review,
    render_review,
)
from sift.risk import Risk, RiskLevel, combine, level_of_label, model_risk, read_risk, rules_risk
from sift.scope import decide_scope
from sift.threads import (
    RECHECK_SYSTEM,
    EarlierThread,
    Fixed,
    Recheck,
    Resolve,
    ThreadPlan,
    ThreadState,
    Unclear,
    build_prompt,
    diff_files,
    earlier_thread,
    open_line,
    parse_recheck,
    plan,
)
from sift.triage import FINGERPRINT_MARKER, triage
from sift.usage import NO_ACTION, OrchestrationNote, RunRecord, TriggerKind, build_record
from sift.verify import MAX_CONCURRENCY, verify_all

log = logging.getLogger("sift")

CHECK_NAME = "sift"
WRITE_ROLES = frozenset({"admin", "maintain", "write"})
JIRA_TIMEOUT_S = 15.0

Clock = Callable[[], datetime]


class GitHubApi(Protocol):
    def pull_request(self, number: int) -> PullRequestFacts: ...
    def changed_files(self, number: int) -> list[ChangedFile]: ...
    def file_text(self, path: str, ref: str) -> str | None: ...
    def permission(self, login: str) -> str: ...
    def reviews(self, number: int) -> list[dict]: ...
    def review_comments(self, number: int) -> list[dict]: ...
    def comment_reactions(self, comment_id: int) -> list[dict]: ...
    def issue(self, number: int) -> tuple[str, str] | None: ...
    def issue_comments(self, number: int) -> list[dict]: ...
    def issue_events(self, number: int) -> list[dict]: ...
    def add_label(self, number: int, label: str) -> None: ...
    def remove_label(self, number: int, label: str) -> None: ...
    def issue_comment_reactions(self, comment_id: int) -> list[dict]: ...
    def open_pull_numbers(self) -> list[int]: ...
    def create_issue_comment(self, number: int, body: str) -> None: ...
    def update_issue_comment(self, comment_id: int, body: str) -> None: ...
    def review_threads(self, number: int) -> list[dict]: ...
    def resolve_thread(self, thread_id: str) -> None: ...
    def unresolve_thread(self, thread_id: str) -> None: ...
    def reply_to_comment(self, number: int, comment_id: int, body: str) -> None: ...
    def minimize(self, node_id: str, classifier: str) -> None: ...
    def pr_commit_shas(self, number: int) -> list[str]: ...
    def compare_diff(self, base: str, head: str) -> str | None: ...
    def create_review(self, number: int, *, commit_id: str, body: str, event: str, comments: list[dict]) -> dict: ...
    def dismiss_review(self, number: int, review_id: int, message: str) -> None: ...
    def create_check_run(self, *, head_sha: str, name: str, conclusion: str, title: str, summary: str) -> dict: ...


@dataclass(frozen=True)
class Trigger:
    """`budget_usd` is what a `/sift review --budget N` or a thumbs-up on the over-budget comment allowed.
    Only a manual run carries one. `reaction` marks a run that a thumbs-up started."""

    pr_number: int
    manual: bool
    actor: str | None = None
    budget_usd: float | None = None
    reaction: bool = False


@dataclass(frozen=True)
class Settings:
    mode: Mode
    bot_login: str
    github_token: str
    dry_run: bool = False
    secrets: frozenset[str] = frozenset()  # values redacted from every model text before it is posted
    user_config: str | None = None  # ~/.sift/config.yml text, laid over .sift.yml; only `sift review` sets it
    user_guidance: str | None = None  # ~/.sift/review.md text, added after REVIEW.md; only `sift review` sets it
    jira: JiraAuth | None = None  # credentials for the `jira` context provider, from the environment


@dataclass(frozen=True)
class Findings:
    triage: Triage
    coverage: Coverage
    visible: Mapping[str, frozenset[int]]
    files_reviewed: int
    plan: ThreadPlan = ThreadPlan()
    resolved: tuple[EarlierThread, ...] = ()
    pr_url: str = ""
    mechanical: int = 0
    unpriced: tuple[str, ...] = ()
    summary: PrSummary | None = None
    summary_failed: bool = False
    plan_note: str = ""

    @property
    def threads_resolved(self) -> int:
        return len(self.resolved)

    @property
    def earlier_open(self) -> tuple[str, ...]:
        """One line per earlier finding that still counts: open threads, then findings raised again with no
        thread of their own. Each fingerprint once."""
        threads = {t.fingerprint: open_line(t, self.pr_url) for t in self.plan.still_open}
        carried = [one_line(f) for f in self.triage.carried if f.fingerprint not in threads]
        return (*threads.values(), *carried)


@dataclass(frozen=True)
class RunResult:
    record: RunRecord
    skipped: str | None = None
    review: RenderedReview | None = None
    event: str = "COMMENT"
    action: Action = NO_ACTION
    check: CheckOutput | None = None
    verified: tuple[Verified, ...] = ()
    triage: Triage | None = None
    plan: ThreadPlan = ThreadPlan()


def trigger_kind(trigger: Trigger) -> TriggerKind:
    if not trigger.manual:
        return "pull_request"
    if trigger.actor is None:
        return "cli"
    return "reaction" if trigger.reaction else "comment"


def utc_now() -> datetime:
    return datetime.now(UTC)


def _is_bot(item: Mapping, bot_login: str) -> bool:
    return (item.get("user") or {}).get("login", "").lower() == bot_login.lower()


def _earlier_fingerprints(
    gh: GitHubApi, pr: PullRequestFacts, reviews: Sequence[Mapping], comments: Sequence[Mapping], bot_login: str
) -> tuple[set[str], set[str]]:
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


def _bare(login: str) -> str:
    """GraphQL logins carry no `[bot]` suffix and REST ones do, so compare without it."""
    return login.lower().removesuffix("[bot]")


def _earlier_threads(
    gh: GitHubApi, pr: PullRequestFacts, comments: Sequence[Mapping], bot_login: str
) -> list[EarlierThread]:
    """Sift's own inline threads on this PR, each with its state.

    A thread is Sift's when its first comment is one of the bot's REST comments. As with a thumbs-down, only a
    user with write access who is not the PR author counts as a person; anyone else resolving a thread is ignored.
    """
    sift_comment_ids = {c["id"] for c in comments if _is_bot(c, bot_login)}
    can_write: dict[str, bool] = {}

    def state_of(raw: Mapping) -> ThreadState:
        if not raw.get("isResolved"):
            return "open"
        resolver = (raw.get("resolvedBy") or {}).get("login") or ""
        if resolver and _bare(resolver) == _bare(bot_login):
            return "resolved_by_sift"
        if not resolver or _bare(resolver) == _bare(pr.author):
            return "resolved_ignored"
        if resolver not in can_write:
            can_write[resolver] = gh.permission(resolver) in WRITE_ROLES
        return "resolved_by_person" if can_write[resolver] else "resolved_ignored"

    found = []
    for raw in gh.review_threads(pr.number):
        first = ((raw.get("comments") or {}).get("nodes") or [{}])[0]
        if first.get("databaseId") in sift_comment_ids and (thread := earlier_thread(raw, state_of(raw))):
            found.append(thread)
    return found


def _read_threads(
    gh: GitHubApi, pr: PullRequestFacts, comments: Sequence[Mapping], bot_login: str
) -> list[EarlierThread] | None:
    """None when GitHub would not give the threads up, so the run can say its review is incomplete."""
    try:
        return _earlier_threads(gh, pr, comments, bot_login)
    except GitHubError as error:
        log.warning("could not read the earlier review threads: %s", error)
        return None


def _threads_to_recheck(
    gh: GitHubApi, head_sha: str, threads: Sequence[EarlierThread]
) -> list[tuple[EarlierThread, bool]]:
    """Threads whose file changed since the commit they were made on, each with whether the file may have been renamed.

    A commit GitHub can no longer compare (after a force-push) counts as changed and possibly renamed.
    """
    changes: dict[str, tuple[tuple[str, str], ...] | None] = {}

    def changed_files(commit: str) -> tuple[tuple[str, str], ...] | None:
        if commit not in changes:
            try:
                diff = gh.compare_diff(commit, head_sha) if commit else None
            except GitHubError as error:
                log.warning("could not compare %s with the head: %s", commit[:7], error)
                diff = None
            changes[commit] = None if diff is None else diff_files(diff)
        return changes[commit]

    due = []
    for thread in threads:
        if thread.commit == head_sha:
            continue
        files = changed_files(thread.commit)
        if files is None:
            due.append((thread, True))  # no diff to rule out a rename, so a missing file is not proof of a fix
        elif any(thread.path in pair for pair in files):
            due.append((thread, any(old == thread.path and new != thread.path for old, new in files)))
    return due


async def _recheck(
    gh: GitHubApi, pr: PullRequestFacts, cfg: SiftConfig, client: ModelClient, due: Sequence[tuple[EarlierThread, bool]]
) -> dict[str, Recheck]:
    """Ask the verifier whether each earlier finding is fixed. Any trouble leaves the answer `Unclear`."""
    semaphore = asyncio.Semaphore(MAX_CONCURRENCY)

    async def one(thread: EarlierThread, renamed: bool) -> tuple[str, Recheck]:
        try:
            text = await asyncio.to_thread(gh.file_text, thread.path, pr.head_sha)
        except GitHubError as error:
            log.warning("could not read %s: %s", thread.path, error)
            return thread.thread_id, Unclear("the file could not be read")
        if text is None:
            return thread.thread_id, Unclear("the file was renamed") if renamed else Fixed("the file was removed", "")
        async with semaphore:
            try:
                answer = await client.complete_json(
                    "verifier", cfg.roles.verifier, RECHECK_SYSTEM, build_prompt(thread, text)
                )
            except BudgetExceeded as error:
                return thread.thread_id, Unclear(str(error))
            except Exception as error:
                log.warning("recheck failed on %s:%s: %s", thread.path, thread.line, error)
                return thread.thread_id, Unclear("the recheck call failed")
        return thread.thread_id, parse_recheck(answer, text)

    return dict(await asyncio.gather(*(one(thread, renamed) for thread, renamed in due)))


def _apply_threads(
    gh: GitHubApi, pr: PullRequestFacts, thread_plan: ThreadPlan, secrets: frozenset[str]
) -> tuple[EarlierThread, ...]:
    """Resolve and reopen threads, each with its reply. Returns the threads it resolved."""
    resolved: list[EarlierThread] = []
    for action in thread_plan.actions:
        thread = action.thread
        try:
            if isinstance(action, Resolve):
                gh.resolve_thread(thread.thread_id)
                resolved.append(thread)
            else:
                gh.unresolve_thread(thread.thread_id)
            gh.reply_to_comment(pr.number, thread.comment_id, redact(action.reply, secrets))
        except GitHubError as error:
            log.warning("could not update the thread on %s:%s: %s", thread.path, thread.line, error)
    return tuple(resolved)


def _hide_older(
    gh: GitHubApi,
    reviews: Sequence[Mapping],
    comments: Sequence[Mapping],
    resolved: Sequence[EarlierThread],
    bot_login: str,
) -> None:
    """Collapse Sift's earlier reviews as outdated, and the findings it just resolved as resolved.

    Runs only after the new review is posted, which lists every finding still open, so nothing current is hidden.
    Only Sift's own items are touched, and a failure only costs tidiness.
    """
    node_ids = {c["id"]: c.get("node_id") for c in comments if _is_bot(c, bot_login)}
    targets = [(r.get("node_id"), "OUTDATED") for r in reviews if _is_bot(r, bot_login)]
    targets += [(node_ids.get(t.comment_id), "RESOLVED") for t in resolved]
    for node_id, classifier in targets:
        if not node_id:
            continue
        try:
            gh.minimize(node_id, classifier)
        except GitHubError as error:
            log.warning("could not hide an earlier Sift comment: %s", error)


async def jira_get(url: str, headers: Mapping[str, str]) -> httpx.Response:
    """The Jira provider's one network call."""
    async with httpx.AsyncClient(timeout=JIRA_TIMEOUT_S) as client:
        return await client.get(url, headers=dict(headers))


def _post_check(gh: GitHubApi, pr: PullRequestFacts, output: CheckOutput) -> None:
    try:
        gh.create_check_run(
            head_sha=pr.head_sha,
            name=CHECK_NAME,
            conclusion=output.conclusion,
            title=output.title,
            summary=output.summary,
        )
    except GitHubError as error:
        log.warning("could not post the `%s` check run: %s", CHECK_NAME, error)


def _skip(
    gh: GitHubApi, pr: PullRequestFacts, settings: Settings, reason: str, *, conclusion: CheckConclusion, title: str
) -> CheckOutput:
    check = CheckOutput(conclusion, title, reason)
    if not settings.dry_run and not pr.is_fork:
        _post_check(gh, pr, check)
    return check


def _post_over_budget(gh: GitHubApi, pr: PullRequestFacts, bot_login: str, body: str) -> None:
    """Edit Sift's earlier over-budget comment, or post one, so each push does not add another."""
    try:
        earlier = [
            c
            for c in gh.issue_comments(pr.number)
            if _is_bot(c, bot_login) and OVER_BUDGET_MARKER in (c.get("body") or "")
        ]
        comment_id = earlier[-1].get("id") if earlier else None
        if isinstance(comment_id, int):
            gh.update_issue_comment(comment_id, body)
        else:
            gh.create_issue_comment(pr.number, body)
    except GitHubError as error:
        log.warning("could not post the over-budget comment: %s", error)


@dataclass(frozen=True)
class _Approved:
    comment_id: int
    body: str
    override: Override
    approver: str


def _approved(gh: GitHubApi, number: int, bot_login: str) -> _Approved | None:
    """PR `number`'s over-budget comment, when someone with write access gave it a thumbs-up that still counts.

    A thumbs-up counts only when it is newer than the comment's last edit, since each push rewrites the comment
    with a new estimate, and only while the comment's estimate is for the PR's head commit. Fork PRs never count.
    """
    comments = [c for c in gh.issue_comments(number) if _is_bot(c, bot_login)]
    offered = [(c, o) for c in comments if (o := parse_override(str(c.get("body") or ""))) is not None]
    if not offered:
        return None
    comment, override = offered[-1]
    comment_id, edited = comment.get("id"), _timestamp(comment.get("updated_at"))
    if not isinstance(comment_id, int) or edited is None:
        return None
    pr = gh.pull_request(number)
    if pr.is_fork or pr.head_sha != override.head_sha:
        return None
    approver = _approver(gh, gh.issue_comment_reactions(comment_id), edited, bot_login)
    if approver is None:
        return None
    return _Approved(comment_id, str(comment.get("body") or ""), override, approver)


def approved_overrides(gh: GitHubApi, bot_login: str) -> list[int]:
    """The open PRs whose over-budget review a thumbs-up approved. GitHub fires no workflow event for a reaction,
    so a scheduled job calls this, and starts one review job per PR in that PR's own concurrency group."""
    return [n for n in gh.open_pull_numbers() if _approved(gh, n, bot_login) is not None]


def claim_override(gh: GitHubApi, number: int, bot_login: str) -> Trigger | None:
    """The run a thumbs-up on PR `number` approved, or None when none counts any more.

    Sift removes the override from the comment before the run starts, so the same thumbs-up never starts a second
    run. This runs in the PR's own concurrency group, so a push that came after the look has already rewritten
    the comment or moved the head, and the thumbs-up no longer counts."""
    approved = _approved(gh, number, bot_login)
    if approved is None:
        return None
    try:
        gh.update_issue_comment(
            approved.comment_id, claimed_comment(approved.body, approved.approver, approved.override)
        )
    except GitHubError as error:
        log.warning("could not mark the thumbs-up on PR %s as used, so Sift did not start it: %s", number, error)
        return None
    log.info("%s approved the over-budget review of PR %s with a thumbs-up", approved.approver, number)
    return Trigger(number, manual=True, actor=approved.approver, budget_usd=approved.override.budget_usd, reaction=True)


def _approver(gh: GitHubApi, reactions: Sequence[Mapping], edited: datetime, bot_login: str) -> str | None:
    """The first user with write access whose thumbs-up came after the comment's last edit."""
    for reaction in reactions:
        user = reaction.get("user")
        login = user.get("login") if isinstance(user, Mapping) else None
        at = _timestamp(reaction.get("created_at"))
        if reaction.get("content") != "+1" or not isinstance(login, str) or at is None or at < edited:
            continue
        if login.lower() != bot_login.lower() and gh.permission(login) in WRITE_ROLES:
            return login
    return None


def _timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _dismiss_unreviewed_approval(gh: GitHubApi, pr: PullRequestFacts, settings: Settings) -> None:
    """An approval of an earlier commit must not cover changes Sift did not review. Dismissing it leaves it stale,
    so a later review can approve again under the reuse rule."""
    prior = find_prior(gh.reviews(pr.number), settings.bot_login)
    if settings.mode is not Mode.ON or prior is None or prior.state != "approved" or prior.commit == pr.head_sha:
        return
    try:
        gh.dismiss_review(
            pr.number, prior.review_id, "Sift: the new changes are over the review budget, so unreviewed."
        )
    except GitHubError as error:
        log.warning("could not dismiss the approval of %s: %s", prior.commit[:7], error)


async def _reuse_outcome(
    gh: GitHubApi, pr: PullRequestFacts, prior: PriorApproval, cfg: SiftConfig, client: ModelClient, policy_passed: bool
) -> ReuseOutcome:
    rule = parse_reuse_rule(cfg.approval.reuse)
    if prior.commit == pr.head_sha:
        return reuse_outcome(rule, commit_present=True, intent=Intent.IDENTICAL, review_passed=policy_passed)
    if prior.commit not in await asyncio.to_thread(gh.pr_commit_shas, pr.number):
        return ReuseOutcome(commit_present=False, intent=Intent.NEW, allowed=False)
    earlier_pr_diff, head_pr_diff = await asyncio.gather(
        asyncio.to_thread(gh.compare_diff, pr.base_sha, prior.commit),
        asyncio.to_thread(gh.compare_diff, pr.base_sha, pr.head_sha),
    )
    intent = await classify_intent(
        client,
        cfg.roles.summarizer,
        earlier_pr_diff=earlier_pr_diff,
        head_pr_diff=head_pr_diff,
        fetch_delta=lambda: gh.compare_diff(prior.commit, pr.head_sha),
    )
    return reuse_outcome(rule, commit_present=True, intent=intent, review_passed=policy_passed)


def _coverage(finder_result: FinderResult, verified: Sequence, reviewable: set[str]) -> Coverage:
    rejections = [v.verdict for v in verified if isinstance(v.verdict, Rejected)]
    return Coverage(
        failed_passes=finder_result.failed_passes,
        no_pass_completed=finder_result.failed_passes + finder_result.skipped_passes > 0
        and finder_result.completed_passes == 0,
        skipped_tasks=finder_result.skipped_passes,
        unreviewed_files=tuple(sorted(finder_result.unreviewed_files & reviewable)),
        budget_exhausted=any(r.kind == "budget" for r in rejections),
        verifier_errors=sum(r.kind == "error" for r in rejections),
    )


def _hand_set_risk(gh: GitHubApi, pr: PullRequestFacts, bot_login: str) -> tuple[Risk | None, Risk | None]:
    """Risk labels people with write access put on the PR: one set by someone other than the author, which
    overrides Sift's own check, and one the author set, which can only raise the level. An author must not be able
    to lower the risk of their own change, as they cannot dismiss a finding on it either.

    Raises GitHubError when the PR's events cannot be read, since then nobody can tell who set the label.
    """
    on_pr = {label.casefold(): level for label in pr.labels if (level := level_of_label(label)) is not None}
    if not on_pr:
        return None, None
    setters: dict[str, str] = {}
    for event in gh.issue_events(pr.number):
        if not isinstance(event, Mapping) or event.get("event") != "labeled":
            continue
        label, actor = event.get("label"), event.get("actor")
        if not isinstance(label, Mapping) or not isinstance(actor, Mapping):
            continue
        name, login = label.get("name"), actor.get("login")
        if isinstance(name, str) and isinstance(login, str) and name.casefold() in on_pr:
            setters[name.casefold()] = login
    by_people = [
        (on_pr[name], login)
        for name, login in setters.items()
        if _bare(login) != _bare(bot_login) and gh.permission(login) in WRITE_ROLES
    ]

    def strongest(found: list[tuple[RiskLevel, str]]) -> Risk | None:
        if not found:
            return None
        level, login = max(found)
        return Risk(level, (f"the `{level.label}` label was set by hand by {login}",))

    is_author = [_bare(login) == _bare(pr.author) for _, login in by_people]
    return (
        strongest([found for found, mine in zip(by_people, is_author, strict=True) if not mine]),
        strongest([found for found, mine in zip(by_people, is_author, strict=True) if mine]),
    )


def _set_risk_label(gh: GitHubApi, pr: PullRequestFacts, level: RiskLevel) -> str | None:
    """Make `level`'s label the PR's only risk label. Labels are compared by level, so a label already naming it
    in other casing stays. Returns why that failed, or None."""
    try:
        for label in pr.labels:
            if (current := level_of_label(label)) is not None and current is not level:
                gh.remove_label(pr.number, label)
        if level not in {level_of_label(label) for label in pr.labels}:
            gh.add_label(pr.number, level.label)
    except GitHubError as error:
        log.warning("could not set the risk label: %s", error)
        return f"could not set the `{level.label}` label: {error}"
    return None


async def _hand_set(gh: GitHubApi, pr: PullRequestFacts, bot_login: str) -> tuple[Risk | None, Risk | None, bool]:
    """`_hand_set_risk`, and whether the PR's events were unreadable."""
    try:
        override, by_author = await asyncio.to_thread(_hand_set_risk, gh, pr, bot_login)
        return override, by_author, False
    except GitHubError as error:
        log.warning("could not read who set the risk label: %s", error)
        return None, None, True


async def _assess_risk(
    gh: GitHubApi,
    pr: PullRequestFacts,
    cfg: SiftConfig,
    files: Sequence[ChangedFile],
    client: ModelClient,
    settings: Settings,
) -> tuple[Risk, str]:
    """The PR's risk and a note for the review. A hand-set label wins; otherwise Sift classifies the PR. Either way
    the winning level's label becomes the PR's only risk label."""
    by_hand, by_author, unreadable = await _hand_set(gh, pr, settings.bot_login)
    risk = by_hand
    if risk is None:
        paths = [p for f in files for p in (f.path, f.previous_path) if p]
        rules = rules_risk(paths, cfg.risk.low, cfg.risk.high)
        # Nothing ranks above HIGH, so the rules alone settle it without a model call.
        risk = (
            rules
            if rules.level is RiskLevel.HIGH
            else combine(rules, await model_risk(client, cfg.roles.summarizer, files))
        )
        if not unreadable:
            # A person may have set a label while the model ran, so read the labels again before acting.
            try:
                pr = await asyncio.to_thread(gh.pull_request, pr.number)
            except GitHubError as error:
                log.warning("could not read the PR's labels again: %s", error)
                unreadable = True
            else:
                by_hand, by_author, unreadable = await _hand_set(gh, pr, settings.bot_login)
                risk = by_hand or risk
        if by_hand is None and by_author is not None and by_author.level > risk.level:
            risk = by_author
    if unreadable:
        # Keep the labels as they are and take the higher level: a person may have set one.
        labeled = read_risk(pr)
        if labeled > risk.level:
            risk = Risk(labeled, (f"the PR carries `{labeled.label}`",))
        return risk, _risk_note(risk, "could not read who set the risk label, so Sift left it as it is")
    failed = None if settings.dry_run else await asyncio.to_thread(_set_risk_label, gh, pr, risk.level)
    return risk, _risk_note(risk, failed or "")


def _risk_note(risk: Risk, problem: str) -> str:
    """One line for the review's notes. The reasons can hold model text, so they are cleaned."""
    why = clean("; ".join(risk.reasons))
    text = f"risk: {risk.level.name.lower()}" + (f" ({why})" if why else "")
    return " · ".join(filter(None, (text, problem)))


def _human_required(risk: Risk, cfg: SiftConfig) -> str | None:
    if risk.level <= cfg.risk.approve_up_to:
        return None
    if risk.level is RiskLevel.HIGH:
        return "the PR is high risk, so a person must approve it even when Sift finds nothing"
    return f"the PR is {risk.level.name.lower()} risk, above `risk.approve_up_to`, so a person must approve it"


async def run(
    gh: GitHubApi, trigger: Trigger, settings: Settings, backend: Backend, *, now: Clock = utc_now
) -> RunResult:
    started_at = now()
    pr = await asyncio.to_thread(gh.pull_request, trigger.pr_number)

    def finish(
        *,
        skipped: str | None = None,
        review: RenderedReview | None = None,
        event: str = "COMMENT",
        action: Action = NO_ACTION,
        check: CheckOutput | None = None,
        budget: Budget | None = None,
        findings: Findings | None = None,
        candidates: int = 0,
        verified: Sequence[Verified] = (),
        orchestration: OrchestrationNote | None = None,
    ) -> RunResult:
        record = build_record(
            sift_version=__version__,
            repository=pr.base_repo,
            pr_number=pr.number,
            head_sha=pr.head_sha,
            trigger=trigger_kind(trigger),
            started_at=started_at.isoformat(timespec="seconds"),
            finished_at=now().isoformat(timespec="seconds"),
            mode=settings.mode,
            dry_run=settings.dry_run,
            usage=budget.usage if budget else {},
            skipped=skipped,
            files_reviewed=findings.files_reviewed if findings else 0,
            candidates=candidates,
            verified=verified,
            triage=findings.triage if findings else None,
            coverage=findings.coverage if findings else Coverage(),
            action=action,
            check=check,
            threads_resolved=findings.threads_resolved if findings else 0,
            threads_still_open=len(findings.earlier_open) if findings else 0,
            orchestration=orchestration,
        )
        return RunResult(
            record,
            skipped,
            review,
            event,
            action,
            check,
            tuple(verified),
            findings.triage if findings else None,
            findings.plan if findings else ThreadPlan(),
        )

    if trigger.manual and trigger.actor is not None:
        role = await asyncio.to_thread(gh.permission, trigger.actor)
        if role not in WRITE_ROLES:
            return finish(skipped=f"{trigger.actor} has {role} permission; `/sift review` needs write access")

    files, config_text, guidance_text = await asyncio.gather(
        asyncio.to_thread(gh.changed_files, pr.number),
        asyncio.to_thread(gh.file_text, CONFIG_PATH, pr.base_sha),
        asyncio.to_thread(gh.file_text, GUIDANCE_PATH, pr.base_sha),
    )
    try:
        cfg = parse_config(config_text, guidance_text, settings.user_config, settings.user_guidance)
    except ConfigError as error:
        source = f"{CONFIG_PATH} on the base branch" + (
            f" with {USER_CONFIG_PATH} over it" if settings.user_config else ""
        )
        reason = f"{source} is invalid: {error}"
        return finish(
            skipped=reason,
            check=await asyncio.to_thread(
                _skip, gh, pr, settings, reason, conclusion="failure", title="Invalid config"
            ),
        )

    scope = decide_scope(pr, files, cfg.scope, manual=trigger.manual)
    if not scope.review:
        return finish(
            skipped=scope.reason,
            check=await asyncio.to_thread(_skip, gh, pr, settings, scope.reason, conclusion="neutral", title="Skipped"),
        )
    reviewable = {f.path for f in scope.files}

    hidden = tuple(sorted({f.path for f in files} - {f.path for f in scope.finder_files}))
    team = backend.team(cfg) if backend.orchestrator is not None else ()
    review_plan = plan_review(pr, [f.path for f in scope.finder_files], cfg, hidden=hidden, team=team)
    orchestrated = review_plan.mode == "orchestrated"
    # An orchestrated review gives every provider's block to its finders. Any review gives the Jira tickets to
    # its verifier and summarizer, so a single review fetches only those.
    providers = [p for p in providers_for(cfg.context, settings.jira, jira_get) if orchestrated or p.name == "jira"]
    gathered = await context_block(pr, providers, cfg.context.max_chars) if providers else None
    context_failed = gathered.failed if gathered else ()
    if orchestrated:
        block = gathered.text if gathered else ""
        review_plan = plan_review(
            pr,
            [f.path for f in scope.finder_files],
            cfg,
            block,
            hidden,
            team=team,
        )
    note = OrchestrationNote(review_plan.mode, review_plan.reason, 0, context_failed) if orchestrated else None
    if orchestrated:
        limit = cfg.orchestrate.limit(trigger.budget_usd, cfg.budget)
    else:
        limit = cfg.budget.limit(trigger.budget_usd)
    metered = backend.billing == "api"
    cost = estimate(scope.finder_files, cfg, token_price_usd) if metered and not orchestrated else None
    if cost and cost.usd > limit:
        reason = f"the review is estimated at ${cost.usd:.2f}, over the ${limit:.2f} budget"
        if not settings.dry_run:
            body = over_budget_comment(
                cost.usd, limit, cfg.budget.max_override_usd, mechanical=len(scope.mechanical), head_sha=pr.head_sha
            )
            await asyncio.to_thread(_post_over_budget, gh, pr, settings.bot_login, body)
            await asyncio.to_thread(_dismiss_unreviewed_approval, gh, pr, settings)
        check = await asyncio.to_thread(_skip, gh, pr, settings, reason, conclusion="neutral", title="Over budget")
        return finish(skipped=reason, check=check)

    budget = Budget(limit)
    client = backend.model_factory(budget)
    if backend.orchestrator is not None and orchestrated:
        finder_result = await backend.orchestrator(pr, cfg, review_plan, gh, settings.github_token, limit)
    else:
        finder_result = await backend.finder(pr, cfg, hidden, gh, settings.github_token)
    for charge in finder_result.charges:
        budget.charge(
            "finder",
            charge.model,
            prompt_tokens=charge.prompt_tokens,
            completion_tokens=charge.completion_tokens,
            usd=charge.usd,
            billing=charge.billing,
        )

    context = ""
    if cfg.explain.findings or cfg.explain.summary:
        described = await asyncio.to_thread(PrDescription(gh.issue).context, pr)
        tickets = tickets_text(gathered.items) if gathered else ""
        context = "\n\n".join(part for part in (described, tickets) if part)
    candidates = finder_result.candidates
    if orchestrated:
        candidates = tuple(merge_candidates(candidates))
        note = OrchestrationNote(
            review_plan.mode, review_plan.reason, len(finder_result.candidates) - len(candidates), context_failed
        )
    verified = await verify_all(
        candidates,
        model=cfg.roles.verifier,
        client=client,
        read_file=lambda path: gh.file_text(path, pr.head_sha),
        reviewable=reviewable,
        guidance=cfg.guidance,
        explain=cfg.explain.findings,
        context=context,
    )
    coverage = _coverage(finder_result, verified, reviewable)

    risk, risk_note = await _assess_risk(gh, pr, cfg, files, client, settings)
    reviews, comments = await asyncio.gather(
        asyncio.to_thread(gh.reviews, pr.number), asyncio.to_thread(gh.review_comments, pr.number)
    )
    (previous, dismissed), earlier = await asyncio.gather(
        asyncio.to_thread(_earlier_fingerprints, gh, pr, reviews, comments, settings.bot_login),
        asyncio.to_thread(_read_threads, gh, pr, comments, settings.bot_login),
    )
    coverage = replace(coverage, threads_unreadable=earlier is None)
    earlier = earlier or []
    dismissed |= {t.fingerprint for t in earlier if t.state == "resolved_by_person"}
    earlier = [t for t in earlier if t.fingerprint not in dismissed]
    result = triage(verified, cfg.review, previous, dismissed)

    refound = {f.fingerprint for f in result.carried}
    unchecked = [t for t in earlier if t.state in ("open", "resolved_ignored") and t.fingerprint not in refound]
    due = await asyncio.to_thread(_threads_to_recheck, gh, pr.head_sha, unchecked)
    rechecks = await _recheck(gh, pr, cfg, client, due)
    thread_plan = plan(earlier, refound, rechecks, pr.head_sha)

    changed_paths = [p for f in files for p in (f.path, f.previous_path) if p]
    policy = evaluate_policy(
        pr,
        changed_paths,
        result,
        cfg.approval,
        settings.bot_login,
        coverage,
        {t.fingerprint: t.severity for t in thread_plan.still_open if cfg.review.rules_block or not t.rule},
        rules_block=cfg.review.rules_block,
        human_required=_human_required(risk, cfg),
    )
    prior = find_prior(reviews, settings.bot_login)
    reuse = None
    if settings.mode is Mode.ON and prior is not None and prior.state != "withdrawn":
        reuse = await _reuse_outcome(gh, pr, prior, cfg, client, policy.passed)
    action = decide(settings.mode, policy, prior, reuse)

    findings = Findings(
        result,
        coverage,
        {f.path: patch_lines(f.patch) for f in scope.files},
        len(scope.files),
        thread_plan,
        pr_url=pr.url,
        mechanical=len(scope.mechanical),
        unpriced=tuple(sorted({*(cost.unpriced if cost else ()), *budget.unpriced})),
        plan_note=" · ".join(
            filter(
                None,
                (
                    f"orchestrated review: {review_plan.reason}" if orchestrated else "",
                    unavailable_note(context_failed),
                    risk_note,
                ),
            )
        ),
    )
    if cfg.explain.summary and not coverage.no_pass_completed:
        summary = await summarize(
            client,
            cfg.roles.summarizer,
            context=context,
            files=scope.files,
            findings=result.inline + result.summary,
        )
        findings = replace(findings, summary=summary, summary_failed=summary is None)
    check = redact_check(
        check_output(result, cfg.check.fail_on, coverage, rules_block=cfg.review.rules_block), settings.secrets
    )
    if settings.dry_run:
        findings = replace(findings, resolved=tuple(a.thread for a in thread_plan.actions if isinstance(a, Resolve)))
        rendered, event = _render(findings, action, prior, pr, settings.secrets)
    else:
        findings = replace(
            findings, resolved=await asyncio.to_thread(_apply_threads, gh, pr, thread_plan, settings.secrets)
        )
        rendered, event, action = await asyncio.to_thread(
            _publish, gh, pr, findings, action, prior, check, settings.secrets
        )
        await asyncio.to_thread(_hide_older, gh, reviews, comments, findings.resolved, settings.bot_login)
    return finish(
        review=rendered,
        event=event,
        action=action,
        check=check,
        budget=budget,
        findings=findings,
        candidates=len(candidates),
        verified=verified,
        orchestration=note,
    )


def _approval_event(action: Action, prior: PriorApproval | None, pr: PullRequestFacts) -> tuple[str, str | None]:
    """The review event, and the commit named in the hidden approval marker (None unless approving)."""
    if isinstance(action, Approve):
        return "APPROVE", pr.head_sha
    if isinstance(action, KeepApproval) and prior is not None and prior.state == "stale":
        return "APPROVE", prior.commit
    return "COMMENT", None


def _render(
    findings: Findings, action: Action, prior: PriorApproval | None, pr: PullRequestFacts, secrets: frozenset[str]
) -> tuple[RenderedReview, str]:
    event, approval_sha = _approval_event(action, prior, pr)
    rendered = redact_review(
        render_review(
            findings.triage,
            action,
            findings.coverage,
            files_reviewed=findings.files_reviewed,
            visible=findings.visible,
            approval_sha=approval_sha,
            threads_resolved=findings.threads_resolved,
            threads_unresolved=findings.plan.fixed - findings.threads_resolved,
            earlier_open=findings.earlier_open,
            mechanical=findings.mechanical,
            unpriced=findings.unpriced,
            summary=findings.summary,
            summary_failed=findings.summary_failed,
            plan_note=findings.plan_note,
        ),
        secrets,
    )
    return rendered, event


def _publish(
    gh: GitHubApi,
    pr: PullRequestFacts,
    findings: Findings,
    action: Action,
    prior: PriorApproval | None,
    check: CheckOutput,
    secrets: frozenset[str],
) -> tuple[RenderedReview, str, Action]:
    """Post the review and the check. Returns what was posted, and the action that actually happened."""
    if isinstance(action, Dismiss) and prior is not None and prior.state == "approved":
        try:
            gh.dismiss_review(pr.number, action.review_id, f"Sift: {action.reason}.")
        except GitHubError as error:
            action = WouldNotApprove((f"could not withdraw the earlier approval: {error}",))

    def post(current: Action) -> tuple[RenderedReview, str]:
        rendered, event = _render(findings, current, prior, pr, secrets)
        gh.create_review(
            pr.number,
            commit_id=pr.head_sha,
            body=rendered.body,
            event=event,
            comments=[c.as_api() for c in rendered.comments],
        )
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
