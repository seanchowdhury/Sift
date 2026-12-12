"""REVIEW.md: blocking GitHub calls inside async code go through `asyncio.to_thread`.

The GitHub client is synchronous, and Ruff's ASYNC rules cannot tell its methods block. This test walks every
`async def` in Sift and fails on a call that uses `gh` without `asyncio.to_thread` or an `await` around it.
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "sift"


def _is_to_thread(call: ast.Call) -> bool:
    return isinstance(call.func, ast.Attribute) and call.func.attr == "to_thread"


def _uses_gh(call: ast.Call) -> bool:
    func = call.func
    on_gh = isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "gh"
    passes_gh = any(isinstance(a, ast.Name) and a.id == "gh" for a in [*call.args, *(k.value for k in call.keywords)])
    return on_gh or passes_gh


def blocking_calls(tree: ast.AST) -> list[str]:
    found = []

    def walk(node: ast.AST, awaited: bool) -> None:
        if isinstance(node, ast.FunctionDef | ast.Lambda):
            return  # sync code runs where it is called; its callers are checked instead
        if isinstance(node, ast.Call) and _uses_gh(node) and not awaited and not _is_to_thread(node):
            found.append(f"line {node.lineno}: {ast.unparse(node)[:80]}")
        for child in ast.iter_child_nodes(node):
            walk(child, isinstance(node, ast.Await) and child is node.value)

    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef):
            for statement in node.body:
                walk(statement, False)
    return found


def test_async_code_never_calls_github_on_the_event_loop():
    problems = {
        path.name: calls for path in sorted(SRC.glob("*.py")) if (calls := blocking_calls(ast.parse(path.read_text())))
    }
    assert problems == {}


def test_the_scan_catches_a_direct_call_and_allows_wrapped_ones():
    code = """
async def run(gh):
    a = gh.pull_request(1)
    b = helper(gh, 2)
    c = await asyncio.to_thread(gh.pull_request, 1)
    d = await asyncio.to_thread(helper, gh, 2)
    e = await other_async(gh)
    f = lambda: gh.file_text("x")
"""
    assert [c.split(":")[0] for c in blocking_calls(ast.parse(code))] == ["line 3", "line 4"]
