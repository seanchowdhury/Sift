from dataclasses import replace

from conftest import make_candidate, sync
from fakes import fixed

from sift.domain import Confirmed, Rejected, Span
from sift.merge import merge_candidates
from sift.triage import same_cause
from sift.verify import build_prompt, parse_verdict, verify_all

A, B = "pr-agent/logic", "claude-code/logic+security"
BODY = "The cache entry is written twice without a lock so readers see stale data."
ANSWER = {"verdict": "confirmed", "severity": "major", "category": "logic", "confidence": 0.9, "reason": "r"}


def c(path="a.py", start=10, **kw):
    kw.setdefault("title", "Race on cache")
    kw.setdefault("body", BODY)
    return make_candidate(path, start, **kw)


def test_two_reports_of_one_cause_become_one_that_remembers_both_reviewers_and_spans():
    first = replace(c(start=10, confidence=6), found_by=(A,))
    second = replace(c(start=12, confidence=9, body=BODY.replace("so", ",")), found_by=(B,))

    (merged,) = merge_candidates([first, second])

    assert merged.span == Span("a.py", 12, 12) and merged.finder_confidence == 9
    assert merged.found_by == (B, A) and merged.related == (Span("a.py", 10, 10),)


def test_different_causes_stay_apart_even_on_neighbouring_lines():
    other = c(start=11, title="Off by one", body="The loop bound skips the final element of the batch entirely.")
    assert len(merge_candidates([c(start=10), other])) == 2
    assert len(merge_candidates([c(start=10), c("b.py", 10)])) == 2


def test_merging_is_deterministic_and_leaves_a_lone_candidate_untouched():
    lone = c()
    assert merge_candidates([lone]) == [lone]
    batch = [c(start=10), c(start=11, confidence=3), c("b.py", 5, title="Other", body="Totally different words here")]
    assert merge_candidates(batch) == merge_candidates(list(batch))
    assert merge_candidates([]) == []


def test_the_same_cause_test_is_the_one_triage_uses():
    far = c(start=40)
    assert not same_cause(c(start=10), far)
    assert not same_cause(c(start=10), far, ("do_it()", "do_it( )"))  # evidence alone never joins distant lines
    other = c(start=11, title="x", body="entirely different words")
    assert not same_cause(c(start=10), other)
    assert same_cause(c(start=10), other, ("same line", "same  line"))


def test_the_verifier_prompt_shows_up_to_three_related_windows():
    related = tuple(Span("lib.py", n, n) for n in (2, 3, 4, 5))
    text = "\n".join(f"line {n}" for n in range(1, 30))
    prompt = build_prompt(replace(c(start=5), related=related), text, "", "", [(s, text) for s in related])
    assert prompt.count("Related location of the same finding") == 3
    assert "lib.py:2" in prompt and "lib.py:5" not in prompt
    assert "Related location" not in build_prompt(c(), text, "")


def test_evidence_may_be_quoted_from_a_related_file_but_not_from_nowhere():
    answer = {**ANSWER, "evidence": "return cache.pop(key)"}
    assert isinstance(parse_verdict(answer, "x = 1\n"), Rejected)
    assert isinstance(parse_verdict(answer, "x = 1\n", related_texts=["  return cache.pop(key)\n"]), Confirmed)
    assert isinstance(parse_verdict(answer, "x = 1\n", related_texts=["y = 2\n"]), Rejected)


@sync
async def test_verify_all_reads_related_files_and_accepts_a_quote_from_them():
    candidate = replace(c("a.py", 2), related=(Span("lib.py", 1, 1), Span("gone.py", 1, 1)))
    texts = {"a.py": "x = 1\ny = 2\n", "lib.py": "return cache.pop(key)\n"}
    model = fixed({**ANSWER, "evidence": "return cache.pop(key)"})

    (verified,) = await verify_all([candidate], model="m", client=model, read_file=texts.get, reviewable={"a.py"})

    assert isinstance(verified.verdict, Confirmed)
    assert "lib.py:1" in model.calls[0][2] and "gone.py" not in model.calls[0][2]
