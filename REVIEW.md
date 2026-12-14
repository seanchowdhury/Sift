<!--
Team rules for Sift's reviews of this repository. Sift reads this file from the PR's base branch.

Write each rule as a `##` heading that names it, then a sentence or two saying what the code must do and
where. Sift labels a finding with the heading ("Rule: <heading>"), so keep headings short and unique.
A good rule can be checked by reading the diff: name the files or code it covers and the thing to look for.

Rule findings have their own inline cap (`review.max_rule_findings`) and never block approval or fail
the check unless `.sift.yml` sets `review.rules_block: true`.

HTML comments like this one are notes for people. Sift strips them before the models see the file.
-->



# Python

## Parse external data at the boundary
JSON from PR-Agent, GitHub and model answers is checked with `isinstance` or a parse function before use. Code must not index into it (`data["key"]`) or trust its types without a check.

## Model text is untrusted
Any text a model wrote that ends up in a GitHub comment, review or check goes through `render.clean()`. Model text must never be placed inside a `<!-- sift:... -->` marker.

## No silent broad excepts
`except Exception` or a bare `except` must log the error and turn it into a visible outcome, such as a `Rejected` verdict or a coverage problem. It must not `pass` or return a value that looks like success.

## A model answer cannot loosen blocking on its own
A name or label a model cites, such as a REVIEW.md rule, is matched exactly against a parsed list, never with a substring check against free text. A verdict that makes a finding non-blocking must also depend on where the finding came from, such as the finder pass that raised it, and not on model text alone.

## I/O stays in the shell modules
Only the boundary modules `run.py`, `github.py`, `llm.py`, `finder.py`, `agent_harness.py`, `agents.py`, `workspace.py`, `backend.py`, `calibrate.py` and `__main__.py` may call the network, start subprocesses, touch the filesystem outside the cache or read environment variables. Other modules in `src/sift/` take what they need as arguments.

## Domain values are frozen dataclasses
A new type that crosses a module boundary is a `@dataclass(frozen=True)`. Code must not mutate a value after a pipeline stage returns it.

## No blocking calls in async code
Inside an `async def`, file reads, GitHub calls and other blocking work run through `asyncio.to_thread` or an async client.

## Every config option is validated and documented
A new `.sift.yml` key is parsed in `config.py` with a type check that raises `ConfigError`, and appears with its default and a one-line comment in `examples/.sift.yml`.

## Tests use fakes, not the network
New tests use `tests/fakes.py` and `tests/fake_github.py`. A test must not call a real model, GitHub, or any other network service.

## PR-Agent stays pinned exactly
`pr-agent` in `pyproject.toml` keeps an exact `==` version, because its JSON output is Sift's only contract with it.

# CI

## Coding agents run confined, and a probe proves it
A harness that runs a coding agent CLI on PR content must keep the agent's tool commands from reading secrets: process environments, the home directory, tokens in `.git/config`, and the network. A CI workflow must plant fake secrets and show the agent's sandbox cannot read them, using the same settings Sift passes. The agent CLI's version is pinned exactly in `action.yml`, to the version that probe tests.

## Third-party actions are pinned
Every `uses:` in `.github/workflows/` and `action.yml` names a version tag or a commit SHA. It never names a branch such as `@main` or `@master`.

## Workflows declare least-privilege permissions
Each workflow sets `permissions:` at the top level or per job and grants only the scopes its steps use. `write-all` is not allowed.

## Untrusted event text goes through env
A `run:` step must not interpolate `${{ github.event.* }}` fields a user controls (titles, bodies, comments, branch names) into the script. Pass them as `env:` variables and quote them in the shell.

## Jobs have a timeout
Every job sets `timeout-minutes`, so a hung model call cannot burn hours of runner time.

<!--
Example: how a team would write domain-driven design rules. Copy, adapt the paths, and remove the comment.

## Domain layer has no infrastructure imports
Files under `src/orders/domain/` must not import from `src/orders/infrastructure/`, an ORM, an HTTP client
or a message bus. The domain depends only on itself and the standard library.

## Aggregates change only through their own methods
Code outside an aggregate (`Order`, `Invoice`) must not set its attributes or edit its child collections
directly. It calls a method on the aggregate root, which enforces the invariants.

## One aggregate per transaction
An application service in `src/orders/application/` saves at most one aggregate per unit of work.
Changes to other aggregates happen through domain events.

## Repositories exist only for aggregate roots
A new repository class must load and save an aggregate root. There are no repositories for child entities
or value objects.

## Value objects are immutable
Classes in `src/orders/domain/values/` are frozen dataclasses and are compared by value, not by id.

## Use the ubiquitous language
New domain classes and methods use the terms in `docs/glossary.md`. A PR must not introduce a second name
for a concept the glossary already names.
-->
