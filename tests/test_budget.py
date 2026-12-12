import pytest

from sift.budget import MAX_RESERVE_SHARE, MIN_TASK_USD, VERIFIER_CALL_USD, FinderPool, verifier_reserve


def test_the_verifier_reserve_is_the_finding_caps_times_the_call_estimate_and_never_over_half_the_cap():
    assert verifier_reserve(3.0, 3, 6) == pytest.approx(18 * VERIFIER_CALL_USD)
    assert verifier_reserve(3.0, 100, 6) == 3.0 * MAX_RESERVE_SHARE


def test_tasks_starting_together_each_get_an_even_share_of_the_pool():
    pool = FinderPool(2.4, 4)
    assert [round(pool.grant() or 0, 2) for _ in range(4)] == [0.6, 0.6, 0.6, 0.6]
    assert pool.grant() is None


def test_what_a_task_does_not_spend_goes_to_the_tasks_after_it():
    pool = FinderPool(2.0, 4)
    first = pool.grant()
    assert first == 0.5
    pool.settle(first, 0.1)
    assert pool.grant() == pytest.approx(1.9 / 3)


def test_overspend_by_a_harness_with_no_cap_shrinks_later_grants():
    pool = FinderPool(1.2, 3)
    first = pool.grant()
    assert first == pytest.approx(0.4)
    pool.settle(first, 0.9)  # an uncapped harness spent far over its grant
    second = pool.grant()
    assert second == pytest.approx(0.15)
    assert pool.grant() == pytest.approx(0.15)
    assert pool.spent_usd + pool.granted_usd == pytest.approx(0.9 + 0.3)  # the pool is not passed again


def test_a_share_below_the_minimum_skips_that_task_and_the_next_ones_split_the_whole_pool():
    pool = FinderPool(0.25, 3)
    assert pool.grant() is None  # 0.083 is under the minimum
    assert pool.grant() == pytest.approx(0.125)
    assert pool.grant() == pytest.approx(0.125)
    assert MIN_TASK_USD == 0.10
