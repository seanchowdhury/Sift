from __future__ import annotations

from collections.abc import Callable

from sift.llm import Budget, BudgetExceeded
from sift.usage import Role


class FakeModel:
    """A model client that answers from a function of (model, system, user), and records calls.

    With a `budget`, each call is billed to it the way the real client would: `tokens` and `usd` per call.
    """

    def __init__(
        self,
        answer: Callable[[str, str, str], dict | Exception],
        *,
        budget: Budget | None = None,
        tokens: tuple[int, int] = (0, 0),
        usd: float = 0.0,
    ):
        self.answer = answer
        self.budget = budget
        self.tokens = tokens
        self.usd = usd
        self.calls: list[tuple[str, str, str]] = []
        self.roles: list[Role] = []

    async def complete_json(self, role: Role, model: str, system: str, user: str) -> dict:
        self.calls.append((model, system, user))
        self.roles.append(role)
        if self.budget:
            self.budget.charge(
                role, model, usd=self.usd, prompt_tokens=self.tokens[0], completion_tokens=self.tokens[1]
            )
        result = self.answer(model, system, user)
        if isinstance(result, Exception):
            raise result
        return result


def fixed(answer: dict | Exception) -> FakeModel:
    return FakeModel(lambda *_: answer)


def out_of_budget() -> FakeModel:
    return fixed(BudgetExceeded("the review budget is used up"))
