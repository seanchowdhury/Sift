"""How an orchestrated review's cap is shared: the verifier's reserve first, then the finder tasks.

The reserve is the most findings the finder tasks can report times `VERIFIER_CALL_USD`, so verification can
finish however much the finders spend. What is left is the finder pool. Each task that starts is granted an even
share of what the pool still has, so a task that spends less leaves more for the ones after it, and one that
spends more leaves less. Nothing is ever taken from the reserve.
"""

from __future__ import annotations

from dataclasses import dataclass, field

MIN_TASK_USD = 0.10  # a task granted less than this is skipped, not started on too little to finish
VERIFIER_CALL_USD = 0.03
"""One verifier call: about 7,000 tokens in (the finding's window, up to three related windows, the system prompt
and the context) and 400 out, at Sonnet-class prices. Gemini Flash costs a tenth of it. An Opus-class verifier costs
four times as much, and the merge before verification means fewer calls than the reserve allows for."""
MAX_RESERVE_SHARE = 0.5  # on a very large PR the reserve may not take more than this share of the cap


def verifier_reserve(cap_usd: float, tasks: int, findings_per_task: int) -> float:
    return min(tasks * findings_per_task * VERIFIER_CALL_USD, cap_usd * MAX_RESERVE_SHARE)


@dataclass
class FinderPool:
    """The money the finder tasks may spend, for `unstarted` tasks that bill an API key.

    A task asks for its grant when it starts, and settles with what it really cost when it ends. A harness that
    cannot be capped (PR-Agent, Codex) is charged after the fact, so it may spend more than it was granted. The
    excess is taken from the grants of the tasks that start later."""

    pool_usd: float
    unstarted: int
    spent_usd: float = 0.0
    granted_usd: float = field(default=0.0, repr=False)  # grants of tasks still running

    def grant(self) -> float | None:
        """The spend the next task may use, or None when its share is below the minimum."""
        if self.unstarted <= 0:
            return None
        share = max(self.pool_usd - self.spent_usd - self.granted_usd, 0.0) / self.unstarted
        self.unstarted -= 1
        if share < MIN_TASK_USD:
            return None
        self.granted_usd += share
        return share

    def settle(self, grant_usd: float, spent_usd: float) -> None:
        self.granted_usd -= grant_usd
        self.spent_usd += spent_usd
