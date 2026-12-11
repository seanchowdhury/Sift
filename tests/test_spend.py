from __future__ import annotations

from datetime import UTC, datetime

import pytest
from conftest import make_record

from sift.spend import (
    MonthSpend,
    budget_notice,
    decide,
    estimate_usd,
    month_start,
    next_month,
    noticed_this_month,
)

DEC = datetime(2026, 12, 1, tzinfo=UTC)


def spend(*costs: float, outcome: str = "reviewed") -> MonthSpend:
    return MonthSpend(DEC, tuple(
        make_record(total_usd=c, outcome=outcome, finished_at=f"2026-12-{n + 1:02d}T10:00:00+00:00")
        for n, c in enumerate(costs)))


def test_the_month_starts_on_the_first_in_utc_and_december_rolls_into_january():
    assert month_start(datetime(2026, 12, 11, 21, 22, 5, 9, tzinfo=UTC)) == DEC
    assert next_month(DEC) == datetime(2027, 1, 1, tzinfo=UTC)
    assert next_month(datetime(2026, 3, 1, tzinfo=UTC)) == datetime(2026, 4, 1, tzinfo=UTC)


def test_the_estimate_is_the_mean_of_reviewed_runs_capped_at_the_per_review_limit():
    assert estimate_usd(spend(0.2, 0.4).records, 1.0) == pytest.approx(0.3)
    assert estimate_usd(spend(3.0).records, 1.0) == 1.0
    assert estimate_usd(spend(0.0, outcome="skipped").records, 0.5) == 0.5


def test_the_estimate_reads_only_the_latest_twenty_reviews():
    assert estimate_usd(spend(*([0.9] * 5 + [0.1] * 20)).records, 1.0) == pytest.approx(0.1)


def test_a_review_that_fits_goes_ahead():
    decision = decide(spend(1.0, 1.0), 10.0, 1.0)
    assert decision.allowed and decision.reason is None
    assert (decision.spent_usd, decision.estimate_usd) == (2.0, 1.0)


def test_a_used_up_budget_stops_the_review_and_says_when_it_resumes():
    decision = decide(spend(5.0, 5.0), 10.0, 1.0)
    assert not decision.allowed
    assert "$10.00 is used up" in decision.reason and "$10.00 spent since December 1" in decision.reason
    assert "January 1" in decision.reason and "budget.monthly_usd" in decision.reason


def test_a_review_that_would_likely_go_over_is_stopped_before_it_runs():
    decision = decide(spend(4.5, 5.0), 10.0, 1.0)
    assert not decision.allowed and "would likely go over" in decision.reason and "about $1.00" in decision.reason


def test_skipped_and_errored_runs_cost_nothing_but_do_not_lower_the_estimate():
    records = spend(0.6).records + spend(0.0, outcome="skipped").records
    assert decide(MonthSpend(DEC, records), 1.0, 1.0).estimate_usd == pytest.approx(0.6)


def test_the_notice_is_marked_with_its_month_and_only_the_bot_counts():
    body = budget_notice("the monthly budget of $10.00 is used up.", DEC)
    assert body.startswith("**Sift skipped this review.** The monthly budget")
    assert noticed_this_month([{"body": body, "user": {"login": "Sift[bot]"}}], "sift[bot]", DEC)
    assert not noticed_this_month([{"body": body, "user": {"login": "mallory"}}], "sift[bot]", DEC)
    assert not noticed_this_month([{"body": body, "user": {"login": "sift[bot]"}}], "sift[bot]",
                                  datetime(2027, 1, 1, tzinfo=UTC))
