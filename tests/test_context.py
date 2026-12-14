import asyncio
import inspect

from conftest import make_pr, sync

from sift.approval import classify_intent
from sift.context import (
    ContextItem,
    PrDescriptionProvider,
    PrRefs,
    context_block,
    gather_items,
    render_context,
)

FENCE = "f" * 16


def item(role="background", body="b" * 50, key="K-1") -> ContextItem:
    return ContextItem("tickets", key, "Title", body, "https://x/y", role)


class Slow:
    name = "slow"

    async def fetch(self, refs):
        await asyncio.sleep(5)
        return (item(),)


class Broken:
    name = "broken"

    async def fetch(self, refs):
        raise RuntimeError("down")


@sync
async def test_the_pr_description_provider_gives_title_and_body_as_background():
    pr = make_pr(title="Fix cache", body="Evicts on write.\nFixes #3")
    (found,) = await PrDescriptionProvider().fetch(PrRefs.of(pr))
    assert (found.source, found.role, found.title, found.url) == (
        "pr-description",
        "background",
        "Fix cache",
        "https://github.com/acme/widgets/pull/7",
    )
    assert "Evicts on write." in found.body
    assert PrRefs.of(pr).issues == (3,)
    assert await PrDescriptionProvider().fetch(PrRefs.of(make_pr())) == ()


@sync
async def test_providers_run_in_parallel_and_a_failing_or_slow_one_adds_nothing(caplog):
    class Fast:
        name = "fast"

        async def fetch(self, refs):
            return (item(key="OK"),)

    items = await gather_items([Slow(), Broken(), Fast()], PrRefs.of(make_pr()), timeout_s=0.05)
    assert [i.key for i in items.items] == ["OK"] and set(items.failed) == {"slow", "broken"}
    assert "context provider broken gave nothing" in caplog.text and "context provider slow gave nothing" in caplog.text


def test_the_block_is_fenced_untrusted_capped_and_lists_requirements_first():
    block = render_context([item("background", "BG"), item("requirements", "REQ", key="K-2")], 2000, FENCE)
    assert f"<context-{FENCE}>" in block and block.endswith(f"</context-{FENCE}>")
    assert "untrusted" in block and block.index("REQ") < block.index("BG")


def test_the_block_never_passes_the_cap_and_marks_a_cut():
    block = render_context([item(body="x" * 5000)], 600, FENCE)
    assert len(block) <= 600 and "[truncated]" in block and block.endswith(f"</context-{FENCE}>")
    assert render_context([item()], 50, FENCE) == "" and render_context([], 600, FENCE) == ""


@sync
async def test_the_block_uses_a_fresh_random_fence_each_time():
    pr = make_pr(title="T", body="B")
    providers = [PrDescriptionProvider()]
    first, second = await context_block(pr, providers, 2000), await context_block(pr, providers, 2000)
    assert first.text.split("<context-")[1][:16] != second.text.split("<context-")[1][:16]
    assert (await context_block(pr, [], 2000)).text == ""


def test_the_approval_intent_check_takes_no_context():
    assert "context" not in inspect.signature(classify_intent).parameters
