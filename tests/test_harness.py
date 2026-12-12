from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass

from conftest import make_candidate, make_pr, sync

from sift.config import parse_config
from sift.harness import Charge, HarnessResult, ReviewTask, Workspace, orchestrate, plan_tasks
from sift.llm import Budget
from sift.workspace import CheckoutError

PR = make_pr()
TASKS = plan_tasks(parse_config(None))  # two tasks at the standard level


class Source:
    def __init__(self, diff: str | None = "the diff"):
        self.diff = diff

    def compare_diff(self, base, head):
        assert (base, head) == (PR.base_sha, PR.head_sha)
        return self.diff


class Checkouts:
    """A checkout that records when it is entered and left."""

    def __init__(self, root, *, broken=False):
        self.root, self.broken = root, broken
        self.entered: list[tuple] = []
        self.left = 0

    @contextmanager
    def __call__(self, repository, sha, token):
        if self.broken:
            raise CheckoutError("denied")
        self.entered.append((repository, sha, token))
        try:
            yield self.root
        finally:
            self.left += 1


@dataclass
class Fake:
    name: str
    model: str
    billing: str
    needs_workspace: bool
    usd: float | None
    found: int = 1
    seen: list | None = None

    async def review(self, task: ReviewTask, pr, workspace: Workspace | None) -> HarnessResult:
        (self.seen if self.seen is not None else []).append(workspace)
        candidates = tuple(make_candidate("a.py", n + 1, lens=task.name) for n in range(self.found))
        return HarnessResult(task.name, candidates, Charge(self.name, self.model, 10, 5, self.usd, self.billing))  # type: ignore[arg-type]


def api(**kw) -> Fake:
    return Fake("pr-agent", "gemini/g", "api", False, 0.5, **kw)


def agent(**kw) -> Fake:
    return Fake("claude-code", "claude-sonnet-5-5", "subscription", True, 0.25, **kw)


@sync
async def test_harnesses_that_need_nothing_never_touch_git_or_the_diff(tmp_path):
    checkouts = Checkouts(tmp_path)
    result = await orchestrate([(api(), TASKS)], PR, Source(None), "tok", check_out=checkouts)
    assert checkouts.entered == [] and result.completed_passes == 2


@sync
async def test_one_workspace_is_prepared_shared_by_every_harness_that_needs_it_and_cleaned_up(tmp_path):
    checkouts, seen = Checkouts(tmp_path), []
    result = await orchestrate(
        [(agent(seen=seen), TASKS), (agent(seen=seen), TASKS), (api(), TASKS)], PR, Source(), "tok", check_out=checkouts
    )
    assert checkouts.entered == [("acme/widgets", "e" * 40, "tok")] and checkouts.left == 1
    assert seen == [Workspace(tmp_path, "the diff")] * 4 and result.completed_passes == 6


@sync
async def test_when_the_workspace_cannot_be_prepared_its_passes_fail_but_the_others_still_run(tmp_path):
    for source, broken in ((Source(None), False), (Source(), True)):
        checkouts, seen = Checkouts(tmp_path, broken=broken), []
        result = await orchestrate([(agent(seen=seen), TASKS), (api(), TASKS)], PR, source, "tok", check_out=checkouts)
        assert (result.failed_passes, result.completed_passes) == (2, 2) and seen == []
        assert checkouts.entered == []  # a checkout that failed was never entered, and no diff means none was tried


@sync
async def test_a_mixed_run_folds_candidates_and_keeps_one_charge_per_harness_pass(tmp_path):
    result = await orchestrate(
        [(api(found=2), TASKS), (agent(), TASKS)], PR, Source(), "tok", check_out=Checkouts(tmp_path)
    )
    assert len(result.candidates) == 6 and result.completed_passes == 4
    assert (
        sorted((c.harness, c.billing) for c in result.charges)
        == [("claude-code", "subscription")] * 2 + [("pr-agent", "api")] * 2
    )


@sync
async def test_a_mixed_run_ledger_separates_real_spend_from_notional(tmp_path):
    result = await orchestrate([(api(), TASKS), (agent(), TASKS)], PR, Source(), "tok", check_out=Checkouts(tmp_path))
    budget = Budget(1.0)
    for c in result.charges:
        budget.charge("finder", c.model, usd=c.usd, prompt_tokens=c.prompt_tokens, billing=c.billing)
    assert budget.spent_usd == 1.0 and budget.exhausted  # two api passes at $0.5; the subscription rows do not count
    rows = budget.usage
    assert rows["finder:gemini/g/api"].usd == 1.0 and rows["finder:claude-sonnet-5-5/subscription"].usd == 0.5


@sync
async def test_a_pass_that_never_ran_adds_no_charge_row(tmp_path):
    result = await orchestrate([(agent(), TASKS)], PR, Source(None), "tok", check_out=Checkouts(tmp_path))
    assert result.charges == () and result.failed_passes == 2
