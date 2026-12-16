# Sift

Sift is a low-noise pull request reviewer for GitHub. It runs as a GitHub Action.

Most AI reviewers post too much. Sift posts less, and posts only what survived a check.

- It wraps the [PR-Agent](https://github.com/qodo-ai/pr-agent) CLI to find candidate issues.
- A second model checks each candidate against the real code. The model must quote a line as proof, and Sift checks that the line exists.
- It merges duplicates, skips findings it already posted, and honors a 👎 from a maintainer as a dismissal.
- On each push it rechecks its own earlier inline comments. A comment whose issue is fixed gets a short reply saying why, and its thread is resolved. Unfixed ones stay open, and approval waits for them. Each new review lists every finding still open, linked to its thread, and Sift collapses its older reviews, so the newest review is the only one to read.
- Every major or blocker finding posts inline. Minor and nit findings fill the inline slots left under a cap (5 by default), and the rest go into a collapsed list.
- Each finding leads with a plain-English version: what is wrong, what would happen, and why it matters, tied to what the PR description and its linked issues say the PR is for. The technical detail and suggested fix sit in a collapsed section. The newest review opens with what the PR does and why.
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
| Contents | Read and write (resolving fixed threads needs write; with read, those threads stay open) |

Install it on the repository. Save the App ID as the Actions variable `SIFT_APP_ID`. Generate a private key and save it as the Actions secret `SIFT_APP_PRIVATE_KEY`.

Without an App, Sift uses `GITHUB_TOKEN` and signs in as `github-actions[bot]`. Reviews work. Approvals work only if an admin turns on "Allow GitHub Actions to create and approve pull requests".

### 2. Add model keys

Add `OPENAI_API_KEY` and `ANTHROPIC_API_KEY` as Actions secrets. The defaults use both: OpenAI's Astra finds candidates, and Anthropic's Sonnet checks them. If you change `roles` to use one provider, you need only that key. For Gemini models, add `GEMINI_API_KEY` and pass it as `gemini-api-key`, as the example workflow does.

### 3. Add the workflow

Copy [`examples/workflow.yml`](examples/workflow.yml) to `.github/workflows/sift.yml`. Replace `OWNER` with the account that hosts Sift.

Open a PR. Sift posts a review and a `sift` check.

### 4. Tune it (optional)

Copy [`examples/.sift.yml`](examples/.sift.yml) to the repository root. Every default is written out and explained. Add a `REVIEW.md` with your team's rules in plain English, one `##` heading per rule. See this repository's [`REVIEW.md`](REVIEW.md) for Python and CI rules, and a commented example of domain-driven design rules.

When a `REVIEW.md` exists, Sift runs one extra finder pass that checks the diff against its rules. The verifier keeps a rule finding only when it cites one of the file's `##` headings exactly, and Sift labels it `Rule: <heading>`. Only that rules pass can raise a rule finding. When a bug pass reports the same problem, Sift treats it as a bug. Rule findings have their own inline cap (`review.max_rule_findings`, default 3) and come after real bugs, so they never crowd one out. They don't block approval or fail the check unless you set `review.rules_block: true`. HTML comments in `REVIEW.md` are notes for people and never reach a model.

Sift reads both files from the PR's base branch. A PR cannot change the rules that judge it.

## Commands

Comment `/sift review` on a PR to run a review now. It works on drafts and on PRs from skipped authors. Only users with write, maintain or admin permission can use it. Fork PRs are never reviewed.

Before the finder starts, Sift estimates what the review will cost from the size of the diff. When the estimate is over `budget.max_usd_per_review`, Sift posts one comment with the estimate instead of reviewing, and edits that comment on later pushes. Someone with write access can then comment `/sift review --budget 4` to allow up to $4 for that one run, never more than `budget.max_override_usd`.

They can also react 👍 to that comment, which allows the budget the comment suggests. GitHub starts no workflow for a reaction, so the example workflow runs a short scheduled job every 5 minutes, the shortest schedule GitHub allows, and that job starts one review job for each approved PR. Scheduled runs can start late when GitHub is busy. The review job joins the PR's own concurrency group, so a push or a `/sift review` comment cancels it, and it waits behind one already running. A thumbs-up counts only from someone with write access, only after the comment's latest estimate, and only while that estimate is for the PR's current commit. Each thumbs-up starts one run, and fork PRs are never reviewed this way. To turn it off, remove the `schedule` and `workflow_dispatch` triggers from the workflow.

The per-review cap does not limit what Sift spends in a month. Sift does not track spend across runs, so set a monthly limit on the provider account behind the key Sift uses: a workspace spend limit in the Anthropic Console, a project spend limit with "Enforce a hard limit" on the OpenAI platform, or a project spend cap on the Spend page in Google AI Studio for Gemini. Give Sift a key in its own workspace or project, so reaching the limit stops only Sift.

The finder never reads files that match `scope.ignore` or the built-in ignore list (lockfiles, generated and vendored code), files that were only renamed, or files whose every hunk changes only whitespace. Whitespace means blank lines, trailing whitespace, and indentation in languages where indentation has no meaning. In Python, YAML and any language Sift does not list, indentation counts as a real change. No model decides what counts as cleanup.

## Run it locally

```
export OPENAI_API_KEY=...
export ANTHROPIC_API_KEY=...
export GEMINI_API_KEY=...     # only for gemini/ models
sift review https://github.com/OWNER/REPO/pull/123
```

`sift review` prints the review, the inline comments, the approval decision, the check result and what the run cost. It posts nothing unless you add `--post`. It still calls the models, so it costs money. It uses `GITHUB_TOKEN` when set, otherwise the token of your `gh` login. `--budget N` raises the cap for this run, up to `budget.max_override_usd`.

### With your Claude Code login instead of API keys

```
gh auth login                  # once
sift review https://github.com/OWNER/REPO/pull/123 --agent claude-code
```

`--agent claude-code` runs `claude -p` headless for every role. The finder explores a temporary checkout of the PR head with read-only file tools. The verifier and summarizer are plain completions. No API key is used: Claude Code bills your login, and Sift removes `ANTHROPIC_API_KEY` and your GitHub tokens from its environment. Models named `anthropic/...` in `.sift.yml` run as is; any other model becomes Claude Code's default for that role. The cost line shows the API-equivalent price that Claude Code reports. Your subscription pays instead, so Sift skips the pre-run estimate and `budget.max_usd_per_review` does not apply. The last line reports real spend and the notional subscription cost as two separate figures. Sift refuses `--agent claude-code` while a variable that routes Claude Code to a billed account is set (`ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL`, `CLAUDE_CODE_USE_BEDROCK`, `CLAUDE_CODE_USE_VERTEX`, `CLAUDE_CODE_USE_FOUNDRY` or an `AWS_*` credential), because that run would not be on your login.

### Your own settings

`sift review` also reads `~/.sift/config.yml` when it exists. It takes the same keys as `.sift.yml`, so you can pick models or a budget for your own runs on a repository you cannot add a `.sift.yml` to. For example, to run the finder on Opus with `--agent claude-code`:

```yaml
roles:
  finder: anthropic/claude-opus-5-5
```

Your file overrides the repository's `.sift.yml` key by key. Sections merge, so setting `roles.finder` keeps the repository's `roles.verifier`. A list replaces the repository's list whole: your `scope.ignore` is the ignore list, not an addition to it. Sift says when it reads the file, and stops before the review if the file is invalid. The GitHub Action never reads it.

To choose the kind of review and what it looks for, set the `review` section:

```yaml
review:
  type: multi-agent          # or standard, the default
  focus: [logic, security, tests]
```

`focus` lists what to review, from `logic`, `security`, `concurrency`, `api_contract` and `tests`. `multi-agent` runs the [orchestrated review](#orchestrated-review-siftmulti-agent) on every PR, label or not. With `--agent claude-code`, it runs on your login: one Claude Code reviewer per concern in `focus`, in parallel, plus one for the `REVIEW.md` rules when there are any. Without `--agent`, it runs `orchestrate.agents` on API keys, as the GitHub Action does.

### Your own rules

`sift review` also reads `~/.sift/review.md` when it exists. Write it like `REVIEW.md`: plain-English rules, one `##` heading per rule. Sift adds your rules after the repository's `REVIEW.md`, so the rules pass checks both and a finding cites whichever rule it breaks. Your file never replaces the repository's rules. The GitHub Action never reads it. `sift calibrate --apply` adds the rules you accept from its suggestions to this file.

### Jira tickets as context

Sift can read the Jira tickets a PR links and give them to the reviewers as context. A ticket is linked when its key, such as `PAY-123`, is in the PR's title, description or branch name. Sift reads at most three tickets per review.

```yaml
context:
  providers: [pr-description, jira]
  jira_url: https://acme.atlassian.net
  jira_projects: [PAY, CORE]     # recommended, so UTF-8 or SHA-256 are never looked up
```

```
export JIRA_API_TOKEN=...      # an API token on Jira Cloud, a personal access token on Server or Data Center
export JIRA_EMAIL=you@acme.com # Jira Cloud only
```

Sift fetches each ticket's summary and description itself. Every review gives them to the verifier and summarizer, and an orchestrated review also gives them to its finders, inside the fenced untrusted-context block. No model gets Jira access: Claude Code still runs with `--strict-mcp-config` and read-only file tools, and Sift removes `JIRA_API_TOKEN` from every agent's environment. A ticket Sift cannot read is skipped, and when Jira refuses the token the review says the Jira context was unavailable. The GitHub Action does not pass Jira credentials, so use it from `sift review` or `~/.sift/config.yml`. Anyone who opens a PR chooses which keys it names, and with `--post` the summary and findings can quote a ticket, so turn `jira` on only for repositories whose authors may read those tickets.

## Usage tracking

Every run writes a small JSON record: the outcome, the finding counts, the approval decision, the check result, and the calls, tokens and cost for each role. The action uploads it as the artifact `sift-run-<PR>-<run id>-<attempt>` and keeps it for 90 days. Set `record-retention-days` to change that. The run's summary page shows the same numbers as a table.

For a weekly total, copy [`examples/report-workflow.yml`](examples/report-workflow.yml) to `.github/workflows/sift-report.yml`. It runs `sift report --repo OWNER/REPO --days 7` and writes the report to the job summary. The report lists runs, PRs reviewed, findings posted, cost by role and model, approval actions, and one row per PR. You can run the same command by hand with a token that can read the repository's Actions. Add `--output report.md` to write a file.

Records that cannot be read, or that come from another record version, are counted in the report and left out of the totals. Local runs write the record to `SIFT_RECORD_PATH` (default `~/.cache/sift/sift-run-OWNER-REPO-PR.json`) and say where. A run that crashes leaves an `error` record with no cost figures.

## Learning from merged PRs (`sift calibrate`)

`sift calibrate` checks how useful Sift's reviews were. It looks at merged PRs and compares Sift's inline findings with what the author changed after the review:

```bash
sift calibrate --repo OWNER/REPO --since 30d --agent claude-code
sift calibrate --repo OWNER/REPO --pr 41 --pr 42
```

For each merged PR that Sift reviewed:

1. Each Sift finding gets one of four outcomes. **Acted on** means the verifier's recheck at the merged head finds it fixed, or Sift resolved the thread itself. When the recheck can't tell, a change on the finding's lines also counts. **Ignored** means the problem is still there. **Dismissed** means someone other than the author resolved the thread and the code didn't change. **Unclear** covers everything else.
2. Inline comments from other bots and human reviewers count as acted on in three cases: the author changed the lines they point at, the author replied naming the commit that fixed them (such as "fixed in abc1234"), or the judge model finds that a later change in that file answers them.
3. Some changes after review have no comment behind them. These are the author's own follow-ups, and the judge picks out the ones that fix a defect.
4. A fix from step 2 or step 3 counts as a **miss** when no Sift finding describes it. Each miss records where it came from: `bot:<login>`, `human:<login>` or `author`.

The judge uses your `roles.verifier` model, on your API keys or on a coding agent's login with `--agent`. `--max-usd` caps the spend (default $2). Every answer is cached, so running the command again on the same PRs costs nothing.

`sift calibrate --report [--repo OWNER/REPO]` prints the trend and calls no model. It shows the share of Sift's findings that led to a change, the share of post-review fixes Sift flagged, and the misses by source. The numbers come week by week and by severity. Add `--output FILE` to write the report to a file.

Each run also asks the judge for rule changes the records support, and writes them to `~/.sift/learned.md`. There are two kinds:

- **Rules**, for defects that authors kept fixing and Sift kept missing.
- **Stop flagging** notes, for kinds of findings that authors kept ignoring.

A suggestion must cite evidence from at least two PRs, or Sift drops it. Nothing in `learned.md` affects a review until you run `sift calibrate --apply`. That walks through each suggestion and adds the ones you accept to `~/.sift/review.md`. Rules go in as `##` rules, and notes go under a `# Not worth flagging` heading. Sift tells the judge about each suggestion you turn down, so it isn't suggested again.

Everything the command stores is under `~/.sift/calibration/`:

- `OWNER/REPO/<PR>.json`: one record per PR, replaced when the PR is calibrated again.
- `history.jsonl`: one line per run.
- `judge-cache.json`: the cached judge answers.
- `decisions.jsonl`: the suggestions you accepted or turned down.

Limits: only inline findings count, not the ones in a review's collapsed list. PRs Sift left no inline finding on are skipped. When the base branch was merged into the PR after review, the author's own follow-ups aren't read, because that diff mixes in other people's changes.

## Config reference

Every key is optional. Unknown keys are errors.

| Key | Default | Meaning |
| --- | --- | --- |
| `roles.finder` | `openai/gpt-6.3-astra` | Model that finds candidates. |
| `roles.verifier` | `anthropic/claude-sonnet-5-5` | Model that checks each candidate. |
| `roles.summarizer` | `anthropic/claude-haiku-5-5` | Model that writes the PR summary, judges the PR's risk level, and classifies a new push for approval reuse. |
| `review.type` | `standard` | `multi-agent` runs the orchestrated review on every PR, not only one with `orchestrate.label`. |
| `review.level` | `standard` | `quick` is one finder pass, `standard` two (plus one for `tests` when it is in `focus`), `deep` one per concern. |
| `review.max_inline_findings` | `5` | Cap on inline comments. Major and blocker findings always post inline and use up slots first. Minor and nit findings get what is left. |
| `review.min_severity` | `minor` | Lower findings never go inline. |
| `review.focus` | `[]` | What to review: `logic`, `security`, `concurrency`, `api_contract`, `tests`. Empty means the first four, and each `orchestrate.agents` entry keeps its own `concerns`. When set, it also narrows each agent's `concerns`, and an agent left with none sits the review out. Replaces `review.lenses`. |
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
| `budget.max_usd_per_review` | `1.0` | Spend cap for one review, finder included. Sift estimates the cost first and does not start a review over it. |
| `budget.max_override_usd` | `10.0` | The most a `/sift review --budget N` comment or a thumbs-up can allow for one run. |
| `explain.findings` | `true` | Lead each finding with a plain-English version and fold the technical detail. The verifier writes it in the call it already makes. |
| `explain.summary` | `true` | Open the review with what the PR does and why. One summarizer call per review. |
| `check.fail_on` | `blocker` | The check fails at this severity or above. `never` disables failing. |
| `orchestrate.label` | `sift:multi-agent` | The PR label that turns on the multi-agent review. `review.type: multi-agent` turns it on for every PR. |
| `orchestrate.max_usd_per_review` | `3.0` | Spend cap for one orchestrated review. The verifier's share is reserved first. |
| `orchestrate.max_files_per_task` | `25` | Files one task reads. A PR is split into areas, by top-level directory, to fit. |
| `orchestrate.agents` | `pr-agent`, `claude-code` | Who reviews: `harness` (`pr-agent`, `claude-code`, `codex`), `model` and `concerns` (`logic`, `security`, `concurrency`, `api_contract`, `tests`). Codex needs `openai/<model-id>`. Sift runs its commands in a sandbox that reads only the checkout and system tools, with no network and an empty environment, so a prompt-injected PR cannot make it read a key (a CI probe, `codex-sandbox.yml`, tests this on Linux). Sift also redacts known secrets from everything it posts. |
| `context.max_chars` | `8000` | The most outside context an orchestrated finder reads. |
| `context.providers` | `[pr-description]` | Where that context comes from: `pr-description`, and `jira` for the Jira tickets the PR links. |
| `context.jira_url` | none | Your Jira site, such as `https://acme.atlassian.net`. Required for `jira`. |
| `context.jira_projects` | `[]` | Project keys a ticket key must start with, such as `[PAY, CORE]`. Empty allows any key. |
| `risk.low` | `[]` | A PR is low risk only when every changed file matches one of these, such as `docs/**`, and the summarizer agrees. |
| `risk.high` | `[]` | Any changed file matching one of these, such as `billing/**`, makes the PR high risk. |
| `risk.approve_up_to` | `normal` | The highest risk level Sift may approve: `low` or `normal`. Sift never approves a high-risk PR. |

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
- The PR's risk is above `risk.approve_up_to`. A high-risk PR always needs a person, even when Sift finds nothing. If Sift approved an earlier push, it withdraws that approval.

A finding dismissed with 👎 does not count. Only users with write access count, and the PR author cannot dismiss a finding on their own PR.

### Risk levels

Every review labels the PR `sift:risk:low`, `sift:risk:normal` or `sift:risk:high`, and says why in the review's notes. Two things set the level, and the higher one wins:

- The path rules in `risk:`. Any file on a `risk.high` path makes the PR high. A PR whose files all sit on `risk.low` paths is low. Files that match neither count as normal.
- The summarizer, which reads the file names and the diff and answers low, normal or high. Like the re-approval check, it never sees the PR title or body. It is skipped when the path rules already say high.

So a PR is low risk only when the rules and the model agree. If the model gives no answer, or the diff is too large or binary to read whole, the PR is at least normal.

A person with write access can set the label by hand. Sift then uses that level and keeps that label as the PR's only risk label. The PR's author can only raise the level this way, never lower it, just as they cannot dismiss a finding on their own PR. Adding a label starts no review, so the new level applies from the next push or `/sift review`. If Sift cannot read who set a label, it keeps the label and uses the higher of it and its own level.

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

## Orchestrated review (`sift:multi-agent`)

For a PR that needs more eyes, add the `sift:multi-agent` label, or set `review.type: multi-agent` to run it on every PR. Sift then runs several reviewers in parallel on assigned concerns and areas, merges what they report, and sends it through the same verify, triage and cap steps as any review. PR-Agent and Claude Code run by default, and Codex when you list it. A PR without the label is reviewed exactly as before, unless `review.type` says otherwise.

- The whole review is capped at `orchestrate.max_usd_per_review` ($3). The verifier's share is reserved first. A reviewer task that cannot get at least $0.10 is skipped, and the review says it is incomplete.
- In the GitHub Action and in `sift review` without `--agent`, orchestrated runs bill API keys. `sift review --agent claude-code` runs them on your login instead, as one Claude Code reviewer per concern in `review.focus`, and the cap does not apply. In the workflow, set `agents: claude-code codex` (whichever you use) so the action installs those CLIs, and pass the keys: `anthropic-api-key` for Claude Code and `openai-api-key` for Codex. Each CLI sees only its own key. A missing CLI fails its task and the review says it is incomplete.
- The PR description is given to the reviewers as untrusted context, never to the approval check.
- Add `labeled` to the workflow's `pull_request` types to start a review when the label is added. The [example workflow](examples/workflow.yml) does, for this label only.
- Codex's sandbox is tested against the real CLI without a model (`codex sandbox`). Its review output has not been run against a live model. Git commands fail inside the sandbox because `.git/config` is denied; Codex reads files with `rg`, `grep` and `cat`.

## Providers

Models use [LiteLLM](https://docs.litellm.ai/) ids such as `anthropic/<model>`, `gemini/<model>` or `openai/<model>`.

- Anthropic, Gemini and OpenAI are the supported providers. The benchmark has run Gemini mappings; a live review on a real PR with Gemini or OpenAI is still to do.
- Other LiteLLM providers should work but are untested.
- The model ids in the examples are placeholders. Use ids your keys can call.

Sift pins PR-Agent to one exact version, because the JSON file it writes is the only contract between the two.

## Limitations

- GitHub pull requests only.
- Fork PRs are skipped. Reviewing them safely needs `pull_request_target`, which Sift does not support yet.
- Sift resolves a thread only when the verifier model quotes a line of the current code as proof of the fix. When it cannot tell, the thread stays open. It rechecks only threads whose file changed since the comment was made.
- There is no monthly cost cap in Sift. Set one on the provider account (see [Commands](#commands)).
- The default model pairing is a starting point. The [benchmark](benchmark/README.md) has compared Anthropic mappings on 50 PRs and found Sonnet finding with Opus verifying the best of them. Gemini Flash and Carbon mappings did no better at the same cost (see [the Gemini report](benchmark/reports/2026-12-12-gemini-25.md)). On the first 25 PRs, OpenAI's Astra finding found more (46% with Opus verifying and 45% with Sonnet, against 38%) at 1.3 to 1.5 times the cost, and all-Luna found 36% for $0.003 per PR (see [the OpenAI report](benchmark/reports/2026-12-12-openai-25.md)).
- A finding is recognized as a repeat by the code it quotes. If a push edits that line, a finding can post again.
- 👎 dismisses inline comments only, and only from users with write access who are not the PR author. Findings on lines outside the diff go into the review body and cannot be dismissed.
- The budget counts only calls that LiteLLM can price. The review names any model it could not price.
