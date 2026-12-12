"""Build the case set from Qodo's PR-Review-Bench (https://huggingface.co/datasets/Qodo/PR-Review-Bench).

Each benchmark PR carries planted defects of two kinds: functional bugs and violations of a repository
rule (`rule_name` set). Sift turns style and best-practice findings off by default, so only the
functional bugs are kept as known issues.

The subset is chosen without looking at any review output. PRs over `--max-lines` changed lines are
skipped; the rest are taken in rounds, the smallest remaining PR of each repository per round, until
`--total` are chosen. So a smaller total is always a prefix of a larger one, and re-running with the
same flags gives the same cases.

    python -m benchmark.cases --source bench.jsonl --total 50 --max-lines 400 --output benchmark/cases.jsonl
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

import httpx

from benchmark.model import Case, Issue

PR_URL = re.compile(r"github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/pull/(?P<number>\d+)")
SOURCE_URL = (
    "https://huggingface.co/datasets/Qodo/PR-Review-Bench/resolve/main/git_code_review_bench_100_w_open_prs.jsonl"
)


def to_case(row: Mapping[str, Any]) -> Case:
    url = row["pr_url_to_review"]
    m = PR_URL.search(url)
    if not m:
        raise ValueError(f"not a PR URL: {url}")
    case_id = f"{m['repo']}#{m['number']}"
    issues = tuple(
        Issue(
            id=f"{case_id}/{n}",
            title=i["title"],
            description=i["description"],
            path=i.get("file_path"),
            start=i.get("start_line"),
            end=i.get("end_line"),
        )
        for n, i in enumerate((i for i in row["issues"] if not i.get("rule_name")), start=1)
    )
    return Case(case_id, url, issues)


def select(cases: Iterable[Case], lines_changed: Callable[[Case], int], *, total: int, max_lines: int) -> list[Case]:
    by_repo: dict[str, list[tuple[int, Case]]] = defaultdict(list)
    for case in cases:
        size = lines_changed(case)
        if case.issues and size <= max_lines:
            by_repo[case.id.split("#")[0]].append((size, case))
    queues = [[c for _, c in sorted(by_repo[repo], key=lambda sc: (sc[0], sc[1].id))] for repo in sorted(by_repo)]
    rounds = (
        case for rank in range(max(map(len, queues), default=0)) for q in queues if rank < len(q) for case in [q[rank]]
    )
    return list(itertools.islice(rounds, total))


def github_lines_changed(token: str) -> Callable[[Case], int]:
    client = httpx.Client(
        base_url="https://api.github.com",
        timeout=30.0,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
    )

    def lines(case: Case) -> int:
        m = PR_URL.search(case.pr_url)
        assert m
        pr = client.get(f"/repos/{m['owner']}/{m['repo']}/pulls/{m['number']}").raise_for_status().json()
        return int(pr["additions"]) + int(pr["deletions"])

    return lines


def read_cases(path: Path) -> list[Case]:
    return [Case.from_dict(json.loads(line)) for line in path.read_text(encoding="utf-8").splitlines() if line]


def write_cases(cases: Sequence[Case], path: Path) -> None:
    path.write_text("".join(json.dumps(asdict(c)) + "\n" for c in cases), encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m benchmark.cases", description=__doc__.split("\n\n")[0])
    parser.add_argument("--source", type=Path, required=True, help=f"the dataset JSONL, from {SOURCE_URL}")
    parser.add_argument("--total", type=int, default=50, help="how many PRs to choose")
    parser.add_argument("--max-lines", type=int, default=400, help="skip PRs with more added plus deleted lines")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)

    rows = [json.loads(line) for line in args.source.read_text(encoding="utf-8").splitlines() if line]
    chosen = select(
        map(to_case, rows), github_lines_changed(os.environ["GITHUB_TOKEN"]), total=args.total, max_lines=args.max_lines
    )
    write_cases(chosen, args.output)
    print(f"wrote {len(chosen)} cases with {sum(len(c.issues) for c in chosen)} known issues to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
