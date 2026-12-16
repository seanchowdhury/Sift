# Sift

## Reflect at the end of every task

When a task is done (the change is verified, and the PR is open or the answer is given), run pstack's reflect skill before you end the turn. Invoke it with the Skill tool as `pstack:reflect` (the slash command is `/pstack:reflect`). Do not wait to be asked.

Present its Accepted, Rejected and Backlog lists and wait for approval. Edit nothing until the user approves.

Route each approved edit by who it helps:

- **Sift-specific lessons** go in this repo: this `CLAUDE.md`, or a skill under `.claude/skills/<skill>/`. Commit them on the task's branch so they travel with the code to every machine.
- **Never edit the installed plugin** under `~/.claude/plugins/` (`cache/` or `marketplaces/`). Updates overwrite it.
- **General pstack lessons** that would help any repo: do not edit them anywhere. List them under a "For the pstack fork" heading in your reply, with the skill name and the proposed change, so they can be carried to a fork of pstack-claude.

Skip reflect only for a one-line answer or when the user says to skip it.

## Work in your own worktree

Several Claude sessions work in `~/Projects/pr-reviewer` at once. A branch switch in another session carries your uncommitted edits onto its branch, and they can be lost. Before you edit anything, make a worktree inside the checkout with `git worktree add .claude/worktrees/<topic> <branch>` and work there.

## Before you push

Read `REVIEW.md` and check your new code against each rule. Sift's own review applies those rules to every PR here, and agents keep breaking the same few, such as blocking GitHub calls inside async code, broad excepts that only log, and model or GitHub JSON used without an `isinstance` check.

Then check the PR is still open with `gh pr view <n> --json state`. If it has merged, the new commits will not reach main through it, so open a new PR for them. Push them to a fresh `claude/<topic>-<timestamp>` branch cut from main. Don't restart the merged branch under its old name, because that needs a force-push, which auto mode blocks.

## Testing a Sift change live (only when asked)

Do this only when the user asks for a live test. It is not part of the normal flow for a PR.

The Sift workflow runs `uses: ./`, so a PR runs its own copy of Sift. A PR opened into a feature branch therefore runs that branch's unmerged code against real GitHub, with the real token.

1. Branch off the feature branch and add a small throwaway file with a few planted bugs.
2. In that branch's `.github/workflows/sift.yml`, set `approvals: 'observe'`, so the review reports the approval decision without approving.
3. Open a PR with the feature branch as its base, titled "do not merge", and wait for the Sift run.
4. Read the result: `gh api repos/<owner>/<repo>/pulls/<n>/comments` for inline findings, and a GraphQL `reviewThreads` query for each thread's resolved state and replies.
5. Push fixes in steps and check each run does what the change promises.
6. Close the PR (never merge it) and remove its worktree.

Each push costs a few cents of model credit and about 2 minutes.

## Running Sift on a Claude Code login from inside Claude Code

`--agent claude-code` refuses to run while `ANTHROPIC_BASE_URL` is set, and a Claude Code session sets it. Prefix the command with `env -u ANTHROPIC_BASE_URL` so the agent runs on the user's login.

## Running the tests

The `Tests` workflow runs `ruff check`, `ruff format --check`, `mypy` and `pytest` on every PR. To run them locally, make a
virtualenv outside the repo (the session scratchpad works) and install Sift with its dev tools:

```bash
python3 -m venv <venv>
<venv>/bin/pip install -e ".[dev]"
<venv>/bin/ruff format .
<venv>/bin/ruff check .
<venv>/bin/mypy
<venv>/bin/pytest -q
```

Keep `".[dev]"` quoted. In zsh, an unquoted `$dir[dev]` reads as an array index.

Always make this virtualenv. Never search the disk for an existing `ruff` or venv: a search from `/` or `~` on a Mac opens privacy prompts for the user.

A new model call in `run` changes the call counts and costs that `test_run`, `test_run_threads`, `test_bench_runner` and `test_explain` assert. Teach `verifier_by_title` in `tests/fake_github.py` to answer the new prompt, and update those counts in the same change.

When a test checks which model an agent ran, set a model that is not that agent's default for the role. Otherwise the test still passes when Sift ignores the config, because the agent falls back to the same model.

## Before a paid benchmark run

1. When a change adds a provider or new models, call PR-Agent once on each new model with an invalid key and `CONFIG__NUM_RETRIES=0`, as the finder does. Any error other than an authentication error is a bug to fix first. A request parameter one model accepts, another can reject, so checking the cheapest model is not enough.
2. Run each new mapping with `--limit 1` before the full run (a workflow dispatch with `limit` set to 1). The `benchmark:smoke` label runs only `sonnet-opus`. A missing key, an account with no credits or a low rate limit then costs cents instead of a full run.
3. In those smoke results, check that each mapping ran what its name says. Count the finder calls per PR in its result files (`cost` rows whose role starts with `finder`), for example 4 PR-Agent passes for a deep mapping. A mapping that silently falls back to the defaults otherwise costs a full run before anyone notices.
4. Set `max_usd` to at least 1.5 times the estimate, and never below the number of reviews running at once times each review's cap. The runner reserves a review's whole cap while it runs, so a lower limit stops reviews before the estimate is spent.
5. When the approved budget is too small for that rule, start one dispatch per mapping and add up what each run spent before you start the next. Each run reports its review and judge spend in its log. A later dispatch on the same branch reuses earlier results, so a review the cap stopped runs in the next dispatch. Keep the total, judge included, under the approved amount.
