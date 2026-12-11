# Sift

Sift is a low-noise pull request reviewer for GitHub. It runs as a GitHub Action.

Most AI reviewers post too much. Sift posts less, and posts only what survived a check.

- It wraps the [PR-Agent](https://github.com/qodo-ai/pr-agent) CLI to find candidate issues.
- A second model checks each candidate against the real code. The model must quote a line as proof, and Sift checks that the line exists.
- It merges duplicates, skips findings it already posted, and honors a 👎 from a maintainer as a dismissal.
- It caps inline comments (5 by default). The rest go into a collapsed list.
- It posts one review per run and a `sift` check run.
- It can approve a PR. That is off until an admin turns it on.

Sift reviews GitHub pull requests only. It is MIT licensed.

## Quick start

### 1. Create a GitHub App (recommended)

An App lets Sift approve PRs without changing repository settings, and gives it its own identity.

Create an App with no webhook and these repository permissions:

| Permission | Access |
| --- | --- |
| Pull requests | Read and write |
| Checks | Read and write |
| Contents | Read |
| Actions | Read (only needed for the monthly budget) |

Install it on the repository. Save the App ID as the Actions variable `SIFT_APP_ID`. Generate a private key and save it as the Actions secret `SIFT_APP_PRIVATE_KEY`.

Without an App, Sift uses `GITHUB_TOKEN` and signs in as `github-actions[bot]`. Reviews work. Approvals work only if an admin turns on "Allow GitHub Actions to create and approve pull requests".

### 2. Add model keys

Add `ANTHROPIC_API_KEY` and `GEMINI_API_KEY` as Actions secrets. The defaults use both. If you change `roles` to use one provider, you need only that key.

### 3. Add the workflow

Copy [`examples/workflow.yml`](examples/workflow.yml) to `.github/workflows/sift.yml`. Replace `OWNER` with the account that hosts Sift.

Open a PR. Sift posts a review and a `sift` check.

### 4. Tune it (optional)

Copy [`examples/.sift.yml`](examples/.sift.yml) to the repository root. Every default is written out and explained. Add a `REVIEW.md` for plain-language guidance about your codebase. Sift passes it to the finder and the verifier.

Sift reads both files from the PR's base branch. A PR cannot change the rules that judge it.

## Commands

Comment `/sift review` on a PR to run a review now. It works on drafts and on PRs from skipped authors. Only users with write, maintain or admin permission can use it. Fork PRs are never reviewed.

## Run it locally

```
export GITHUB_TOKEN=...        # a token that can read the repository
export ANTHROPIC_API_KEY=...
export GEMINI_API_KEY=...
sift --pr-url https://github.com/OWNER/REPO/pull/123 --dry-run
```

`--dry-run` prints the review, the inline comments, the approval decision and the check result. It posts nothing. It still calls the models, so it costs money.

## Usage tracking

Every run writes a small JSON record: the outcome, the finding counts, the approval decision, the check result, and the calls, tokens and cost for each role. The action uploads it as the artifact `sift-run-<PR>-<run id>-<attempt>` and keeps it for 90 days. Set `record-retention-days` to change that. The run's summary page shows the same numbers as a table.

For a weekly total, copy [`examples/report-workflow.yml`](examples/report-workflow.yml) to `.github/workflows/sift-report.yml`. It runs `sift report --repo OWNER/REPO --days 7` and writes the report to the job summary. The report lists runs, PRs reviewed, findings posted, cost by role and model, approval actions, and one row per PR. You can run the same command by hand with a token that can read the repository's Actions. Add `--output report.md` to write a file.

Records that cannot be read, or that come from another record version, are counted in the report and left out of the totals. Local runs, dry runs included, write the record to `SIFT_RECORD_PATH` (default `./sift-run.json`) and say where. A run that crashes leaves an `error` record with no cost figures.

## Monthly budget

Set `budget.monthly_usd` in `.sift.yml` on the default branch to cap what Sift spends in a calendar month (UTC). Before each review, Sift adds up this month's run records and estimates what the next review will cost. The estimate is the average of the month's last 20 reviews, never above `budget.max_usd_per_review`. With no reviews yet this month, it is `budget.max_usd_per_review`.

Sift skips the review when the month's spend has reached the budget, or when the spend plus the estimate would go over it. A skip is never silent:

- The `sift` check is `neutral` with the title "Monthly budget reached". Its summary says what was spent, the budget, and when reviews resume.
- Sift comments on the PR once per month with the same explanation. A `/sift review` comment always gets its own reply.
- The run record is `skipped` with the reason, so `sift report` counts it.

If Sift cannot read its run records, it skips the review and says so, because it cannot check the budget. The workflow needs `actions: read`, which the example workflow has. With a GitHub App, give the App read access to Actions.

### What the budget counts

The budget adds up Sift's own run records: the tokens each run logged, priced at the model's list price. It does not ask your provider for the key's real usage. Reading real usage from Anthropic needs an Admin API key, which can manage the whole organization and is too powerful to keep in CI.

So the budget has gaps:

- It counts only Sift's spend, not other uses of the same API key.
- A run that crashed before writing its record counts nothing.
- Calls that LiteLLM cannot price count nothing.
- Two reviews that start at the same moment both see the same spend, so the month can go over by about one review per concurrent run.

For a hard guarantee, set a spend limit on the provider side, such as a workspace spend limit in the Anthropic Console for the workspace the key belongs to. Sift's budget is the per-repository cap that explains itself on the PR. The provider limit is the backstop.

## Config reference

Every key is optional. Unknown keys are errors.

| Key | Default | Meaning |
| --- | --- | --- |
| `roles.finder` | `anthropic/claude-sonnet-5-5` | Model that finds candidates. |
| `roles.verifier` | `gemini/gemini-3.8-flash` | Model that checks each candidate. |
| `roles.summarizer` | `gemini/gemini-3.8-flash` | Model that classifies a new push for approval reuse. |
| `review.level` | `standard` | `quick` is one finder pass, `standard` two, `deep` one per lens. |
| `review.max_inline_findings` | `5` | Cap on inline comments. |
| `review.min_severity` | `minor` | Lower findings never go inline. |
| `review.lenses` | all four | `logic`, `security`, `concurrency`, `api_contract`. |
| `review.enable` | `[]` | Turn on `style`, `naming`, `docs`, `tests` or `speculative`. |
| `scope.ignore` | `[]` | Extra ignore patterns, gitignore style. |
| `scope.skip_drafts` | `true` | Skip draft PRs. |
| `scope.skip_bots` | `true` | Skip PRs opened by bots. |
| `scope.skip_authors` | `[]` | Skip PRs by these logins. |
| `scope.max_files` | `100` | Skip PRs with more reviewable files. |
| `approval.max_severity` | `minor` | Refuse approval if a finding at this severity or above survived. |
| `approval.max_lines_changed` | `200` | Refuse approval above this many changed lines. `null` for no limit. |
| `approval.allowed_paths` | `[]` | If set, every changed file must match. |
| `approval.protected_paths` | `[]` | Refuse approval if any of these change. |
| `approval.allowed_authors` | `[]` | If set, only these authors can be approved. |
| `approval.required_labels` | `[]` | If set, the PR needs all of them. |
| `approval.reuse` | `diff <= same_intent AND review = pass` | When an earlier approval survives a push. |
| `budget.max_usd_per_review` | `1.0` | Spend cap for one review, finder included. |
| `budget.monthly_usd` | `null` | Spend cap for the calendar month across all reviews. `null` for no cap. See [Monthly budget](#monthly-budget). |
| `check.fail_on` | `blocker` | The check fails at this severity or above. `never` disables failing. |

Lockfiles, build output, minified files and generated code are always ignored. Workflows, `.github/actions`, `CODEOWNERS`, `.sift.yml`, `REVIEW.md` and `.pr_agent.toml` are always protected from approval.

The `sift` check is `failure` when a finding at or above `check.fail_on` survived. It is `success` when nothing survived and the review was complete. Otherwise it is `neutral`.

## Approvals

Sift never approves by default. An admin sets the Actions variable `SIFT_APPROVALS`.

| Value | What happens |
| --- | --- |
| `off`, unset, or anything else | No approval logic. |
| `observe` | Each review says whether Sift would approve. It submits nothing. |
| `on` | Sift approves PRs that pass the policy. |

The value comes from a repository variable, never from a file in the repo. A PR author cannot change it. Start with `observe`, read the verdicts for a while, then switch to `on`. An approval can count toward required reviews, so treat `on` as merge authority.

### The policy

Sift refuses to approve when any of these hold:

- A finding at `approval.max_severity` or above survived. That includes findings from earlier runs that are still present.
- More lines changed than `approval.max_lines_changed`.
- A file is outside `approval.allowed_paths`.
- A file matches a protected path.
- The author is not in `approval.allowed_authors`.
- A required label is missing.
- The PR was opened by Sift's own identity.
- The review was incomplete: a finder pass failed, files went unreviewed, the budget ran out, or a finding could not be verified.

A finding dismissed with 👎 does not count. Only users with write access count, and the PR author cannot dismiss a finding on their own PR.

### The re-approval rule

Sift marks its approving reviews with a hidden commit marker, so it keeps no state of its own. When you push after an approval:

1. If the approved commit is no longer in the PR (force-push or rebase), Sift dismisses its approval.
2. If the PR diff is unchanged, nothing changed. No model is called.
3. Otherwise the summarizer model reads the diffs and answers `same_intent`, `small_extension` or `new`. It never sees the PR title, body or commit messages, because an author could word them to steer it. A missing or unreadable answer counts as `new`.
4. Sift applies `approval.reuse`. If it passes, the earlier approval stands. If GitHub dismissed it as stale, Sift submits it again.
5. If it fails, Sift dismisses its approval. It does not approve the new head. A person approves it.

After Sift dismisses an approval, it does not approve that PR again. A person must.

The rule is a small expression. Conditions are `diff <op> <intent>` and `review = pass|fail`. Intents are ordered `identical < same_intent < small_extension < new`. Join conditions with `AND`, `OR` and parentheses. `review = pass` means this run's policy passed.

If submitting an approval fails, for example the token lacks permission, Sift says it would approve and shows the error.

## Providers

Models use [LiteLLM](https://docs.litellm.ai/) ids such as `anthropic/<model>` or `gemini/<model>`.

- Anthropic and Gemini are the supported v1 providers. Live runs against both and the model benchmark are still to do.
- Other LiteLLM providers should work but are untested.
- The model ids in the examples are placeholders. Use ids your keys can call.

Sift pins PR-Agent to one exact version, because the JSON file it writes is the only contract between the two.

## Limitations

- GitHub pull requests only.
- Fork PRs are skipped. Reviewing them safely needs `pull_request_target`, which Sift does not support yet.
- Sift does not resolve its own comments when the lines are fixed. That needs GraphQL review threads.
- The monthly budget counts Sift's own records, not the provider's bill. See [What the budget counts](#what-the-budget-counts).
- With a monthly budget set, each run downloads this month's run records. On a very busy repository that adds time to every run.
- The default model pairing is a starting point. A 30 to 50 PR benchmark has not been run.
- A finding is recognized as a repeat by the code it quotes. If a push edits that line, a finding can post again.
- 👎 dismisses inline comments only, and only from users with write access who are not the PR author. Findings on lines outside the diff go into the review body and cannot be dismissed.
- The budget counts only calls that LiteLLM can price.
