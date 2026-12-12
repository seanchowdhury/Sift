import pytest
from conftest import make_candidate, sync
from fakes import FakeModel, fixed, out_of_budget

from sift.domain import Category, Confirmed, Rejected, Severity
from sift.verify import parse_verdict, quote_in_file, verify_all

FILE = "\n".join(
    [
        "import db",
        "",
        "def lookup(uid):",
        '    query = f"select * from t where id={uid}"',
        "    cursor.execute(query)",
        "    return cursor.fetchall()",
    ]
)

GOOD = {
    "verdict": "confirmed",
    "severity": "major",
    "category": "security",
    "confidence": 0.8,
    "evidence": "cursor.execute(query)",
    "reason": "user input reaches the query",
}


def test_confirmed_with_a_real_quote_is_confirmed():
    verdict = parse_verdict(GOOD, FILE)
    assert verdict == Confirmed(
        Severity.MAJOR, Category.SECURITY, 0.8, "cursor.execute(query)", "user input reaches the query"
    )


def test_fabricated_evidence_quote_becomes_rejected():
    verdict = parse_verdict({**GOOD, "evidence": "cursor.executemany(query, rows)"}, FILE)
    assert isinstance(verdict, Rejected) and verdict.kind == "unsure"


def test_quote_survives_whitespace_and_line_number_prefix():
    assert quote_in_file("  5 |     cursor.execute(query)", FILE)
    assert quote_in_file("def   lookup(uid):", FILE)
    assert not quote_in_file("", FILE)
    assert not quote_in_file("}", FILE)


@pytest.mark.parametrize(
    "answer, kind",
    [
        ({**GOOD, "verdict": "refuted"}, "refuted"),
        ({**GOOD, "verdict": "unsure"}, "unsure"),
        ({**GOOD, "verdict": "maybe"}, "unsure"),
        ({"reason": "no verdict"}, "unsure"),
        ({**GOOD, "severity": "catastrophic"}, "error"),
        ({**GOOD, "category": "vibes"}, "error"),
        ({k: v for k, v in GOOD.items() if k != "evidence"}, "unsure"),
    ],
)
def test_everything_but_a_clean_confirmation_is_rejected(answer, kind):
    verdict = parse_verdict(answer, FILE)
    assert isinstance(verdict, Rejected) and verdict.kind == kind


def test_confidence_is_clamped_and_defaults_when_unreadable():
    assert parse_verdict({**GOOD, "confidence": 7}, FILE).confidence == 1.0
    assert parse_verdict({**GOOD, "confidence": "high"}, FILE).confidence == 0.5


def run_verify(candidates, client, files=None, reviewable=("app/db.py",)):
    files = {"app/db.py": FILE} if files is None else files
    return verify_all(candidates, model="v/m", client=client, read_file=files.get, reviewable=set(reviewable))


@sync
async def test_verify_all_returns_one_result_per_candidate_in_order():
    candidates = [make_candidate(start=5), make_candidate(start=6, title="Other")]
    results = await run_verify(candidates, fixed(GOOD))
    assert [r.candidate for r in results] == candidates
    assert all(isinstance(r.verdict, Confirmed) for r in results)


@sync
async def test_prompt_carries_the_code_window_and_marks_inputs_untrusted():
    model = fixed(GOOD)
    await run_verify([make_candidate(start=5)], model)
    ((name, system, user),) = model.calls
    assert name == "v/m"
    assert "untrusted" in system
    assert "cursor.execute(query)" in user and "5 | " in user


@sync
async def test_candidates_outside_scope_or_the_file_never_reach_the_model():
    model = fixed(GOOD)
    results = await run_verify(
        [make_candidate("other.py"), make_candidate("app/gone.py"), make_candidate(start=99)],
        model,
        reviewable=("app/db.py", "app/gone.py"),
    )
    assert [r.verdict.kind for r in results] == ["out_of_scope", "refuted", "refuted"]
    assert model.calls == []


@sync
async def test_model_failures_reject_instead_of_letting_findings_through():
    boom = await run_verify([make_candidate(start=5)], fixed(RuntimeError("503")))
    assert boom[0].verdict.kind == "error"
    budget = await run_verify([make_candidate(start=5)], out_of_budget())
    assert budget[0].verdict.kind == "budget"


@sync
async def test_unreadable_file_is_an_error_rejection():
    def read(path):
        raise OSError("disk")

    results = await verify_all(
        [make_candidate(start=5)], model="v/m", client=fixed(GOOD), read_file=read, reviewable={"app/db.py"}
    )
    assert results[0].verdict.kind == "error"


@sync
async def test_at_most_four_verifier_calls_run_at_once():
    import asyncio

    running = peak = 0

    class Slow(FakeModel):
        async def complete_json(self, role, model, system, user):
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.01)
            running -= 1
            return GOOD

    await run_verify([make_candidate(start=5, title=str(i)) for i in range(10)], Slow(lambda *_: GOOD))
    assert peak == 4


@sync
async def test_verifier_calls_name_the_verifier_role():
    model = fixed(GOOD)
    await run_verify([make_candidate(start=5)], model)
    assert model.roles == ["verifier"]


@sync
async def test_an_unreadable_related_file_turns_a_missing_quote_into_a_verifier_error():
    from dataclasses import replace

    from sift.domain import Span
    from sift.github import GitHubError

    def read(path):
        if path == "lib.py":
            raise GitHubError(502, "bad gateway")
        return FILE

    candidate = replace(make_candidate(start=5), related=(Span("lib.py", 1, 1),))
    missing = {**GOOD, "evidence": "only in lib.py"}
    for answer, kind in [(missing, "error"), (GOOD, None)]:
        results = await verify_all(
            [candidate], model="v/m", client=fixed(answer), read_file=read, reviewable={"app/db.py"}
        )
        verdict = results[0].verdict
        if kind:
            assert isinstance(verdict, Rejected) and verdict.kind == kind and "lib.py" in verdict.reason
        else:
            assert isinstance(verdict, Confirmed)
