# Sift architecture (v1)

Sift is a low-noise pull request reviewer. It wraps the PR-Agent CLI and adds the parts PR-Agent lacks: verification of each finding, dedupe, a hard cap on inline comments, and an admin-gated approval step. It runs as a GitHub Action, reviews GitHub pull requests only, and supports Anthropic, Gemini and OpenAI models.

## How a run works

```
event (pull_request | issue_comment "/sift review" | schedule: a thumbs-up on the over-budget comment)
  -> load      .sift.yml + REVIEW.md from the BASE branch, approval mode from SIFT_APPROVALS
  -> scope     skip drafts, bots, forks, ignored and generated files
  -> find      one harness task per lens group (PR-Agent `review`), plus a `rules` pass when REVIEW.md exists; publishing off
  -> context   the PR description and the issues it links, for the plain-English layer
  -> verify    one verifier call per candidate; evidence quote must exist in the file; plain-English version when explain.findings
  -> triage    merge duplicates, drop repeats of earlier Sift comments and 👎 ones, rank, cap
  -> threads   recheck Sift's earlier inline threads; resolve the fixed ones, reopen the ones that came back
  -> summary   one summarizer call for what the PR does and why, when explain.summary
  -> approve   policy check; on a new push, stateless reuse check of an earlier Sift approval
  -> publish   one GitHub review (inline findings + collapsed summary) and a `sift` check run
```

The core is pure functions over typed values. One shell module, `run.py`, does all GitHub and model I/O and calls the core in order.

A PR that carries the `sift:multi-agent` label swaps the `find` stage for the orchestrated finder, and `merge` is added between `find` and `verify`. See [Orchestrated review](#orchestrated-review).

## Seam with PR-Agent

Sift runs `python -m pr_agent.cli --pr_url <url> --json-output <file> review` as a subprocess, with settings passed as environment variables (`SECTION__KEY`). It never imports PR-Agent internals. It reads `review.key_issues_to_review`, `usage` and `coverage` from the JSON file. PR-Agent is pinned to an exact version because that JSON shape is the only contract.

Reviewers sit behind a small seam in `harness.py`. `plan_tasks(config, hidden)` turns the config into `ReviewTask`s: one per lens group (by `review.level`), plus a `rules` task when the base branch has a REVIEW.md. A task holds its `Concern`s (name and instructions, from the `CONCERNS` table), the REVIEW.md guidance, the hidden files and a deadline. A `Harness` runs one task for a PR and returns a `HarnessResult`: candidates, whether it completed, whether any chunk failed, unreviewed files and a `Charge`. The `Charge` (harness, model, tokens, usd, billing) is the harness's own price for its pass: PR-Agent prices tokens with LiteLLM (`usd` is None when the model has no known price), a coding agent reports its notional cost. `orchestrate(plan, pr, source, token)` takes `(harness, tasks)` pairs. It prepares one `Workspace` (the PR's diff and a checkout of its head) only if some harness has `needs_workspace`, shares it between all harnesses, deletes it afterwards, and runs every task in parallel. If the workspace cannot be prepared, those harnesses' passes fail and the others still run. The results fold into the frozen `FinderResult` (candidates, pass counts, one `Charge` per pass that spent anything) that `run` reads. `Candidate.lens` is the task name. A `Finder` is the callable `run` calls with what it has: `(pr, config, hidden, diff source, token)`.

`finder.py` holds the shared prompt and issue parsing (`candidate_from`, which also makes a path repository-relative and drops one outside the checkout) and `PrAgentHarness`, where one task is one PR-Agent subprocess. `agent_harness.py` holds `CodingAgentHarness` (see Local use with a coding agent).

```python
@dataclass(frozen=True)
class Concern: name: str; instructions: str
@dataclass(frozen=True)
class ReviewTask: concerns: tuple[Concern, ...]; guidance: str; timeout_s: float; hidden: tuple[str, ...]
@dataclass(frozen=True)
class Charge: harness: str; model: str; prompt_tokens: int; completion_tokens: int; usd: float | None; billing: Billing
@dataclass(frozen=True)
class Workspace: root: Path; diff: str
class Harness(Protocol):
    name: str; model: str; billing: Billing; needs_workspace: bool
    async def review(self, task: ReviewTask, pr: PullRequestFacts, workspace: Workspace | None) -> HarnessResult: ...
Finder = Callable[[PullRequestFacts, SiftConfig, tuple[str, ...], DiffSource, str], Awaitable[FinderResult]]
```

`backend.py` builds one `Backend(name, model_factory, finder, billing)` from `--agent`. The API backend is PR-Agent with LiteLLM. Each coding agent in `AGENTS` gives one more. `run` takes the backend, so it has no branch on which agent runs.

Settings Sift forces on every run:

| Setting | Value | Why |
| --- | --- | --- |
| `CONFIG__PUBLISH_OUTPUT` | `false` | Sift publishes, not PR-Agent |
| `CONFIG__USE_REPO_SETTINGS_FILE` | `false` | a PR must not change its own review through `.pr_agent.toml` |
| `CONFIG__USE_GLOBAL_SETTINGS_FILE` | `false` | same |
| `CONFIG__ENABLE_AUTO_APPROVAL` | `false` | approval belongs to Sift's admin gate |
| `CONFIG__MODEL` | `roles.finder` | the finder role |
| `CONFIG__FALLBACK_MODELS` | `[]` | a silent model swap would void the benchmark |
| `PR_REVIEWER__PERSISTENT_FINDING_STATE` | `false` | Sift is stateless |
| `PR_REVIEWER__MIN_FINDING_CONFIDENCE` | `1` | makes the model rate each finding |
| `PR_REVIEWER__EXTRA_INSTRUCTIONS` | lens text + noise rules + REVIEW.md, or the rules-pass text + REVIEW.md | narrows each pass |

## Domain types (`domain.py`)

Each stage produces a new type instead of filling optional fields on one shared record, so a value that has not been verified cannot be ranked or posted.

```python
class Severity(IntEnum): NIT=1; MINOR=2; MAJOR=3; BLOCKER=4
class Category(StrEnum): LOGIC, SECURITY, CONCURRENCY, API_CONTRACT, PERFORMANCE, DATA_LOSS,
                         ERROR_HANDLING, STYLE, NAMING, DOCS, TESTS, SPECULATIVE, RULE
DEFAULT_OFF: frozenset[Category] = {STYLE, NAMING, DOCS, TESTS, SPECULATIVE}

@dataclass(frozen=True)
class Span: path: str; start: int; end: int            # 1-based, start <= end

@dataclass(frozen=True)
class Candidate:                                       # finder output
    span: Span; title: str; body: str; lens: str
    finder_confidence: int | None; suggestion: str | None

@dataclass(frozen=True)
class Confirmed:
    severity: Severity; category: Category; confidence: float  # 0..1
    evidence: str                                      # a line proven to exist in the file
    reason: str
    rule: str | None = None                            # the REVIEW.md rule it cites, checked against the file

@dataclass(frozen=True)
class Rejected:
    kind: Literal["refuted", "unsure", "out_of_scope", "error", "budget"]; reason: str

Verdict = Confirmed | Rejected

@dataclass(frozen=True)
class Verified: candidate: Candidate; verdict: Verdict

@dataclass(frozen=True)
class Finding:                                         # a confirmed, deduped, scored finding
    candidate: Candidate; confirmed: Confirmed
    fingerprint: str; score: float; also_found_by: tuple[str, ...]

@dataclass(frozen=True)
class Triage:
    inline: tuple[Finding, ...]       # every major/blocker, then lower severities up to review.max_inline_findings
    summary: tuple[Finding, ...]      # confirmed but over the cap or under min_severity
    repeats: int; dismissed: int; rejected: int
```

## Approvals (`approval.py`)

The mode comes from the Actions variable `SIFT_APPROVALS`, never from a repo file, so a PR author cannot change it. Any value other than `observe` or `on` means `off`.

```python
class Mode(StrEnum): OFF, OBSERVE, ON

@dataclass(frozen=True)
class PolicyResult: passed: bool; reasons: tuple[str, ...]  # reasons it failed, empty if passed

def evaluate_policy(pr: PullRequestFacts, files: Sequence[str], triage: Triage,
                    policy: ApprovalPolicy, bot_login: str, coverage: Coverage,
                    still_open: Mapping[str, Severity] | None = None) -> PolicyResult
```

The policy fails when any of these hold: a finding at `approval.max_severity` or above survived, or an earlier one is still open (see Earlier threads); lines changed exceed `max_lines_changed`; a file is outside `allowed_paths`; a file matches a protected path (built-in list plus the repo's own); the author is not in `allowed_authors`; a required label is missing; the author is Sift's own bot; the review was incomplete (a finder pass failed, files went unreviewed, or the budget ran out).

### Approval across pushes

Sift marks its approving reviews with `<!-- sift:approval sha=<commit> -->`, so it can find its last approval without storing state.

```python
class Intent(IntEnum): IDENTICAL=0; SAME_INTENT=1; SMALL_EXTENSION=2; NEW=3

@dataclass(frozen=True)
class ReuseFacts: diff: Intent; review_passed: bool

def parse_reuse_rule(text: str) -> Callable[[ReuseFacts], bool]   # e.g. "diff <= same_intent AND review = pass"
```

The approval action is one sum type, decided by a pure function:

```python
Action = Approve(reason) | KeepApproval(reason) | Dismiss(review_id, reason)
       | WouldApprove(reason) | WouldNotApprove(reasons) | Nothing
def decide(mode, policy: PolicyResult, prior: PriorApproval | None, reuse: ReuseOutcome | None) -> Action
```

Rules:

1. Mode `off`: `Nothing`. Mode `observe`: `WouldApprove` or `WouldNotApprove`, and no GitHub approval.
2. Mode `on`, no earlier Sift approval: `Approve` if the policy passes, otherwise `WouldNotApprove`.
3. Mode `on`, an earlier Sift approval on another commit:
   - If the approved commit is gone (force-push or rebase), `Dismiss`.
   - Compare the PR diff at the approved commit with the PR diff at the new head (both against the merge base). Identical text gives `Intent.IDENTICAL` with no model call.
   - Otherwise ask the summarizer model to classify the change between the two commits, from the diffs only. The PR title, body and commit messages are never sent, because an author could word them to steer the answer.
   - A missing or unreadable model answer counts as `NEW`.
   - If the reuse rule passes, `KeepApproval` (and re-submit the approval if GitHub dismissed it as stale). If it fails, `Dismiss`. Sift does not approve a fresh head after a failed reuse check; a person approves it.
4. If submitting an approval fails (for example the token lacks permission), Sift reports `WouldApprove` with the error instead.

## Identity

The Action signs in as a GitHub App when `app-id` and `app-private-key` are set, using `actions/create-github-app-token`. Without them it falls back to `GITHUB_TOKEN`, which can approve only if an admin enables "Allow GitHub Actions to create and approve pull requests". The bot login (`<app-slug>[bot]` or `github-actions[bot]`) is passed to Sift so it never approves its own PRs.

## Modules

| Module | Owns | Pure |
| --- | --- | --- |
| `domain.py` | types above | yes |
| `config.py` | parse `.sift.yml` into frozen config; reject unknown keys | yes |
| `globs.py` | gitignore-style matching | yes |
| `scope.py` | skip decision, reviewable files, and the files the finder may read | yes |
| `mechanical.py` | fixed rules for files that were only renamed or changed only in whitespace | yes |
| `estimate.py` | the review's cost, estimated from patch size before any model runs | yes |
| `harness.py` | `Harness` seam, `Charge`, `Workspace`, `ReviewTask`, concern table, `plan_tasks`, `orchestrate`, `FinderResult` | yes |
| `plan.py` | `plan`: single or orchestrated, the agents' tasks split by area | yes |
| `budget.py` | the verifier's reserve and the finder pool's grants | yes |
| `merge.py` | `merge_candidates`: fold reports of one cause before verification | yes |
| `orchestrator.py` | builds a harness per agent, meters each task, tags `found_by` | boundary |
| `finder.py` | `PrAgentHarness`, shared prompt, `candidate_from` | boundary |
| `agent_harness.py` | `CodingAgentHarness`, its schema and prompt, `agent_finder` | boundary |
| `agents.py` | `AgentCli`, `AgentSpec` table, `run_agent`, reply parse, `AgentModelClient`, the Claude Code and Codex CLIs | boundary |
| `backend.py` | `Backend`: finder, model factory and billing for `--agent` | boundary |
| `workspace.py` | throwaway checkout of the PR head | boundary |
| `llm.py` | LiteLLM calls, JSON extraction, per-review budget | boundary |
| `verify.py` | verifier prompt and verdict parse into `Verdict` | prompt + parse pure |
| `context.py` | `ContextProvider` seam, `ContextItem`, the fenced prompt block; `PrDescription` reads the PR text and linked issues | boundary |
| `explain.py` | plain-English prompts, the explanation parse, and the PR summary call | prompt + parse pure |
| `triage.py` | dedupe, fingerprints, rank, cap | yes |
| `threads.py` | earlier Sift threads: recheck prompt and parse, the plan to resolve, reopen or keep | yes |
| `approval.py` | policy, reuse rule, intent prompt, `decide` | yes except the intent call |
| `render.py` | review body, inline comments, check run text | yes |
| `github.py` | the REST and GraphQL calls Sift makes | boundary |
| `run.py` | the one orchestration shell | no |
| `__main__.py` | read the Actions event and env, or the `review` and `report` commands; call `run` | boundary |

## Orchestrated review

Opt-in: the label in `orchestrate.label` (default `sift:multi-agent`) turns it on for one PR, and `review.type: multi-agent` for every PR. Every other PR gets the single review, with the same tasks, prompts, record and body as before.

`plan(pr, finder_files, cfg, context, team=...)` returns a `Plan(mode, assignments, reason)`. The team is the backend's: `orchestrate.agents` on the API backend, and on a coding agent's login (`--agent claude-code`) one agent per concern in `review.focus`, plus one with the `rules` concern when there is guidance, all on that login and its `roles.finder` model. A backend with no team cannot orchestrate. Single mode holds exactly the tasks `plan_tasks` builds. Orchestrated mode gives each team entry its concerns, narrowed to `review.focus` when that is set (an entry left with none is dropped) (`logic`, `security`, `concurrency`, `api_contract`, `tests`; a `pr-agent` entry with none keeps the lens tasks) and cuts the files into areas of at most `max_files_per_task`: one per top-level directory, small directories packed together, a large one numbered in parts. A task hides every changed file outside its area. The plan's mode and reason go in the run record (`orchestration`, omitted for a single review) and the review footer.

```
plan -> orchestrator -> [MeteredHarness(PR-Agent | Claude Code | Codex)] x tasks, in parallel
     -> merge_candidates -> verify -> triage -> the usual pipeline
```

**Context.** A `ContextProvider` returns `ContextItem(source, key, title, body, url, role)`. Providers run in parallel with a timeout, and one that fails is logged and adds nothing. `render_context` joins the items, requirements first, into one block inside a random fence, capped at `context.max_chars`, and states that the text is untrusted. The block goes into the finder prompts of orchestrated tasks. It never goes into the approval's intent check, which takes no context. The providers are `pr-description` and `jira`. `jira` (`jira.py`) finds ticket keys in the PR's title, description and branch name, filtered by `context.jira_projects`, and reads at most three through Jira's REST API v2 with `JIRA_API_TOKEN` (Basic with `JIRA_EMAIL` on Cloud, Bearer otherwise). Its tickets are `requirements`. `run` also fetches them for a single review, and `tickets_text` adds them to the verifier and summarizer context of every review. No agent gets Jira tools or the token: `OTHER_SECRETS` is stripped from every agent and from PR-Agent.

**Merge.** `merge_candidates` runs before the verifier, with the same `same_cause` test triage uses (lines within three of each other in one file, then the same evidence or alike words). The most confident report leads. Its span is what the verifier reads, the others' spans become `related`, and every reviewer joins `found_by`. Agents may also list `related` locations themselves (`ORCHESTRATED_SCHEMA`). The verifier prompt gets a window for up to three related spans, and the evidence quote may come from the candidate's file or a related span's file. A single review is not merged here, so its candidates are unchanged.

**Budget.** The review's limit is `orchestrate.max_usd_per_review` (a `/sift review --budget N` can lower it). `budget.py` reserves the verifier first: the most findings the tasks can report times `VERIFIER_CALL_USD` ($0.03, a Sonnet-class call), never more than half the limit. The rest is the finder pool. Each task, when it starts, is granted an even share of what the pool still has. Claude Code runs with `--max-budget-usd <grant>`. PR-Agent and Codex cannot be capped, so they are charged after, and their overspend shrinks the grants of tasks that start later. At most `MAX_PARALLEL_TASKS` run at once, so some tasks do start later. The reserve is never lent to a finder. A task whose grant is under $0.10 is skipped and the review is marked incomplete. A harness billed to a subscription is neither granted nor counted. A task with no CLI installed fails with a log line, and the review is marked incomplete.

**Agents.** Claude Code and Codex are `AgentCli`s run with their own provider key only (`api_env`): other providers' keys, routes that would bill another account and GitHub tokens are removed. Codex runs `codex exec --json --output-schema <file> --ignore-user-config --skip-git-repo-check -c <override>... -m <model> -C <checkout> -` with the prompt on stdin and a fresh `CODEX_HOME`, so the runner's `~/.codex` is never read. It sends the answer as the last `agent_message` item and its usage in `turn.completed`, priced through LiteLLM. Its output schema is made strict (every property required, optional ones nullable). The `-c` overrides (`CODEX_SANDBOX_CONFIG` in `agents.py`) set a permission profile, which replaces `--sandbox`: commands the model runs read only `:minimal` (system libraries and tools) and the checkout, `.git/config` is denied, the network is off, and `shell_environment_policy` gives them only PATH, HOME and LANG. On Linux Codex uses bubblewrap, which also gives them their own PID namespace, so `/proc/<pid>/environ` of Sift and Codex does not exist for them. Codex itself keeps its API key, and git commands fail in the checkout. `.github/workflows/codex-sandbox.yml` runs `codex sandbox` (no model) with the same overrides, printed by `python -m sift.agents --print-codex-sandbox-args`, against dummy secrets on `ubuntu-latest`. It fails if any probe of `/proc/*/environ`, `~/.gitconfig`, `.git/config`, the environment or the network shows a secret, or if reading and searching the checkout fails. Codex 0.177.3 is the tested version. Sift also redacts known secrets from all model text before posting (see below). Its review output has not been run against a live model.

## Deferred from v1

- The monthly cost cap (needs state across runs). The per-review cap ships.
- Fork PRs through `pull_request_target`.

## Earlier threads (`threads.py`)

On each run Sift reads its own inline review threads through GraphQL and decides what to do with each. A thread is Sift's when its first comment is one of the bot's review comments and carries a `<!-- sift:fp=... -->` marker.

```python
@dataclass(frozen=True)
class EarlierThread:
    thread_id: str; comment_id: int; fingerprint: str; severity: Severity   # severity from the "**Major** ·" badge
    path: str; line: int; commit: str; finding_text: str; diff_hunk: str      # unreadable badge -> BLOCKER
    state: Literal["open", "resolved_by_sift", "resolved_by_person", "resolved_ignored"]

Recheck = Fixed(reason, evidence) | StillPresent(reason) | Unclear(reason)
ThreadAction = Resolve(thread, reply) | Reopen(thread, reply)
@dataclass(frozen=True)
class ThreadPlan: actions: tuple[ThreadAction, ...]; still_open: tuple[EarlierThread, ...]; fixed: int
def plan(threads, refound: set[str], rechecks: Mapping[str, Recheck], head_sha: str) -> ThreadPlan
```

A resolved thread is `resolved_by_person` when a user with write access who is neither the PR author nor Sift resolved it. That is a dismissal, like a 👎: its fingerprint joins the `dismissed` set and nothing blocks. A thread resolved by the PR author, or by a user without write access, is `resolved_ignored`. It still counts for approval, so an author cannot silence a finding that blocks their own PR. Sift does not touch it.

Rules in `plan`:

1. `resolved_by_person`: skipped.
2. `resolved_by_sift`: if the finder found it again this run, Sift unresolves it, replies "This is back in `<sha7>`." and counts it as open. Otherwise it is left alone and does not count.
3. `open` or `resolved_ignored`, found again this run: still open, no action, no model call.
4. `open` or `resolved_ignored`, not found again: the recheck decides. `Fixed` resolves an `open` thread with the reply "Fixed as of `<sha7>`: `<reason>`" (a `resolved_ignored` thread only stops counting). `StillPresent`, `Unclear` and no recheck leave it open, with no reply.

Which threads get a recheck: those whose file appears in `compare(thread.commit, head)`. If the thread was made on the head commit, nothing changed and it is not rechecked. If GitHub cannot compare (the commit is gone after a force-push), it is rechecked. A file missing at the head counts as fixed without a model call, unless the compare diff shows it renamed.

The recheck is one `verifier` role call per thread, charged to the review budget. The prompt holds Sift's earlier text, the code as it was (`diff_hunk`), and the current file (whole if up to 300 lines, else a numbered window of 60 lines each side). The code and the finding are untrusted. The answer is `{"status": "fixed"|"present"|"unsure", "evidence", "reason"}`, and `fixed` counts only when the evidence line exists in the current file. A budget error or any failed call is `Unclear`.

Approval counts each earlier finding once, by fingerprint: the threads still open, plus the findings the finder raised again (their severity is fresh). Both count against `approval.max_severity`, so an earlier blocker blocks approval even if this run's finder missed it. If GraphQL cannot be read, the review is marked incomplete ("earlier review threads could not be read") and approval fails safe. `check_output` is unchanged.

Replies pass through the same cleaning as other model text, so they cannot ping people or forge hidden markers. Sift applies thread actions before it posts the review, and logs a warning and goes on if one fails. A dry run computes the plan and applies nothing.

### The newest review is the only one to read

Each review lists every open finding under "N open finding(s) to address": the new ones it posts inline, then each earlier finding still open, linked to its inline thread (`<pr url>#discussion_r<comment id>`). Findings found again with no thread of their own are listed too. Open earlier findings are not reposted, so a finding keeps one thread and its discussion.

After the new review is posted, Sift minimizes its own earlier reviews with the `OUTDATED` classifier and the first comment of each thread it just resolved with `RESOLVED`, through GraphQL `minimizeComment`. It never touches anyone else's reviews or comments. A failure is logged and does not fail the run. A dry run hides nothing.

GitHub lets a token resolve a review thread only with `contents: write`; `pull-requests: write` alone answers "Resource not accessible by integration" (seen in a live run with `GITHUB_TOKEN`). With `contents: read`, a fixed thread stays open, it no longer counts for approval, and the review says "fixed, but Sift could not resolve their threads".

## Usage tracking

Every run leaves a small JSON record of what it did and what it cost. A weekly report adds those records up. There is no server or database: GitHub keeps the records as workflow artifacts.

### Per-run record (`usage.py`)

```python
Role = Literal["finder", "verifier", "summarizer"]

@dataclass(frozen=True)
class RoleUsage: model: str; calls: int; prompt_tokens: int; completion_tokens: int; usd: float

@dataclass(frozen=True)
class RunRecord:                          # schema_version 1, serialized with to_json()/from_json()
    schema_version: int
    sift_version: str
    repository: str; pr_number: int; head_sha: str
    trigger: Literal["pull_request", "comment", "cli"]
    started_at: str; finished_at: str     # ISO 8601, UTC
    outcome: Literal["reviewed", "skipped", "error"]
    skip_reason: str | None
    files_reviewed: int
    candidates: int; confirmed: int
    posted_inline: int; in_summary: int; repeats: int; dismissed: int
    rejected: Mapping[str, int]           # by RejectKind
    incomplete: tuple[str, ...]           # Coverage.problems
    usage: Mapping[str, RoleUsage]        # keyed by role, or "role:model/billing" when a role has several rows
    total_usd: float                      # real spend: rows billed to an API key
    approval_mode: str; approval_action: str; approval_reason: str | None
    check_conclusion: str | None
    dry_run: bool
    threads_resolved: int = 0             # earlier threads Sift resolved as fixed (0 on a dry run)
    threads_still_open: int = 0           # earlier findings still counting for approval
    subscription_usd: float = 0.0         # notional spend: rows a subscription paid for
```

`RoleUsage` is (model, calls, prompt tokens, completion tokens, usd, billing); a `subscription` row's usd is what the tokens would cost on the API.

Records written before the two thread counts existed still parse, with both counts 0. Records written before `billing` existed parse with `subscription_usd` 0 and every usage row `api`.

`Budget` owns the accounting: each charge names its role, model, tokens, cost and billing, so the limit and the record read one ledger with one row per (role, model, billing). Only `api` rows count against the limit and in `total_usd`; `subscription` rows are notional and never stop a call. `run` skips the pre-run estimate when the backend's billing is `subscription`. `run` returns the record in `RunResult`; it is built by a pure function from the run's values.

`__main__` writes the record to `SIFT_RECORD_PATH` (default `$RUNNER_TEMP/sift-run.json`) and appends a short markdown table to `$GITHUB_STEP_SUMMARY`. A crash still writes an `error` record before the exit code. The action uploads the file as the artifact `sift-run-<pr>-<run id>-<attempt>`, kept for `record-retention-days` (default 90).

### Weekly report (`report.py`, `sift report`)

`sift report --repo owner/name --days 7` lists the repository's `sift-run-*` artifacts created in the window, downloads each, parses it with `RunRecord.from_json` (unknown schema versions and unreadable files are counted, not fatal), and prints one markdown report:

- Totals: runs, PRs reviewed, skipped and errored runs, findings posted inline, incomplete reviews, total cost.
- Cost and tokens per role and model.
- Approval actions by kind.
- One row per PR: runs, findings posted, cost, last approval action.

Aggregation is a pure function over `Sequence[RunRecord]`; only artifact listing and download touch the network. `examples/report-workflow.yml` runs it weekly and writes the report to the job summary.

## Local use with a coding agent

`sift review PR_URL [--agent claude-code] [--post] [--budget N]` reviews a PR from a developer's machine, with no Action and, with `--agent`, no API key. It prints the review and posts nothing unless `--post` is given. The GitHub token is `GITHUB_TOKEN`, or else `gh auth token`; the Actions entry point needs `GITHUB_TOKEN`.

`agents.py` defines `AgentCli`, one coding agent on one model: `explore(prompt, system, schema, cwd)` reads a checkout with read-only tools and answers in a JSON schema, and `complete(prompt, system)` answers with no tools. Each agent in `AGENTS` has an `AgentSpec`: how to start its `AgentCli` on a model, which of its models stands in for a Sift model id (`anthropic/claude-x` becomes `claude-x`; any other id becomes the agent's default for the role, said once per run by the caller that holds the `warned` set), and which environment variables would route it to a billed account (`metered_env`). `run_agent` is the shared subprocess runner: it strips `ANTHROPIC_API_KEY`, `GITHUB_TOKEN`, `GH_TOKEN`, `GH_ENTERPRISE_TOKEN`, `OPENAI_API_KEY` and `GEMINI_API_KEY` from the env, turns a timeout, a start failure or a nonzero exit into an `AgentReply` with `error` set, and kills the child on a timeout or a cancellation. Codex CLI or Gemini CLI would be one more `AgentSpec`.

```python
@dataclass(frozen=True)
class AgentReply: structured: dict | None; text: str; prompt_tokens: int; completion_tokens: int
                  notional_usd: float | None; error: str | None
```

For Claude Code every run passes `--setting-sources ""`, `--strict-mcp-config`, `--disable-slash-commands`, `--no-session-persistence`, `--permission-mode dontAsk` and `--restricted`, so nothing in the checkout or the user's setup changes the run and file reads stay inside the checkout. The prompt goes on stdin. `sift review --agent` refuses to start when a `metered_env` variable is set, since the run would bill that account and not the login.

The pipeline is unchanged; `run` gets the agent's `Backend`.

- `agent_finder` returns a `Finder` that runs one `CodingAgentHarness` pass per `ReviewTask`. `orchestrate` supplies the workspace: it fetches the PR head (`git init`, `git fetch --depth 1` of the head sha) into a temp dir off the event loop, with the token only in `GIT_CONFIG_*` env vars, and deletes it afterwards. The prompt holds the noise rules, the task's concerns, REVIEW.md guidance and the diff, with the hidden files left out. A diff over `MAX_DIFF_CHARS` is cut at a file boundary and the files left out are listed so the agent reads them from the checkout. The diff sits between lines named with a random per-run token, since the PR's author controls the diff's text. The answer schema is a flat `{"issues": [...]}`; `candidate_from` reads each entry, and the harness applies the per-task finding cap once.
- `AgentModelClient` answers each verifier and summarizer call with one no-tools completion, charged as a `subscription` row. `verify` and the thread recheck already bound concurrency with `MAX_CONCURRENCY`.

The agent reports a list-price cost per run (`total_cost_usd`). The login pays a subscription, so the charges are `subscription` rows: they never stop the run, and the cost line gives real spend and notional subscription cost as two figures. A local run writes its record to `SIFT_RECORD_PATH`, or else `~/.cache/sift/`.

## Benchmark (`benchmark/`)

A dev-only package, not shipped in the wheel. `cases.py` picks PRs with planted bugs from Qodo's PR-Review-Bench, `runner.py` runs `run()` in dry-run mode once per role mapping and PR, and `score.py` matches findings to the known bugs with a judge model. `run()` returns the verified candidates and the triage in `RunResult` so the runner can see what each stage kept. See `benchmark/README.md`.
