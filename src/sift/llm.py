"""Model calls for Sift's own stages (verify and intent) through LiteLLM, with a per-review budget.

Any LiteLLM model id works (`anthropic/...`, `gemini/...`, `openai/...`). LiteLLM reads
provider keys from the usual env vars: ANTHROPIC_API_KEY, GEMINI_API_KEY and OPENAI_API_KEY.
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Protocol

from sift.usage import Billing, Role, RoleUsage

log = logging.getLogger("sift")


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class Budget:
    """The spend limit and the ledger of one review, so the limit and the run record read the same numbers.

    One row per (role, model, billing). Only `api` rows count against the limit: a subscription has no
    per-call price, so its rows record notional dollars and never stop a call.
    """

    limit_usd: float
    _ledger: dict[tuple[Role, str, Billing], RoleUsage] = field(default_factory=dict, init=False, repr=False)
    _unpriced: set[str] = field(default_factory=set, init=False, repr=False)

    @property
    def unpriced(self) -> tuple[str, ...]:
        """Models charged with no known price. Their calls count as $0, so the limit did not cover them."""
        return tuple(sorted(self._unpriced))

    @property
    def spent_usd(self) -> float:
        return sum(usage.usd for usage in self._ledger.values() if usage.billing == "api")

    @property
    def usage(self) -> Mapping[str, RoleUsage]:
        """The rows keyed by role, or by `role:model/billing` for each row of a role that has several."""
        per_role = Counter(role for role, _, _ in self._ledger)
        return {
            role if per_role[role] == 1 else f"{role}:{model}/{billing}": row
            for (role, model, billing), row in self._ledger.items()
        }

    @property
    def exhausted(self) -> bool:
        return self.spent_usd >= self.limit_usd

    def check(self) -> None:
        if self.exhausted:
            raise BudgetExceeded(f"the review budget of ${self.limit_usd:.2f} is used up")

    def charge(
        self,
        role: Role,
        model: str,
        *,
        usd: float | None,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        calls: int = 1,
        billing: Billing = "api",
    ) -> None:
        """`usd` is None when the model's price is unknown."""
        if usd is None:
            self._unpriced.add(model)
            usd = 0.0
        key = (role, model, billing)
        earlier = self._ledger.get(key) or RoleUsage(model, 0, 0, 0, 0.0, billing)
        self._ledger[key] = replace(
            earlier,
            calls=earlier.calls + calls,
            prompt_tokens=earlier.prompt_tokens + prompt_tokens,
            completion_tokens=earlier.completion_tokens + completion_tokens,
            usd=earlier.usd + usd,
        )


class ModelClient(Protocol):
    async def complete_json(self, role: Role, model: str, system: str, user: str) -> dict: ...


ModelFactory = Callable[[Budget], ModelClient]


_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def extract_json(text: str) -> dict:
    """Pull a JSON object out of a model reply: bare, fenced, or with prose around it."""
    text = (text or "").strip()
    candidates = [text, *(m.group(1).strip() for m in _FENCE.finditer(text))]
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        candidates.append(text[start : end + 1])
    for candidate in candidates:
        try:
            value = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    raise ValueError("the model reply had no JSON object")


def token_price_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float | None:
    """Price a token count, or None when LiteLLM knows no price for the model."""
    import litellm

    try:
        prompt, completion = litellm.cost_per_token(
            model=model, prompt_tokens=prompt_tokens, completion_tokens=completion_tokens
        )
    except Exception as error:
        log.warning("no price known for %s: %s", model, error)
        return None
    return float(prompt + completion)


class LiteLLMClient:
    """`max_tokens` covers the model's thinking as well as its answer. Thinking models such as Gemini 4 used
    all of a 1024-token limit on thinking and returned no answer, so the limit is far above the answer's size.
    Gemini answers 503 when it is overloaded, so a call is retried twice before it counts as failed."""

    def __init__(self, budget: Budget, *, timeout: float = 180.0, max_tokens: int = 8192):
        self.budget = budget
        self.timeout = timeout
        self.max_tokens = max_tokens

    async def complete_json(self, role: Role, model: str, system: str, user: str) -> dict:
        import litellm

        self.budget.check()
        response = await litellm.acompletion(
            model=model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature=0,
            drop_params=True,
            max_tokens=self.max_tokens,
            timeout=self.timeout,
            num_retries=2,
        )
        usd: float | None
        try:
            usd = float(litellm.completion_cost(completion_response=response) or 0.0)
        except Exception as error:
            log.warning("no price known for %s; this call is not counted against the budget: %s", model, error)
            usd = None
        tokens = getattr(response, "usage", None)
        self.budget.charge(
            role,
            model,
            usd=usd,
            prompt_tokens=int(getattr(tokens, "prompt_tokens", 0) or 0),
            completion_tokens=int(getattr(tokens, "completion_tokens", 0) or 0),
        )
        return extract_json(response.choices[0].message.content or "")
