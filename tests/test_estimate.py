from conftest import make_file

from sift.config import parse_config
from sift.domain import ChangedFile
from sift.estimate import estimate

CONFIG = parse_config("roles:\n  finder: acme/finder\n  verifier: acme/verifier\n")


def tokens_price(calls):
    """A price of $1 per million tokens, recording who was priced."""

    def price(model, prompt, completion):
        calls.append((model, prompt, completion))
        return (prompt + completion) / 1_000_000

    return price


def patch(lines: int, hunks: int = 1) -> str:
    body = "\n".join(f"+line_{n} = compute({n})" for n in range(lines))
    return "\n".join(f"@@ -{h},1 +{h},{lines} @@\n{body}" for h in range(hunks))


def cost(files, config=CONFIG):
    return estimate(files, config, tokens_price([])).usd


def test_a_bigger_diff_costs_more():
    assert cost([make_file("a.py", patch(500))]) > cost([make_file("a.py", patch(50))])


def test_more_hunks_cost_more_because_the_finder_reads_context_around_each():
    assert cost([make_file("a.py", patch(10, hunks=20))]) > cost([make_file("a.py", patch(200, hunks=1))])


def test_each_finder_pass_reads_the_whole_diff():
    files = [make_file("a.py", patch(300))]
    quick, deep = (parse_config(f"review:\n  level: {level}\n") for level in ("quick", "deep"))
    finder_usd = [estimate(files, config, tokens_price([])).finder_usd for config in (quick, deep)]
    assert finder_usd[1] > 3 * finder_usd[0]


def test_review_md_is_paid_for_on_every_pass():
    files = [make_file("a.py", patch(10))]
    with_rules = parse_config(None, "## Rule\n\n" + "Explain every rule at length. " * 400)
    assert cost(files, with_rules) > cost(files, parse_config(None))


def test_a_file_without_a_patch_is_sized_from_its_line_counts():
    small = ChangedFile("big.min.js", "modified", 10, 0, None)
    large = ChangedFile("big.min.js", "modified", 10_000, 0, None)
    assert cost([large]) > cost([small])


def test_finder_and_verifier_are_priced_at_their_own_models():
    calls: list[tuple[str, int, int]] = []
    result = estimate([make_file("a.py", patch(100))], CONFIG, tokens_price(calls))
    assert [model for model, *_ in calls] == ["acme/finder", "acme/verifier", CONFIG.roles.summarizer]
    assert result.usd == result.finder_usd + result.verifier_usd + result.summarizer_usd > 0


def test_an_unpriced_model_estimates_nothing_and_is_named():
    result = estimate(
        [make_file("a.py", patch(5000))], CONFIG, lambda model, *_: None if model == "acme/finder" else 0.5
    )
    assert (result.usd, result.unpriced) == (1.0, ("acme/finder",))


def test_the_plain_english_layers_are_priced_only_when_they_are_on():
    files = [make_file("a.py", patch(100))]
    off = parse_config("explain:\n  findings: false\n  summary: false\n")
    assert (
        cost(files, off) < cost(files, parse_config("explain:\n  summary: false\n")) < cost(files, parse_config(None))
    )


def priced_tokens(finder: str, verifier: str) -> list[tuple[str, int, int]]:
    calls: list[tuple[str, int, int]] = []
    config = parse_config(f"roles:\n  finder: {finder}\n  verifier: {verifier}\n  summarizer: {verifier}\n")
    estimate([make_file("a.ts", patch(400))], config, tokens_price(calls))
    return calls


def test_openai_and_gemini_tokenizers_count_fewer_prompt_tokens_than_claude():
    claude, gpt, gemini = (priced_tokens(f"{p}/a", f"{p}/b") for p in ("anthropic", "openai", "gemini"))
    for role in range(3):
        assert claude[role][1] > gemini[role][1] > gpt[role][1]


def test_each_provider_finder_writes_its_own_amount():
    gpt, claude, gemini = (priced_tokens(f"{p}/a", "anthropic/b")[0][2] for p in ("openai", "anthropic", "gemini"))
    assert gpt < claude < gemini


def test_an_unknown_provider_is_estimated_like_claude():
    assert priced_tokens("acme/a", "acme/b") == [
        (m.replace("anthropic", "acme"), i, o) for m, i, o in priced_tokens("anthropic/a", "anthropic/b")
    ]
