"""Estimate what a review will cost before any model runs, from the patches the finder will read.

Sift only learns the finder's real token count after PR-Agent exits, too late for the budget to stop it.
So `run` compares this estimate with the budget first and does not start the finder when it is over.

The prompt size per patch character and hunk is fitted to 22 finder runs on Sift's own PRs with Claude
Sonnet 5.5 (the 46-file PR 14 within 2%). How each provider's tokenizer and models differ from that comes
from 442 benchmark reviews across 12 finder and verifier pairs: there the estimate's median is 1.03 times the
real cost, and 80% of reviews fall between 0.7 and 1.9 times. The constants are a guess for other
repositories, for models these runs did not cover, and for the plain-English calls, which they did not include.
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
VERIFIER_CALLS_PER_PASS = 2  # median 1.5 in the benchmark
VERIFIER_PROMPT_TOKENS = 2000
EXPLAIN_PROMPT_TOKENS = 700  # the plain-English instructions and up to 2,000 characters of PR context
EXPLAIN_COMPLETION_TOKENS = 150  # the three plain-English sentences
SUMMARY_PROMPT_TOKENS = 8000  # the PR description and up to 20,000 characters of diff
SUMMARY_COMPLETION_TOKENS = 300


@dataclass(frozen=True)
class TokenProfile:
    """How one provider's models spend tokens, as medians from the benchmark.

    `prompt_scale` is the provider's tokens per character against Claude's, which the prompt constants above
    count in. OpenAI and Gemini tokenizers need about a third and a quarter fewer. The completions vary by model
    more than by provider: among OpenAI finders, Astra writes about 330 tokens a pass and Luna about 1,000.
    """

    prompt_scale: float
    finder_completion_per_pass: int
    verifier_completion_per_call: int


PROFILES = {
    "anthropic": TokenProfile(1.0, 1200, 500),
    "openai": TokenProfile(0.64, 450, 120),
    "gemini": TokenProfile(0.75, 4400, 700),  # Flash spends its thinking tokens here
}
DEFAULT_PROFILE = PROFILES["anthropic"]  # Claude's tokenizer counts the most tokens of the three


def profile(model: str) -> TokenProfile:
    """The profile of a LiteLLM model id's provider, such as `openai` in `openai/gpt-6.3-astra`."""
    return PROFILES.get(model.split("/", 1)[0], DEFAULT_PROFILE)


Price = Callable[[str, int, int], float | None]
"""USD for (model, prompt tokens, completion tokens), or None when the model's price is unknown."""


@dataclass(frozen=True)
class Estimate:
    """`unpriced` names the models with no known price. Their part counts as $0, so the review was not checked."""

    finder_usd: float
    verifier_usd: float
    summarizer_usd: float = 0.0
    unpriced: tuple[str, ...] = ()

    @property
    def usd(self) -> float:
        return self.finder_usd + self.verifier_usd + self.summarizer_usd


def _patch_size(file: ChangedFile) -> tuple[int, int]:
    """Characters and hunks of one file's patch."""
    if file.patch is None:
        return (file.additions + file.deletions) * CHARS_PER_CHANGED_LINE, 1
    return len(file.patch), max(1, sum(line.startswith("@@") for line in file.patch.splitlines()))


def estimate(files: Sequence[ChangedFile], config: SiftConfig, price: Price) -> Estimate:
    """What reviewing `files` should cost: every finder pass reads all of them, then a few verifier calls, then
    the PR summary when it is on."""
    passes = len(plan_tasks(config, ""))
    sizes = [_patch_size(f) for f in files]
    per_pass = (
        PASS_OVERHEAD_TOKENS
        + len(config.guidance) / CHARS_PER_TOKEN
        + TOKENS_PER_PATCH_CHAR * sum(chars for chars, _ in sizes)
        + TOKENS_PER_HUNK * sum(hunks for _, hunks in sizes)
    )
    finder_profile, verifier_profile = profile(config.roles.finder), profile(config.roles.verifier)
    finder = price(
        config.roles.finder,
        round(passes * per_pass * finder_profile.prompt_scale),
        passes * finder_profile.finder_completion_per_pass,
    )
    calls = passes * VERIFIER_CALLS_PER_PASS
    explain_in, explain_out = (EXPLAIN_PROMPT_TOKENS, EXPLAIN_COMPLETION_TOKENS) if config.explain.findings else (0, 0)
    verifier = price(
        config.roles.verifier,
        round(calls * (VERIFIER_PROMPT_TOKENS + explain_in) * verifier_profile.prompt_scale),
        calls * (verifier_profile.verifier_completion_per_call + explain_out),
    )
    priced = [(config.roles.finder, finder), (config.roles.verifier, verifier)]
    summarizer: float | None = 0.0
    if config.explain.summary:
        summary_in = round(SUMMARY_PROMPT_TOKENS * profile(config.roles.summarizer).prompt_scale)
        summarizer = price(config.roles.summarizer, summary_in, SUMMARY_COMPLETION_TOKENS)
        priced.append((config.roles.summarizer, summarizer))
    unpriced = tuple(dict.fromkeys(m for m, usd in priced if usd is None))
    return Estimate(finder or 0.0, verifier or 0.0, summarizer or 0.0, unpriced)
