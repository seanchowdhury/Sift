from conftest import make_rejected, make_verified

from sift.config import ReviewConfig
from sift.domain import Category, Severity
from sift.triage import FINGERPRINT_MARKER, fingerprint, fingerprint_marker, triage

REVIEW = ReviewConfig()


def verified(i: int, severity=Severity.MAJOR, **kw):
    kw.setdefault("path", f"app/f{i}.py")
    kw.setdefault("evidence", f"call_{i}()")
    kw.setdefault("title", f"Title number {i}")
    kw.setdefault("body", f"Unique wording {i} alpha{i} beta{i} gamma{i}")
    return make_verified(severity=severity, start=10 * i, **kw)


def test_only_confirmed_findings_survive_and_rejections_are_counted():
    result = triage([verified(1), make_rejected("refuted"), make_rejected("unsure")], REVIEW, set(), set())
    assert len(result.inline) == 1 and result.rejected == 2


def test_inline_is_capped_and_overflow_goes_to_the_summary_best_first():
    items = [verified(i, Severity.MAJOR if i % 2 else Severity.BLOCKER) for i in range(1, 9)]
    result = triage(items, ReviewConfig(max_inline_findings=3), set(), set())
    assert len(result.inline) == 3 and len(result.summary) == 5
    assert all(f.severity is Severity.BLOCKER for f in result.inline[:3])
    scores = [f.score for f in result.summary]
    assert scores == sorted(scores, reverse=True)


def test_findings_below_min_severity_go_to_the_summary_even_under_the_cap():
    result = triage([verified(1, Severity.NIT), verified(2, Severity.MINOR)], REVIEW, set(), set())
    assert [f.severity for f in result.inline] == [Severity.MINOR]
    assert [f.severity for f in result.summary] == [Severity.NIT]


def test_default_off_categories_are_dropped_until_enabled():
    style = verified(1, category=Category.STYLE)
    assert triage([style], REVIEW, set(), set()).inline == ()
    assert triage([style], REVIEW, set(), set()).rejected == 1
    enabled = ReviewConfig(enable=frozenset({Category.STYLE}))
    assert len(triage([style], enabled, set(), set()).inline) == 1


def test_duplicates_with_the_same_evidence_merge_and_record_the_other_lens():
    a = make_verified(start=10, lens="logic", severity=Severity.MINOR, title="Missing check", body="alpha")
    b = make_verified(start=12, lens="security", severity=Severity.MAJOR, title="Injection", body="zzz")
    result = triage([a, b], REVIEW, set(), set())
    (finding,) = result.inline
    assert finding.severity is Severity.MAJOR
    assert finding.candidate.lens == "security" and finding.also_found_by == ("logic",)


def test_similar_text_on_nearby_lines_merges_but_distant_lines_do_not():
    text = dict(title="Unchecked null dereference", body="The returned user may be null and is dereferenced")
    near = triage([make_verified(start=10, evidence="a = 1", **text),
                   make_verified(start=11, evidence="b = 2", **text)], REVIEW, set(), set())
    far = triage([make_verified(start=10, evidence="a = 1", **text),
                  make_verified(start=80, evidence="b = 2", **text)], REVIEW, set(), set())
    assert len(near.inline) == 1 and len(far.inline) == 2


def test_different_files_never_merge():
    same = dict(evidence="x = 1", title="Same", body="same body words here")
    result = triage([make_verified(path="a.py", **same), make_verified(path="b.py", **same)], REVIEW, set(), set())
    assert len(result.inline) == 2


def test_fingerprint_ignores_line_numbers_and_whitespace_but_not_path_or_code():
    assert fingerprint("a.py", "x  =  1") == fingerprint("a.py", "x = 1")
    assert fingerprint("a.py", "x = 1") != fingerprint("b.py", "x = 1")
    assert fingerprint("a.py", "x = 1") != fingerprint("a.py", "x = 2")
    marker = fingerprint_marker(fingerprint("a.py", "x = 1"))
    assert FINGERPRINT_MARKER.findall(marker) == [fingerprint("a.py", "x = 1")]


def test_a_finding_raised_before_is_carried_not_reposted_and_a_moved_line_still_matches():
    first = triage([verified(1, evidence="danger()")], REVIEW, set(), set())
    fp = first.inline[0].fingerprint
    again = triage([make_verified(path="app/f1.py", start=55, evidence="danger()")], REVIEW, {fp}, set())
    assert again.inline == () and again.repeats == 1 and again.carried[0].fingerprint == fp


def test_a_dismissed_finding_is_dropped_for_good_and_not_counted_as_a_repeat():
    fp = triage([verified(1)], REVIEW, set(), set()).inline[0].fingerprint
    result = triage([verified(1)], REVIEW, {fp}, {fp})
    assert result.inline == () and result.dismissed == 1 and result.repeats == 0 and result.survivors == ()


def test_new_findings_still_post_next_to_repeats():
    fp = triage([verified(1)], REVIEW, set(), set()).inline[0].fingerprint
    result = triage([verified(1), verified(2)], REVIEW, {fp}, set())
    assert len(result.inline) == 1 and result.repeats == 1 and len(result.survivors) == 2


def test_a_merged_group_counts_as_a_repeat_if_any_member_was_raised_before():
    text = dict(title="Unchecked null dereference", body="The returned user may be null and is dereferenced")
    weak = make_verified(start=10, severity=Severity.MINOR, evidence="a = 1", **text)
    strong = make_verified(start=11, severity=Severity.BLOCKER, evidence="b = 2", **text)
    weak_fp = triage([weak], REVIEW, set(), set()).inline[0].fingerprint
    result = triage([weak, strong], REVIEW, {weak_fp}, set())
    assert result.inline == () and result.repeats == 1
    assert result.carried[0].severity is Severity.BLOCKER
