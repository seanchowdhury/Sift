from __future__ import annotations

from collections.abc import Callable

from sift.llm import BudgetExceeded


class FakeModel:
    """A model client that answers from a function of (model, system, user), and records calls."""

    def __init__(self, answer: Callable[[str, str, str], dict | Exception]):
        self.answer = answer
        self.calls: list[tuple[str, str, str]] = []

    async def complete_json(self, model: str, system: str, user: str) -> dict:
        self.calls.append((model, system, user))
        result = self.answer(model, system, user)
        if isinstance(result, Exception):
            raise result
        return result


def fixed(answer: dict | Exception) -> FakeModel:
    return FakeModel(lambda *_: answer)


def out_of_budget() -> FakeModel:
    return fixed(BudgetExceeded("the review budget is used up"))
