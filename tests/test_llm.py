from __future__ import annotations

from types import SimpleNamespace

import pytest
from conftest import sync

from sift.llm import Budget, BudgetExceeded, LiteLLMClient
from sift.usage import RoleUsage


def test_a_new_budget_has_spent_nothing_and_has_an_empty_ledger():
    budget = Budget(1.0)
    assert budget.spent_usd == 0 and budget.usage == {} and not budget.exhausted


def test_charges_add_up_per_role_and_keep_the_model_and_call_count():
    budget = Budget(10.0)
    budget.charge("verifier", "v/m", usd=0.25, prompt_tokens=100, completion_tokens=10)
    budget.charge("verifier", "v/m", usd=0.5, prompt_tokens=50, completion_tokens=5)
    budget.charge("finder", "f/m", usd=1.0, prompt_tokens=900, completion_tokens=90, calls=3)
    assert budget.usage == {
        "verifier": RoleUsage("v/m", 2, 150, 15, 0.75),
        "finder": RoleUsage("f/m", 3, 900, 90, 1.0),
    }
    assert budget.spent_usd == 1.75


def test_the_limit_reads_the_same_ledger_the_record_does():
    budget = Budget(1.0)
    budget.charge("finder", "f/m", usd=0.6)
    budget.check()
    budget.charge("summarizer", "s/m", usd=0.4)
    assert budget.exhausted
    with pytest.raises(BudgetExceeded):
        budget.check()


def test_the_usage_view_is_a_copy_so_callers_cannot_edit_the_ledger():
    budget = Budget(1.0)
    budget.charge("finder", "f/m", usd=0.1)
    budget.usage["verifier"] = RoleUsage("x", 1, 1, 1, 9.0)
    assert set(budget.usage) == {"finder"} and budget.spent_usd == 0.1


TOKENS = SimpleNamespace(prompt_tokens=120, completion_tokens=30)


def fake_litellm(monkeypatch, *, reply='{"ok": true}', usage=TOKENS, cost: float | Exception = 0.002):
    import litellm

    async def acompletion(**kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=reply))], usage=usage)

    def completion_cost(**kwargs):
        if isinstance(cost, Exception):
            raise cost
        return cost

    monkeypatch.setattr(litellm, "acompletion", acompletion)
    monkeypatch.setattr(litellm, "completion_cost", completion_cost)


@sync
async def test_the_client_bills_each_call_to_the_role_it_names(monkeypatch):
    fake_litellm(monkeypatch)
    budget = Budget(1.0)
    client = LiteLLMClient(budget)
    assert await client.complete_json("verifier", "v/m", "sys", "user") == {"ok": True}
    await client.complete_json("summarizer", "s/m", "sys", "user")
    assert budget.usage == {
        "verifier": RoleUsage("v/m", 1, 120, 30, 0.002),
        "summarizer": RoleUsage("s/m", 1, 120, 30, 0.002),
    }


@sync
async def test_a_call_with_no_known_price_still_counts_its_tokens_at_zero_cost(monkeypatch):
    fake_litellm(monkeypatch, cost=ValueError("unknown model"))
    budget = Budget(1.0)
    await LiteLLMClient(budget).complete_json("verifier", "odd/model", "sys", "user")
    assert budget.usage == {"verifier": RoleUsage("odd/model", 1, 120, 30, 0.0)}


@sync
async def test_a_reply_without_usage_is_billed_zero_tokens(monkeypatch):
    fake_litellm(monkeypatch, usage=None)
    budget = Budget(1.0)
    await LiteLLMClient(budget).complete_json("verifier", "v/m", "sys", "user")
    assert budget.usage["verifier"].prompt_tokens == 0 and budget.usage["verifier"].calls == 1


@sync
async def test_an_exhausted_budget_stops_the_call_before_it_is_made(monkeypatch):
    fake_litellm(monkeypatch)
    budget = Budget(0.001)
    budget.charge("finder", "f/m", usd=0.01)
    with pytest.raises(BudgetExceeded):
        await LiteLLMClient(budget).complete_json("verifier", "v/m", "sys", "user")
    assert "verifier" not in budget.usage


def test_only_api_rows_count_against_the_limit_and_mixed_rows_keep_their_own_lines():
    budget = Budget(1.0)
    budget.charge("finder", "f/m", usd=500.0, prompt_tokens=10, billing="subscription")
    budget.charge("finder", "f/m", usd=0.25, prompt_tokens=10)
    budget.charge("verifier", "v/m", usd=0.0)
    budget.check()
    assert not budget.exhausted and budget.spent_usd == 0.25
    assert set(budget.usage) == {"finder:f/m/subscription", "finder:f/m/api", "verifier"}
    assert budget.usage["finder:f/m/subscription"].billing == "subscription"
