"""Model calls for Sift's own stages (verify and intent) through LiteLLM, with a per-review budget.

Any LiteLLM model id works (`anthropic/...`, `gemini/...`, `openai/...`). LiteLLM reads
provider keys from the usual env vars such as ANTHROPIC_API_KEY and GEMINI_API_KEY.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Protocol

log = logging.getLogger("sift")


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class Budget:
    limit_usd: float
    spent_usd: float = 0.0

    @property
    def exhausted(self) -> bool:
        return self.spent_usd >= self.limit_usd

    def check(self) -> None:
        if self.exhausted:
            raise BudgetExceeded(f"the review budget of ${self.limit_usd:.2f} is used up")

    def charge(self, usd: float) -> None:
        self.spent_usd += usd


class ModelClient(Protocol):
    async def complete_json(self, model: str, system: str, user: str) -> dict: ...


_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def extract_json(text: str) -> dict:
    """Pull a JSON object out of a model reply: bare, fenced, or with prose around it."""
    text = (text or "").strip()
    candidates = [text, *(m.group(1).strip() for m in _FENCE.finditer(text))]
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        candidates.append(text[start:end + 1])
    for candidate in candidates:
        try:
            value = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    raise ValueError("the model reply had no JSON object")


def finder_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """Price PR-Agent's token usage, which its JSON reports without a cost."""
    import litellm

    try:
        prompt, completion = litellm.cost_per_token(
            model=model, prompt_tokens=prompt_tokens, completion_tokens=completion_tokens)
        return float(prompt + completion)
    except Exception:
        log.warning("no price known for %s; the finder cost is not counted", model)
        return 0.0


class LiteLLMClient:
    def __init__(self, budget: Budget, *, timeout: float = 90.0, max_tokens: int = 1024):
        self.budget = budget
        self.timeout = timeout
        self.max_tokens = max_tokens

    async def complete_json(self, model: str, system: str, user: str) -> dict:
        import litellm

        self.budget.check()
        response = await litellm.acompletion(
            model=model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature=0,
            drop_params=True,
            max_tokens=self.max_tokens,
            timeout=self.timeout,
        )
        try:
            self.budget.charge(float(litellm.completion_cost(completion_response=response) or 0.0))
        except Exception:
            log.warning("no price known for %s; this call is not counted against the budget", model)
        return extract_json(response.choices[0].message.content or "")
