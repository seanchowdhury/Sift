"""Estimate what a review will cost before any model runs, from the patches the finder will read.

Sift only learns the finder's real token count after PR-Agent exits, too late for the budget to stop it.
So `run` compares this estimate with the budget first and does not start the finder when it is over.

The constants are fitted to 22 finder runs on Sift's own PRs (PR-Agent 0.51.0, Claude Sonnet 5.5): most
estimates landed within 10% of the real prompt tokens, all within 30%, and the 46-file PR 14 within 2%.
They are a guess for other repositories and models.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from sift.config import SiftConfig
from sift.domain import ChangedFile
from sift.harness import plan_tasks

PASS_OVERHEAD_TOKENS = 3000  # PR-Agent's prompt and Sift's instructions, without REVIEW.md
TOKENS_PER_PATCH_CHAR = 0.41
TOKENS_PER_HUNK = 355  # PR-Agent adds context lines around each hunk
CHARS_PER_TOKEN = 4  # for REVIEW.md, which every pass carries
CHARS_PER_CHANGED_LINE = 40  # for a file GitHub sends without a patch
COMPLETION_TOKENS_PER_PASS = 3000  # 23 to 6400 seen
VERIFIER_CALLS_PER_PASS = 2
VERIFIER_PROMPT_TOKENS = 3000
VERIFIER_COMPLETION_TOKENS = 500

Price = Callable[[str, int, int], float | None]
"""USD for (model, prompt tokens, completion tokens), or None when the model's price is unknown."""


@dataclass(frozen=True)
class Estimate:
    """`unpriced` names the models with no known price. Their part counts as $0, so the review was not checked."""

    finder_usd: float
    verifier_usd: float
    unpriced: tuple[str, ...] = ()

    @property
    def usd(self) -> float:
        return self.finder_usd + self.verifier_usd


def _patch_size(file: ChangedFile) -> tuple[int, int]:
    """Characters and hunks of one file's patch."""
    if file.patch is None:
        return (file.additions + file.deletions) * CHARS_PER_CHANGED_LINE, 1
    return len(file.patch), max(1, sum(line.startswith("@@") for line in file.patch.splitlines()))


def estimate(files: Sequence[ChangedFile], config: SiftConfig, price: Price) -> Estimate:
    """What reviewing `files` should cost: every finder pass reads all of them, then a few verifier calls."""
    passes = len(plan_tasks(config, ""))
    sizes = [_patch_size(f) for f in files]
    per_pass = (
        PASS_OVERHEAD_TOKENS
        + len(config.guidance) / CHARS_PER_TOKEN
        + TOKENS_PER_PATCH_CHAR * sum(chars for chars, _ in sizes)
        + TOKENS_PER_HUNK * sum(hunks for _, hunks in sizes)
    )
    finder = price(config.roles.finder, round(passes * per_pass), passes * COMPLETION_TOKENS_PER_PASS)
    calls = passes * VERIFIER_CALLS_PER_PASS
    verifier = price(config.roles.verifier, calls * VERIFIER_PROMPT_TOKENS, calls * VERIFIER_COMPLETION_TOKENS)
    unpriced = tuple(
        dict.fromkeys(m for m, usd in ((config.roles.finder, finder), (config.roles.verifier, verifier)) if usd is None)
    )
    return Estimate(finder or 0.0, verifier or 0.0, unpriced)
