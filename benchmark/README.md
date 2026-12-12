# Sift benchmark

The benchmark compares model role mappings on pull requests with known bugs. For each mapping it reports how many known bugs Sift found, how many findings matched no known bug, what the review cost and how long it took.

## The cases

The cases come from [Qodo's PR-Review-Bench](https://huggingface.co/datasets/Qodo/PR-Review-Bench). Its 100 PRs are real merged PRs from eight open source repositories, re-opened under the public `agentic-review-benchmarks` organization with bugs planted in them. Each PR lists its planted issues.

Each planted issue is a functional bug or a violation of a repository rule. Sift turns style and best-practice findings off by default, so only the functional bugs count as known issues here.

`cases.jsonl` holds 50 of the 100 PRs, with 160 known bugs. PRs over 400 changed lines are skipped, and the rest are taken in rounds: the smallest remaining PR of each repository per round. A smaller `--total` is a prefix of a larger one, so earlier results stay comparable. To rebuild it:

```
curl -sLO https://huggingface.co/datasets/Qodo/PR-Review-Bench/resolve/main/git_code_review_bench_100_w_open_prs.jsonl
GITHUB_TOKEN=... python -m benchmark.cases --source git_code_review_bench_100_w_open_prs.jsonl \
  --total 50 --max-lines 400 --output benchmark/cases.jsonl
```

## Run it

The usual way is the **Benchmark** workflow. Each run starts from the results of the last run on its branch, so a rerun finishes an interrupted run or only rescores; tick `fresh` to start over. Add the `benchmark:smoke` label to a PR to review 1 PR with 1 mapping, or `benchmark:full` to review every case with every Anthropic mapping. You can also start it from the Actions tab and name the mappings and a case limit. The report is on the run's summary page, and the raw results are in the `benchmark-results` artifact.

To run it locally:

```
export GITHUB_TOKEN=... ANTHROPIC_API_KEY=...      # plus GEMINI_API_KEY or OPENAI_API_KEY for those mappings
python -m benchmark.runner --cases benchmark/cases.jsonl --mappings benchmark/mappings.yml \
  --output results --only sonnet-opus --limit 2 --max-usd 1
python -m benchmark.score --cases benchmark/cases.jsonl --results results \
  --cache judgments.json --output report.md
```

`--max-usd` caps what the run spends on reviews. Each review reserves its per-review budget (`budget_usd_per_review` in `mappings.yml`) before it starts, so the run stops starting reviews before it could pass the cap, and exits with code 3 if the cap stopped any. The workflow caps reviews at $31 and the judge at $4.

The runner runs Sift unchanged, in dry-run mode, with two exceptions. The config comes from the mapping instead of the PR's base branch, and earlier reviews on the PR are hidden. Its GitHub client refuses any write. It writes one JSON file per mapping and PR, and skips pairs that already have a file, so an interrupted run resumes where it stopped.

The scorer asks a judge model (`anthropic/claude-sonnet-5-5` by default) which known bug each finding describes. It skips the call when no known bug is in the finding's file. Answers are cached in `judgments.json`, so scoring again costs nothing.

## Read the report

| Column | Meaning |
| --- | --- |
| Recall | Known bugs described by a posted finding, inline or in the collapsed list. |
| Inline recall | Known bugs described by an inline comment. Major and blocker findings always post inline, so only minor and nit findings can lose a slot to the cap. The three reports up to `2026-12-12-anthropic-50-opus-finder.md` ran with every severity under the cap, so their inline recall is not comparable with later runs. |
| Candidate recall | Known bugs described by any finder candidate, before the verifier. The gap to Recall is what the verifier threw away. |
| Precision | Posted findings that describe a known bug, over all posted findings. |
| Unmatched/PR | Posted findings per PR that describe no known bug. Some may be real bugs the dataset does not list, so this is an upper bound on noise. |
| USD, seconds | Model cost from Sift's run record, and wall time of the whole review. |

A failed or skipped review counts as finding nothing. Each pair runs once, so small differences between mappings are within run-to-run noise.

## Orchestrated mappings

A mapping with an `orchestrate:` block (the same section as in `.sift.yml`) runs Sift's multi-agent finder, and the runner treats every case as if a maintainer had added the `sift:multi-agent` label. Each such review is capped by `orchestrate.max_usd_per_review` ($3 unless the block says otherwise), and the spend cap reserves that much for it. The four that ship are `pr-agent-deep` (PR-Agent alone, as the baseline), `claude-code-only`, `codex-only` and `pr-agent+claude-code`. They use the verifier and summarizer of `sonnet-opus`.

They run the coding agent CLIs, so the workflow installs `@anthropic-ai/claude-code` and `@openai/codex` for the mappings that need them (`python -m benchmark.runner --mappings benchmark/mappings.yml --only <name> --list-agents` prints which). Locally, install them yourself. The Codex model id in `codex-only` has not been run. That mapping sets `allow_unconfined_reads: true` because benchmark PRs are known content.

When any mapping is orchestrated, the report adds an **Orchestration** table:

| Column | Meaning |
| --- | --- |
| USD per known bug found | The mapping's total cost over the known bugs its posted findings described. |
| Unique recall per harness | Known bugs that candidates from one harness alone described, among the candidates the verifier confirmed. |
| Agreed posted | Posted findings that two or more harnesses reported. |
| Precision of agreed | Of those, the share that describe a known bug. |
| Verifier calls saved by the merge | Candidates folded into another before verification, one call each. |

## Add a mapping

Add an entry to `mappings.yml` and pass its name with `--only`, or in the workflow's `mappings` input.
