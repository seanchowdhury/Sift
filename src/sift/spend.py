"""The monthly cost cap: add up this month's run records and decide whether one more review fits.

The spend is what Sift's own records say it cost: logged tokens times list price. It does not ask a provider for the
key's real usage. Only `month_spend` touches the network. `decide` and `budget_notice` are pure.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sift.config import CONFIG_PATH
from sift.report import fetch_records
from sift.usage import RunRecord

ESTIMATE_RUNS = 20
BUDGET_MARKER = re.compile(r"<!-- sift:budget month=(\d{4}-\d{2}) -->")


@dataclass(frozen=True)
class MonthSpend:
    month_start: datetime
    records: tuple[RunRecord, ...]
    unreadable: int = 0

    @property
    def spent_usd(self) -> float:
        return sum(r.total_usd for r in self.records)


@dataclass(frozen=True)
class CapDecision:
    allowed: bool
    limit_usd: float
    spent_usd: float
    estimate_usd: float
    reason: str | None = None


def month_start(now: datetime) -> datetime:
    """The first moment of `now`'s calendar month in UTC."""
    return now.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def next_month(start: datetime) -> datetime:
    return start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)


def _finished(record: RunRecord) -> datetime | None:
    try:
        finished = datetime.fromisoformat(record.finished_at)
    except ValueError:
        return None
    return finished if finished.tzinfo else finished.replace(tzinfo=UTC)


def month_spend(gh, now: datetime) -> MonthSpend:
    """This month's run records from the repository's artifacts. Raises `GitHubError` when they cannot be listed."""
    start = month_start(now)
    fetched = fetch_records(gh, start)
    records = tuple(r for r in fetched.records if (f := _finished(r)) is not None and f >= start)
    return MonthSpend(start, records, fetched.unreadable + fetched.unsupported)


def estimate_usd(records: Sequence[RunRecord], max_usd_per_review: float) -> float:
    """What the next review will likely cost: the mean of the latest reviewed runs, never above the per-review cap.

    With no reviewed run this month, the per-review cap, since that is the most one review can spend.
    """
    reviewed = sorted((r for r in records if r.outcome == "reviewed"), key=lambda r: r.finished_at)[-ESTIMATE_RUNS:]
    if not reviewed:
        return max_usd_per_review
    return min(sum(r.total_usd for r in reviewed) / len(reviewed), max_usd_per_review)


def _money(usd: float) -> str:
    return f"${usd:,.2f}"


def decide(spend: MonthSpend, limit_usd: float, max_usd_per_review: float) -> CapDecision:
    spent = spend.spent_usd
    estimate = estimate_usd(spend.records, max_usd_per_review)
    resumes = f"Reviews resume on {next_month(spend.month_start):%B} 1 (UTC)"
    if spent >= limit_usd:
        reason = (f"the monthly budget of {_money(limit_usd)} is used up: {_money(spent)} spent since "
                  f"{spend.month_start:%B} 1 (UTC). {resumes}, or an admin can raise `budget.monthly_usd` in "
                  f"{CONFIG_PATH} on the base branch.")
        return CapDecision(False, limit_usd, spent, estimate, reason)
    if spent + estimate > limit_usd:
        reason = (f"this review would likely go over the monthly budget of {_money(limit_usd)}: {_money(spent)} spent "
                  f"since {spend.month_start:%B} 1 (UTC), and a review costs about {_money(estimate)}. {resumes}, "
                  f"or an admin can raise `budget.monthly_usd` in {CONFIG_PATH} on the base branch.")
        return CapDecision(False, limit_usd, spent, estimate, reason)
    return CapDecision(True, limit_usd, spent, estimate)


def unreadable_reason(error: Exception) -> str:
    return (f"it could not add up this month's spend for the monthly budget ({error}). The workflow needs "
            "`actions: read` permission to list Sift's run records. Sift does not review while it cannot check "
            "the budget.")


def budget_notice(reason: str, month: datetime) -> str:
    """The PR comment for a review skipped by the cap. The hidden marker lets Sift post it once per PR per month."""
    return f"**Sift skipped this review.** {reason[:1].upper()}{reason[1:]}\n\n<!-- sift:budget month={month:%Y-%m} -->"


def noticed_this_month(comments: Sequence[dict], bot_login: str, month: datetime) -> bool:
    key = f"{month:%Y-%m}"
    return any((c.get("user") or {}).get("login", "").lower() == bot_login.lower()
               and key in BUDGET_MARKER.findall(c.get("body") or "") for c in comments)
