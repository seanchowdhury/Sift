"""The shell of `sift calibrate`: read merged PRs from GitHub, ask the judge model, store what was learned.

`calibration.py` decides what each review comment led to and `learned.py` turns the records into suggestions;
this module does the I/O around them. Everything it writes is under `~/.sift/`:

- `calibration/<owner>/<repo>/<number>.json`: one record per merged PR, replaced when the PR is calibrated again.
- `calibration/history.jsonl`: one line per `sift calibrate` run.
- `calibration/judge-cache.json`: every judge answer, keyed by its prompt, so calibrating again is free.
- `calibration/decisions.jsonl`: the suggestions the reviewer accepted or turned down.
- `learned.md`: the pending suggestions. Only `--apply` moves one into `review.md`.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

from sift import __version__
from sift.calibration import (
    ADDRESSED_SYSTEM,
    CLASSIFY_SYSTEM,
    SAME_ISSUE_SYSTEM,
    SCHEMA_VERSION,
    Comment,
    Hunk,
    Miss,
    PrCalibration,
    Verdict,
    addressed_prompt,
    best_per_finding,
    classify_prompt,
    finding_result,
    fixed_in_reply,
    miss_source,
    other_verdict,
    overlaps,
    parse_addressed,
    parse_classify,
    parse_diff,
    parse_same_issue,
    read_comments,
    recheck_prompt,
    same_issue_prompt,
    sift_verdict,
    totals,
    unexplained,
)
from sift.domain import PullRequestFacts
from sift.github import GitHubError
from sift.learned import (
    LEARN_SYSTEM,
    Suggestion,
    apply_suggestion,
    drop_suggestions,
    items,
    learn_prompt,
    parse_learned,
    parse_suggestions,
    render_learned,
    worth_asking,
)
from sift.llm import Budget, BudgetExceeded, ModelClient
from sift.threads import Fixed, Recheck, Unclear, parse_recheck
from sift.usage import Role

log = logging.getLogger("sift")

DEFAULT_CALIBRATE_USD = 2.0
MAX_CONCURRENCY = 4
MAX_CLASSIFY_FILES = 10  # files of unexplained follow-up changes sent to the judge, per PR


class CalibrationGitHub(Protocol):
    def pull_request(self, number: int) -> PullRequestFacts: ...
    def review_comments(self, number: int) -> list[dict]: ...
    def review_threads(self, number: int) -> list[dict]: ...
    def reviews(self, number: int) -> list[dict]: ...
    def pr_commits(self, number: int) -> list[dict]: ...
    def compare_diff(self, base: str, head: str) -> str | None: ...
    def file_text(self, path: str, ref: str) -> str | None: ...
    def merged_pull_numbers(self, since: datetime) -> list[int]: ...


@dataclass(frozen=True)
class Skipped:
    pr_number: int
    reason: str


@dataclass(frozen=True)
class Paths:
    home: Path  # ~/.sift

    @property
    def root(self) -> Path:
        return self.home / "calibration"

    def record(self, repository: str, number: int) -> Path:
        return self.root / repository / f"{number}.json"

    @property
    def history(self) -> Path:
        return self.root / "history.jsonl"

    @property
    def cache(self) -> Path:
        return self.root / "judge-cache.json"

    @property
    def decisions(self) -> Path:
        return self.root / "decisions.jsonl"

    @property
    def learned(self) -> Path:
        return self.home / "learned.md"

    @property
    def review(self) -> Path:
        return self.home / "review.md"


class CachedModel:
    """A model client that answers a prompt it has seen before from the cache, at no cost."""

    def __init__(self, inner: ModelClient, cache: dict[str, dict]):
        self.inner = inner
        self.cache = cache

    async def complete_json(self, role: Role, model: str, system: str, user: str) -> dict:
        key = hashlib.sha256(json.dumps([model, system, user]).encode()).hexdigest()
        if isinstance(found := self.cache.get(key), dict):
            return found
        answer = await self.inner.complete_json(role, model, system, user)
        self.cache[key] = answer
        return answer


class Judge:
    """The judge model calls of one PR. A call that fails or runs out of budget answers None, which the caller
    turns into an `unclear` outcome or a skipped step."""

    def __init__(self, client: ModelClient, model: str):
        self.client = client
        self.model = model
        self.failures = 0
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENCY)

    async def ask(self, system: str, user: str) -> Mapping | None:
        async with self._semaphore:
            try:
                return await self.client.complete_json("verifier", self.model, system, user)
            except BudgetExceeded as error:
                log.warning("calibration judge skipped: %s", error)
            except Exception as error:
                log.warning("calibration judge call failed: %s", error)
            self.failures += 1
            return None


def _first_reviewed(comments: Sequence[Comment], reviews: Sequence[object], order: Mapping[str, int], author: str):
    commits = [c.commit for c in comments]
    for review in reviews:
        if isinstance(review, Mapping) and isinstance(review.get("commit_id"), str):
            user = review.get("user")
            login = str(user.get("login") or "") if isinstance(user, Mapping) else ""
            if login.lower() != author.lower():
                commits.append(review["commit_id"])
    known = [c for c in commits if c in order]
    return min(known, key=lambda c: order[c]) if known else None


async def _recheck(judge: Judge, gh: CalibrationGitHub, comment: Comment, head: str) -> Recheck:
    text = await asyncio.to_thread(gh.file_text, comment.path, head)
    if text is None:
        return Fixed("the file was removed", "")
    system, user = recheck_prompt(comment, text)
    answer = await judge.ask(system, user)
    return Unclear("the recheck gave no answer") if answer is None else parse_recheck(answer, text)


async def calibrate_pr(
    gh: CalibrationGitHub, judge: Judge, repository: str, number: int, *, now: str, spent: Callable[[], float]
) -> PrCalibration | Skipped:
    """Calibrate one merged PR. Raises GitHubError when GitHub will not give up what the PR needs."""
    before = spent()
    pr = await asyncio.to_thread(gh.pull_request, number)
    if not pr.merged_at:
        return Skipped(number, "it is not merged")
    raw, threads, reviews, commits = await asyncio.gather(
        asyncio.to_thread(gh.review_comments, number),
        asyncio.to_thread(gh.review_threads, number),
        asyncio.to_thread(gh.reviews, number),
        asyncio.to_thread(gh.pr_commits, number),
    )
    comments = read_comments(raw, threads, pr.author)
    if not any(c.source == "sift" for c in comments):
        return Skipped(number, "Sift left no inline findings on it")
    shas = [c["sha"] for c in commits if isinstance(c, Mapping) and isinstance(c.get("sha"), str)]
    order = {sha: n for n, sha in enumerate(shas)}
    first = _first_reviewed(comments, reviews, order, pr.author)
    if first is None:
        return Skipped(number, "the reviewed commits are no longer in the PR, so there is nothing to compare")

    diffs: dict[str, tuple[Hunk, ...] | None] = {}
    for commit in {c.commit for c in comments} | {first}:
        text = "" if commit == pr.head_sha else await asyncio.to_thread(gh.compare_diff, commit, pr.head_sha)
        diffs[commit] = None if text is None else parse_diff(text)

    def where(comment: Comment) -> tuple[list[Hunk], bool, list[Hunk]]:
        hunks = diffs.get(comment.commit)
        if hunks is None:
            return [], True, []  # no diff: a change cannot be ruled out
        in_file = [h for h in hunks if h.path == comment.path]
        return [h for h in in_file if h.touches(comment.line)], bool(in_file), in_file

    sift_logins = frozenset(c.author.lower().removesuffix("[bot]") for c in comments if c.source == "sift")

    async def judge_sift(comment: Comment) -> Verdict:
        touched, changed, _ = where(comment)
        resolver = (comment.resolved_by or "").lower().removesuffix("[bot]")
        due = changed and not (resolver and resolver in sift_logins)
        recheck = await _recheck(judge, gh, comment, pr.head_sha) if due else None
        return sift_verdict(comment, touched, changed, recheck, pr_author=pr.author, sift_logins=sift_logins)

    async def judge_other(comment: Comment) -> Verdict:
        touched, changed, in_file = where(comment)
        replied = fixed_in_reply(comment, raw, pr.author, shas)
        addressed = None
        if not replied and not touched and in_file:
            answer = await judge.ask(ADDRESSED_SYSTEM, addressed_prompt(comment, in_file))
            addressed = None if answer is None else parse_addressed(answer, in_file)
        return other_verdict(comment, touched, changed, replied, addressed)

    sift_comments = [c for c in comments if c.source == "sift"]
    verdicts = await asyncio.gather(*(judge_sift(c) if c.source == "sift" else judge_other(c) for c in comments))
    sift_verdicts = [v for v in verdicts if v.comment.source == "sift"]
    sift_spans = [s for v in sift_verdicts for s in v.spans]

    async def flagged_by_sift(path: str, issue: str, spans: Sequence[tuple[str, int, int]]) -> bool | None:
        """None when the judge gave no answer: such a fix is neither a catch nor a confirmed miss."""
        if any(overlaps(a, b) for a in spans for b in sift_spans):
            return True
        same_file = [c for c in sift_comments if c.path == path]
        if not same_file:
            return False
        answer = await judge.ask(SAME_ISSUE_SYSTEM, same_issue_prompt(issue, path, same_file))
        return None if answer is None else parse_same_issue(answer, same_file) is not None

    notes: list[str] = []
    misses: list[Miss] = []
    others_acted = [v for v in verdicts if v.comment.source != "sift" and v.outcome == "acted"]
    caught = await asyncio.gather(*(flagged_by_sift(v.comment.path, v.comment.text, v.spans) for v in others_acted))
    misses += [
        Miss(miss_source(v.comment), v.comment.path, v.comment.line, v.comment.title)
        for v, was_caught in zip(others_acted, caught, strict=True)
        if was_caught is False
    ]

    merged_in = any(
        isinstance(c.get("parents"), list) and len(c["parents"]) > 1
        for c in commits
        if isinstance(c, Mapping) and order.get(str(c.get("sha")), -1) > order[first]
    )
    follow_ups = diffs.get(first)
    if merged_in:
        notes.append("the base branch was merged in after review, so the author's own follow-ups were not read")
    elif follow_ups is None:
        notes.append("GitHub gave no diff from the first reviewed commit, so the author's own follow-ups were not read")
    else:
        left = unexplained(follow_ups, [s for v in verdicts for s in v.spans])
        by_file: dict[str, list[Hunk]] = defaultdict(list)
        for hunk in left:
            by_file[hunk.path].append(hunk)
        if len(by_file) > MAX_CLASSIFY_FILES:
            notes.append(f"read follow-up changes in {MAX_CLASSIFY_FILES} of {len(by_file)} changed files")

        async def classify(path: str, hunks: list[Hunk]) -> tuple[tuple[Hunk, str], ...]:
            answer = await judge.ask(CLASSIFY_SYSTEM, classify_prompt(path, hunks))
            return () if answer is None else parse_classify(answer, hunks)

        chosen = sorted(by_file.items())[:MAX_CLASSIFY_FILES]
        fixes = [fix for found in await asyncio.gather(*(classify(p, h) for p, h in chosen)) for fix in found]
        caught = await asyncio.gather(*(flagged_by_sift(h.path, issue, [h.span]) for h, issue in fixes))
        misses += [
            Miss("author", h.path, h.new_start, issue)
            for (h, issue), was_caught in zip(fixes, caught, strict=True)
            if was_caught is False
        ]
    if judge.failures:
        notes.append(f"{judge.failures} judge call(s) gave no answer")

    return PrCalibration(
        schema_version=SCHEMA_VERSION,
        repository=repository,
        pr_number=number,
        title=pr.title,
        merged_at=pr.merged_at,
        calibrated_at=now,
        sift_version=__version__,
        findings=tuple(finding_result(v) for v in best_per_finding(sift_verdicts)),
        misses=tuple(misses),
        others_acted=len(others_acted),
        usd=round(spent() - before, 6),
        notes=tuple(notes),
    )


def _read_json_lines(path: Path) -> list[dict]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    found = []
    for line in lines:
        try:
            value = json.loads(line)
        except ValueError:
            log.warning("skipping a malformed line in %s", path)
            continue
        if isinstance(value, dict):
            found.append(value)
    return found


def _append_json_line(path: Path, value: Mapping) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(value) + "\n")


def load_cache(paths: Paths) -> dict[str, dict]:
    try:
        data = json.loads(paths.cache.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError:
        log.warning("%s is malformed; starting a new cache", paths.cache)
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def save_cache(paths: Paths, cache: Mapping[str, dict]) -> None:
    """Merge this run's answers into the cache on disk and replace the file in one step, so two runs at once
    each keep what they paid for, short of both saving at the same instant."""
    paths.root.mkdir(parents=True, exist_ok=True)
    merged = {**load_cache(paths), **cache}
    staged = paths.cache.with_name(f"{paths.cache.name}.{os.getpid()}.tmp")
    staged.write_text(json.dumps(merged), encoding="utf-8")
    os.replace(staged, paths.cache)


def load_records(paths: Paths, repository: str | None = None) -> list[PrCalibration]:
    """Every stored record, or those of one repository. A record that cannot be read is skipped with a warning."""
    base = paths.root / repository if repository else paths.root
    records = []
    for path in sorted(base.glob("*.json" if repository else "*/*/*.json")):
        try:
            records.append(PrCalibration.from_json(path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as error:
            log.warning("skipping %s: %s", path, error)
    return records


def save_record(paths: Paths, record: PrCalibration) -> None:
    path = paths.record(record.repository, record.pr_number)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(record.to_json(), encoding="utf-8")


def _decided(paths: Paths) -> dict[str, dict]:
    return {str(d["id"]): d for d in _read_json_lines(paths.decisions) if isinstance(d.get("id"), str)}


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


async def learn(
    judge: Judge, records: Sequence[PrCalibration], guidance: str, decided: Mapping[str, Mapping]
) -> tuple[Suggestion, ...]:
    """Ask the judge for rule changes the records support. None when they span too few PRs to support any."""
    misses, noise = items(records)
    if not worth_asking(misses, noise):
        return ()
    declined = [str(d.get("summary") or "") for d in decided.values() if d.get("decision") == "rejected"]
    answer = await judge.ask(LEARN_SYSTEM, learn_prompt(misses, noise, guidance, declined))
    return () if answer is None else parse_suggestions(answer, misses, noise, guidance, decided)


@dataclass(frozen=True)
class RunOutcome:
    records: tuple[PrCalibration, ...]
    skipped: tuple[Skipped, ...]
    suggestions: tuple[Suggestion, ...]
    learn_failed: bool = False  # the judge gave no answer, so learned.md may be missing suggestions


async def _calibrate_all(
    gh: CalibrationGitHub,
    client: ModelClient,
    budget: Budget,
    *,
    model: str,
    repository: str,
    numbers: Sequence[int],
    stamp: str,
    stored: Sequence[PrCalibration],
    guidance: str,
    decided: Mapping[str, Mapping],
) -> RunOutcome:
    def spent() -> float:
        return sum(u.usd for u in budget.usage.values())

    records: list[PrCalibration] = []
    skipped: list[Skipped] = []
    for number in numbers:
        if budget.exhausted:
            skipped.append(Skipped(number, f"the ${budget.limit_usd:.2f} limit is used up"))
            continue
        try:
            result = await calibrate_pr(gh, Judge(client, model), repository, number, now=stamp, spent=spent)
        except GitHubError as error:
            result = Skipped(number, f"GitHub would not give it up: {error}")
        if isinstance(result, Skipped):
            skipped.append(result)
        else:
            records.append(result)
    every = {(r.repository, r.pr_number): r for r in (*stored, *records)}
    learner = Judge(client, model)
    suggestions = await learn(learner, list(every.values()), guidance, decided)
    return RunOutcome(tuple(records), tuple(skipped), suggestions, learn_failed=bool(learner.failures))


def calibrate(
    gh: CalibrationGitHub,
    client: ModelClient,
    budget: Budget,
    *,
    model: str,
    repository: str,
    numbers: Sequence[int],
    paths: Paths,
    now: datetime,
) -> RunOutcome:
    """Calibrate each PR, store the records, log the run and refresh learned.md. A PR GitHub will not give up
    is skipped with GitHub's message, and the rest go on."""
    cache = load_cache(paths)
    stored = load_records(paths)
    stamp = now.isoformat(timespec="seconds")
    try:
        outcome = asyncio.run(
            _calibrate_all(
                gh,
                CachedModel(client, cache),
                budget,
                model=model,
                repository=repository,
                numbers=numbers,
                stamp=stamp,
                stored=stored,
                guidance=_read_text(paths.review),
                decided=_decided(paths),
            )
        )
    finally:
        save_cache(paths, cache)
    for record in outcome.records:
        save_record(paths, record)
    prs = len({(r.repository, r.pr_number) for r in (*stored, *outcome.records)})
    if not outcome.learn_failed:  # keep the suggestions already there rather than replace them with none
        paths.home.mkdir(parents=True, exist_ok=True)
        paths.learned.write_text(
            render_learned(outcome.suggestions, made_on=now.date().isoformat(), prs=prs), encoding="utf-8"
        )
    total = totals(outcome.records)
    _append_json_line(
        paths.history,
        {
            "at": stamp,
            "sift_version": __version__,
            "repository": repository,
            "prs": [r.pr_number for r in outcome.records],
            "skipped": len(outcome.skipped),
            "findings": total.findings,
            "outcomes": dict(total.outcomes),
            "misses": total.misses,
            "acted_rate": total.acted_rate,
            "caught_rate": total.caught_rate,
            "usd": round(sum(u.usd for u in budget.usage.values()), 6),
        },
    )
    return outcome


APPLY_PROMPT = "Add this to ~/.sift/review.md? [y]es, [n]o, [s]kip for now, [q]uit: "


def apply_learned(paths: Paths, ask: Callable[[str], str], say: Callable[[str], None], *, now: datetime) -> int:
    """Walk through learned.md. Accepted suggestions go into review.md, and decided ones leave learned.md."""
    text = _read_text(paths.learned)
    pending = parse_learned(text)
    if not pending:
        say(f"sift: {paths.learned} has no suggestions to apply. Run `sift calibrate` first.")
        return 0
    decided: list[str] = []
    for suggestion in pending:
        title = f"Rule: {suggestion.name}" if suggestion.kind == "rule" else "Stop flagging"
        say(f"\n{title}\n{suggestion.text}\nEvidence: {', '.join(suggestion.evidence)}")
        answer = ask(APPLY_PROMPT).strip().lower()[:1]
        if answer == "q":
            break
        if answer not in ("y", "n"):
            continue
        if answer == "y":
            paths.home.mkdir(parents=True, exist_ok=True)
            paths.review.write_text(apply_suggestion(_read_text(paths.review), suggestion), encoding="utf-8")
            say(f"sift: added to {paths.review}")
        _append_json_line(
            paths.decisions,
            {
                "id": suggestion.id,
                "decision": "accepted" if answer == "y" else "rejected",
                "kind": suggestion.kind,
                "summary": f"{suggestion.name}: {suggestion.text}" if suggestion.name else suggestion.text,
                "at": now.isoformat(timespec="seconds"),
            },
        )
        decided.append(suggestion.id)
        paths.learned.write_text(drop_suggestions(text, decided), encoding="utf-8")  # now, in case of Ctrl+C
    return 0
