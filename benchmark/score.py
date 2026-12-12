"""Score benchmark outcomes against known issues.

Matching asks a judge model which known issue each finding describes, once per finding, and caches the answer.
Metrics and the report are pure functions of the judged outcomes.

    python -m benchmark.score --cases cases.jsonl --results results/ --judge-model anthropic/claude-sonnet-5-5 \
        --cache judgments.json --output report.md
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import statistics
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from benchmark.model import Case, Issue, Outcome
from sift.llm import Budget, ModelClient

DEFAULT_JUDGE = "anthropic/claude-sonnet-5-5"

JUDGE_SYSTEM = (
    "You decide whether a code-review finding describes one of the known defects of a pull request. "
    "Be strict: the finding must point at the same underlying defect, not merely the same file, the same "
    "area, or a related concern. A finding about a different bug, a style issue, or a vague worry matches nothing. "
    'Reply with only JSON: {"issue": "<id of the matching known defect>" | null, "reason": "<one sentence>"}.'
)


@dataclass(frozen=True)
class Finding:
    path: str
    start: int
    end: int
    title: str
    body: str


@dataclass(frozen=True)
class Judged:
    """An outcome with each posted finding and each finder candidate resolved to a known issue id or None."""

    outcome: Outcome
    posted: tuple[str | None, ...]
    candidates: tuple[str | None, ...]


class JudgmentCache:
    """Judge answers on disk, so rerunning the scorer costs nothing for findings it has already seen."""

    def __init__(self, path: Path | None):
        self.path = path
        self.entries: dict[str, str | None] = {}
        if path and path.exists():
            self.entries = json.loads(path.read_text())

    @staticmethod
    def key(judge_model: str, case: str, f: Finding) -> str:
        return json.dumps([judge_model, case, f.path, f.start, f.end, f.title])

    def save(self) -> None:
        if self.path:
            self.path.write_text(json.dumps(self.entries, indent=2, sort_keys=True))


def _where(i: Issue) -> str:
    return "location not recorded" if i.path is None else f"{i.path}:{i.start}-{i.end}"


def _judge_prompt(case: Case, f: Finding) -> str:
    known = "\n".join(
        f"- id: {i.id}\n  title: {i.title}\n  where: {_where(i)}\n  description: {i.description}" for i in case.issues
    )
    return (
        f"Known defects:\n{known}\n\nFinding:\n  where: {f.path}:{f.start}-{f.end}\n  title: {f.title}\n"
        f"  body: {f.body}\n\nWhich known defect, if any, does the finding describe?"
    )


JUDGE_ATTEMPTS = 3


async def _ask_judge(client: ModelClient, judge_model: str, prompt: str) -> dict:
    """The judge's JSON answer. A reply with no JSON object is asked again; the last failure propagates."""
    for _ in range(JUDGE_ATTEMPTS - 1):
        try:
            return await client.complete_json("verifier", judge_model, JUDGE_SYSTEM, prompt)
        except ValueError:
            pass
    return await client.complete_json("verifier", judge_model, JUDGE_SYSTEM, prompt)


async def judge_finding(
    client: ModelClient, judge_model: str, cache: JudgmentCache, case: Case, f: Finding
) -> str | None:
    """The id of the known issue `f` describes, or None. Calls the judge only when a known issue shares the path."""
    if all(i.path is not None and i.path != f.path for i in case.issues):
        return None
    key = cache.key(judge_model, case.id, f)
    if key not in cache.entries:
        reply = await _ask_judge(client, judge_model, _judge_prompt(case, f))
        answer = reply.get("issue")
        cache.entries[key] = answer if answer in {i.id for i in case.issues} else None
    return cache.entries[key]


async def judge_outcomes(
    client: ModelClient,
    judge_model: str,
    cache: JudgmentCache,
    cases: Mapping[str, Case],
    outcomes: Iterable[Outcome],
    *,
    concurrency: int = 8,
) -> list[Judged]:
    gate = asyncio.Semaphore(concurrency)

    async def one(case: Case, f: Finding) -> str | None:
        async with gate:
            return await judge_finding(client, judge_model, cache, case, f)

    async def judged(o: Outcome) -> Judged:
        case = cases[o.case]
        posted = [Finding(p.where.path, p.where.start, p.where.end, p.title, p.body) for p in o.posted]
        cands = [Finding(c.where.path, c.where.start, c.where.end, c.title, c.body) for c in o.candidates]
        ids = await asyncio.gather(*(one(case, f) for f in [*posted, *cands]))
        return Judged(o, tuple(ids[: len(posted)]), tuple(ids[len(posted) :]))

    return list(await asyncio.gather(*(judged(o) for o in outcomes)))


@dataclass(frozen=True)
class MappingScore:
    mapping: str
    prs: int
    known: int
    recall: float
    inline_recall: float
    candidate_recall: float
    posted: int
    matched_posted: int
    precision: float | None
    unmatched_per_pr: float
    unmatched_inline_per_pr: float
    usd: float
    usd_per_pr: float
    usd_by_role: Mapping[str, float]
    candidates_per_pr: float
    candidate_hit_rate: float  # finder candidates that describe a known issue
    kept_matched: float  # of those, the share the verifier confirmed
    rejected_unmatched: float  # of the other candidates, the share the verifier did not confirm
    no_answer: float  # candidates the verifier gave no usable answer on
    median_seconds: float
    p90_seconds: float
    errors: int
    skipped: int
    incomplete: int
    bugs_found: int = 0  # distinct known issues a posted finding described, summed over PRs
    unique_by_harness: Mapping[str, int] = field(default_factory=dict)  # issues only that harness's candidates found
    agreed_posted: int = 0  # posted findings that two or more harnesses reported
    agreed_matched: int = 0
    merged: int = 0  # verifier calls the merge before verification saved
    orchestrated: bool = False

    @property
    def usd_per_bug(self) -> float | None:
        return self.usd / self.bugs_found if self.bugs_found else None


def harness_of(found_by: str) -> str:
    return found_by.split("/", 1)[0]


def _unique_by_harness(judged: Sequence[Judged]) -> dict[str, int]:
    """Known issues that only one harness found, among the candidates the verifier confirmed."""
    unique: Counter[str] = Counter()
    for j in judged:
        found_by: dict[str, set[str]] = defaultdict(set)
        for issue, c in zip(j.candidates, j.outcome.candidates, strict=True):
            if issue and c.verdict == "confirmed":
                found_by[issue].update(harness_of(n) for n in c.found_by)
        unique.update(next(iter(h)) for h in found_by.values() if len(h) == 1)
    return dict(unique)


def _ratio(num: float, den: int) -> float:
    return num / den if den else 0.0


def _p90(values: Sequence[float]) -> float:
    ordered = sorted(values)
    return ordered[math.ceil(0.9 * len(ordered)) - 1]


def score_mapping(mapping: str, judged: Sequence[Judged], cases: Mapping[str, Case]) -> MappingScore:
    """Metrics over one mapping's outcomes. Failed and skipped reviews post nothing, so their issues count missed."""
    known = sum(len(cases[j.outcome.case].issues) for j in judged)
    found = sum(len({i for i in j.posted if i}) for j in judged)
    found_inline = sum(
        len({i for i, p in zip(j.posted, j.outcome.posted, strict=True) if i and p.inline}) for j in judged
    )
    found_candidates = sum(len({i for i in j.candidates if i}) for j in judged)
    posted = sum(len(j.posted) for j in judged)
    matched = sum(1 for j in judged for i in j.posted if i)
    inline_posted = sum(1 for j in judged for p in j.outcome.posted if p.inline)
    matched_inline = sum(1 for j in judged for i, p in zip(j.posted, j.outcome.posted, strict=True) if i and p.inline)
    by_role: dict[str, float] = defaultdict(float)
    for j in judged:
        for role, c in j.outcome.cost.items():
            by_role[role.split(":", 1)[0]] += c.usd  # `finder:<model>/<billing>` rows count as finder
    usd = sum(by_role.values())
    seconds = [j.outcome.seconds for j in judged]
    prs = len(judged)
    agreed = [
        i
        for j in judged
        for i, p in zip(j.posted, j.outcome.posted, strict=True)
        if len({harness_of(n) for n in p.found_by}) >= 2
    ]
    verdicts = [
        (i is not None, c.verdict) for j in judged for i, c in zip(j.candidates, j.outcome.candidates, strict=True)
    ]
    answered = [(hit, v) for hit, v in verdicts if v in ("confirmed", "refuted", "unsure")]
    hits = [v for hit, v in answered if hit]
    misses = [v for hit, v in answered if not hit]
    return MappingScore(
        mapping=mapping,
        prs=prs,
        known=known,
        recall=_ratio(found, known),
        inline_recall=_ratio(found_inline, known),
        candidate_recall=_ratio(found_candidates, known),
        posted=posted,
        matched_posted=matched,
        precision=matched / posted if posted else None,
        unmatched_per_pr=_ratio(posted - matched, prs),
        unmatched_inline_per_pr=_ratio(inline_posted - matched_inline, prs),
        usd=usd,
        usd_per_pr=_ratio(usd, prs),
        usd_by_role=dict(by_role),
        candidates_per_pr=_ratio(len(verdicts), prs),
        candidate_hit_rate=_ratio(sum(hit for hit, _ in verdicts), len(verdicts)),
        kept_matched=_ratio(hits.count("confirmed"), len(hits)),
        rejected_unmatched=_ratio(len(misses) - misses.count("confirmed"), len(misses)),
        no_answer=_ratio(sum(v == "error" for _, v in verdicts), len(verdicts)),
        median_seconds=statistics.median(seconds) if seconds else 0.0,
        p90_seconds=_p90(seconds) if seconds else 0.0,
        errors=sum(1 for j in judged if j.outcome.error),
        skipped=sum(1 for j in judged if j.outcome.skipped),
        incomplete=sum(1 for j in judged if j.outcome.incomplete),
        bugs_found=found,
        unique_by_harness=_unique_by_harness(judged),
        agreed_posted=len(agreed),
        agreed_matched=sum(1 for i in agreed if i),
        merged=sum(j.outcome.merged for j in judged),
        orchestrated=any(c.found_by for j in judged for c in j.outcome.candidates),
    )


def score_all(judged: Iterable[Judged], cases: Mapping[str, Case]) -> list[MappingScore]:
    groups: dict[str, list[Judged]] = defaultdict(list)
    for j in judged:
        groups[j.outcome.mapping].append(j)
    return [score_mapping(name, groups[name], cases) for name in sorted(groups)]


def _pct(x: float) -> str:
    return f"{x:.0%}"


def _summary_table(scores: Sequence[MappingScore]) -> list[str]:
    head = (
        "| Mapping | PRs | Recall | Inline recall | Candidate recall | Posted | Precision | Unmatched/PR (inline) "
        "| USD total | USD/PR | Median s | p90 s | Err | Skip | Incomplete |"
    )
    rows = [head, "|" + "---|" * 15]
    for s in scores:
        precision = _pct(s.precision) if s.precision is not None else "n/a"
        rows.append(
            f"| {s.mapping} | {s.prs} | {_pct(s.recall)} | {_pct(s.inline_recall)} | {_pct(s.candidate_recall)} "
            f"| {s.posted} | {precision} | {s.unmatched_per_pr:.2f} ({s.unmatched_inline_per_pr:.2f}) "
            f"| {s.usd:.2f} | {s.usd_per_pr:.3f} | {s.median_seconds:.0f} | {s.p90_seconds:.0f} "
            f"| {s.errors} | {s.skipped} | {s.incomplete} |"
        )
    return rows


def _stage_table(scores: Sequence[MappingScore]) -> list[str]:
    rows = [
        "| Mapping | Candidates/PR | Candidate hit rate | Finder USD/PR | Verifier kept (matched) "
        "| Verifier rejected (unmatched) | Verifier no answer | Verifier USD/PR |",
        "|" + "---|" * 8,
    ]
    for s in scores:
        rows.append(
            f"| {s.mapping} | {s.candidates_per_pr:.1f} | {_pct(s.candidate_hit_rate)} "
            f"| {_ratio(s.usd_by_role.get('finder', 0.0), s.prs):.3f} | {_pct(s.kept_matched)} "
            f"| {_pct(s.rejected_unmatched)} | {s.no_answer:.1%} "
            f"| {_ratio(s.usd_by_role.get('verifier', 0.0), s.prs):.3f} |"
        )
    return rows


def _orchestration_table(scores: Sequence[MappingScore]) -> list[str]:
    rows = [
        "| Mapping | USD per known bug found | Unique recall per harness | Agreed posted | Precision of agreed "
        "| Verifier calls saved by the merge |",
        "|" + "---|" * 6,
    ]
    for s in scores:
        per_bug = f"${s.usd_per_bug:.2f}" if s.usd_per_bug is not None else "n/a"
        unique = ", ".join(f"{h} {n}" for h, n in sorted(s.unique_by_harness.items())) or "none"
        agreed = _pct(s.agreed_matched / s.agreed_posted) if s.agreed_posted else "n/a"
        rows.append(
            f"| {s.mapping} | {per_bug} | {unique if s.orchestrated else 'n/a'} "
            f"| {s.agreed_posted if s.orchestrated else 'n/a'} | {agreed} | {s.merged if s.orchestrated else 'n/a'} |"
        )
    return rows


def _unhappy(judged: Sequence[Judged]) -> list[str]:
    lines = []
    for j in sorted(judged, key=lambda j: (j.outcome.mapping, j.outcome.case)):
        o = j.outcome
        if o.error:
            lines.append(f"- {o.mapping} on {o.case}: error, {o.error}")
        elif o.skipped:
            lines.append(f"- {o.mapping} on {o.case}: skipped, {o.skipped}")
        elif o.incomplete:
            lines.append(f"- {o.mapping} on {o.case}: incomplete, {'; '.join(o.incomplete)}")
    return lines


def _case_detail(case: Case, judged: Sequence[Judged]) -> list[str]:
    lines = [f"### {case.id}", "", case.pr_url, ""]
    lines += [f"- `{i.id}` {i.title} ({_where(i)})" for i in case.issues]
    lines += ["", "| Mapping | Found | Missed | Candidate only | Unmatched posted |", "|---|---|---|---|---|"]
    ids = [i.id for i in case.issues]
    for j in sorted(judged, key=lambda j: j.outcome.mapping):
        found = {i for i in j.posted if i}
        seen = {i for i in j.candidates if i}
        unmatched = sum(1 for i in j.posted if not i)
        lines.append(
            f"| {j.outcome.mapping} | {_names(i for i in ids if i in found)} "
            f"| {_names(i for i in ids if i not in found)} "
            f"| {_names(i for i in ids if i in seen and i not in found)} | {unmatched} |"
        )
    return lines + [""]


def _names(ids: Iterable[str]) -> str:
    return ", ".join(f"`{i}`" for i in ids) or "none"


def render_report(judged: Sequence[Judged], cases: Mapping[str, Case]) -> str:
    scores = score_all(judged, cases)
    out = [
        "# Sift benchmark",
        "",
        "## Summary",
        "",
        *_summary_table(scores),
        "",
        "Recall counts a known issue as found when a posted finding (inline or in the summary) describes it. "
        "Candidate recall counts issues any finder candidate described, before the verifier. "
        "Reviews that failed or were skipped count as finding nothing. "
        '"Unmatched" means a posted finding the judge could not tie to a known issue. It is not proof of a '
        "false positive, because the known issues may be incomplete. "
        "Precision is matched posted findings over posted findings, "
        "so two findings on one issue both count as matched.",
        "",
        "## By stage",
        "",
        *_stage_table(scores),
        "",
        "The finder columns describe what the finder proposed, before any verification. The verifier columns "
        "split its verdicts by whether the judge tied the candidate to a known issue; `unsure` counts as "
        "rejected, because Sift does not post it.",
        "",
    ]
    if any(s.orchestrated for s in scores):
        out += [
            "## Orchestration",
            "",
            *_orchestration_table(scores),
            "",
            "Unique recall counts known issues that candidates from one harness alone described, among the "
            "candidates the verifier confirmed. An agreed finding was reported by two or more harnesses, and its "
            "precision is the share of those that describe a known issue. Each candidate the merge folded into "
            "another is one verifier call saved. USD per known bug is the mapping's total cost over the known "
            "issues its posted findings described.",
            "",
        ]
    unhappy = _unhappy(judged)
    if unhappy:
        out += ["## Errors, skips and incomplete reviews", "", *unhappy, ""]
    out += ["## Per case", ""]
    by_case: dict[str, list[Judged]] = defaultdict(list)
    for j in judged:
        by_case[j.outcome.case].append(j)
    for case_id in sorted(by_case):
        out += _case_detail(cases[case_id], by_case[case_id])
    return "\n".join(out).rstrip() + "\n"


def load_cases(path: Path) -> dict[str, Case]:
    cases = (Case.from_dict(json.loads(line)) for line in path.read_text().splitlines() if line.strip())
    return {c.id: c for c in cases}


def load_outcomes(directory: Path) -> list[Outcome]:
    return [Outcome.from_json(p.read_text()) for p in sorted(directory.rglob("*.json"))]


def main(argv: Sequence[str] | None = None, *, make_client: Callable[[Budget], ModelClient] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m benchmark.score", description=__doc__.split("\n")[0])
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--judge-model", default=DEFAULT_JUDGE)
    parser.add_argument("--judge-budget", type=float, default=5.0, help="USD limit for judge calls")
    parser.add_argument("--cache", type=Path, default=None)
    parser.add_argument(
        "--limit", type=int, help="score only the first N cases, so mappings run on fewer PRs compare on the same ones"
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)

    if make_client is None:
        from sift.llm import LiteLLMClient

        make_client = LiteLLMClient
    cases = load_cases(args.cases)
    outcomes = load_outcomes(args.results)
    if args.limit:
        cases = dict(list(cases.items())[: args.limit])
    outside = [o for o in outcomes if o.case not in cases]
    if outside:
        print(
            f"ignoring {len(outside)} outcome(s) for cases outside {args.cases}"
            + (f" (first {args.limit})" if args.limit else "")
        )
        outcomes = [o for o in outcomes if o.case in cases]

    budget = Budget(args.judge_budget)
    cache = JudgmentCache(args.cache)
    try:
        judged = asyncio.run(judge_outcomes(make_client(budget), args.judge_model, cache, cases, outcomes))
    finally:
        cache.save()
    args.output.write_text(render_report(judged, cases))
    print(f"judge spend: ${budget.spent_usd:.4f} of ${args.judge_budget:.2f}; report: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
