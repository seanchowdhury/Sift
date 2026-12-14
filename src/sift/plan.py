"""Who reviews what: the pure decision between today's single review and an orchestrated one.

A PR gets the orchestrated finder when it carries the configured label or `review.type` is `multi-agent`. The plan
then gives each agent the concerns it shares with `review.focus`, split into tasks by area (top-level directory) so
no task reads more than `max_files_per_task` files. Every other PR keeps exactly the tasks `plan_tasks` builds.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Literal

from sift.config import AgentConfig, SiftConfig
from sift.domain import PullRequestFacts
from sift.harness import CONCERNS, TASK_TIMEOUT_S, ReviewTask, guidance_text, plan_tasks

ROOT_AREA = "(root)"

PlanMode = Literal["single", "orchestrated"]


@dataclass(frozen=True)
class Assignment:
    agent: AgentConfig
    tasks: tuple[ReviewTask, ...]


@dataclass(frozen=True)
class Plan:
    mode: PlanMode
    assignments: tuple[Assignment, ...]
    reason: str

    @property
    def task_count(self) -> int:
        return sum(len(a.tasks) for a in self.assignments)


def top_level(path: str) -> str:
    head, sep, _ = path.partition("/")
    return head if sep else ROOT_AREA


def split_areas(paths: Sequence[str], max_files: int) -> list[tuple[str, tuple[str, ...]]]:
    """Areas of at most `max_files` files each, in directory order.

    A directory with more files is cut into numbered parts. Directories that are small are packed together, so a
    PR touching many tiny directories is not run as many tiny tasks."""
    by_dir: dict[str, list[str]] = defaultdict(list)
    for path in sorted(paths):
        by_dir[top_level(path)].append(path)
    areas: list[tuple[str, tuple[str, ...]]] = []
    packed_names: list[str] = []
    packed: list[str] = []

    def flush() -> None:
        if packed:
            areas.append(("+".join(packed_names), tuple(packed)))
        packed_names.clear()
        packed.clear()

    for name, files in sorted(by_dir.items()):
        if len(files) > max_files:
            flush()
            chunks = [files[i : i + max_files] for i in range(0, len(files), max_files)]
            areas += [(f"{name} ({n}/{len(chunks)})", tuple(chunk)) for n, chunk in enumerate(chunks, 1)]
            continue
        if len(packed) + len(files) > max_files:
            flush()
        packed_names.append(name)
        packed.extend(files)
    flush()
    return areas


def _tasks_for(
    agent: AgentConfig,
    cfg: SiftConfig,
    area: str,
    files: frozenset[str],
    reviewable: frozenset[str],
    hidden: tuple[str, ...],
    context: str,
) -> list[ReviewTask]:
    """One agent's tasks for one area. Files outside the area are hidden from it."""
    hidden_here = tuple(sorted({*hidden, *(reviewable - files)}))
    if agent.concerns:
        concerns = tuple(CONCERNS[c] for c in agent.concerns)
        tasks = [ReviewTask(concerns, guidance_text(cfg), TASK_TIMEOUT_S, hidden_here)]
    else:
        tasks = plan_tasks(cfg, hidden_here)
    return [replace(t, area=area, context=context) for t in tasks]


def focused(agent: AgentConfig, focus: tuple[str, ...] | None) -> AgentConfig | None:
    """The agent with only the concerns in `focus`, or None when it has none of them. An agent with no concerns
    runs the lens tasks, which `plan_tasks` already focuses, and no focus leaves every agent as configured."""
    if not agent.concerns or focus is None:
        return agent
    concerns = tuple(c for c in agent.concerns if c in focus or c == "rules")
    return replace(agent, concerns=concerns) if concerns else None


def plan(
    pr: PullRequestFacts,
    reviewable_files: Sequence[str],
    cfg: SiftConfig,
    context: str = "",
    hidden: tuple[str, ...] = (),
    *,
    team: Sequence[AgentConfig] = (),
) -> Plan:
    """`reviewable_files` are the changed files the finder reads, `hidden` the changed files it must not read, and
    `context` the outside context block already fenced and capped. `team` is who the backend's orchestrated finder
    runs, empty for a backend that cannot orchestrate."""
    label = cfg.orchestrate.label
    single = Plan("single", (Assignment(AgentConfig("pr-agent"), tuple(plan_tasks(cfg, hidden))),), "")
    if cfg.review.type == "multi-agent":
        why = "`review.type` is multi-agent"
    elif label.casefold() in {name.casefold() for name in pr.labels}:
        why = f"`{label}` label"
    else:
        return replace(single, reason=f"the PR has no `{label}` label")
    agents = tuple(a for agent in team if (a := focused(agent, cfg.review.focus)))
    if not team:
        return replace(single, reason=f"{why}, but this backend cannot orchestrate")
    if not agents:
        return replace(single, reason=f"{why}, but no agent reviews any concern in `review.focus`")
    if not reviewable_files:
        return replace(single, reason="no files for the finder to review")
    areas = split_areas(reviewable_files, cfg.orchestrate.max_files_per_task)
    reviewable = frozenset(reviewable_files)
    assignments = tuple(
        Assignment(
            agent,
            tuple(
                task
                for area, files in areas
                for task in _tasks_for(agent, cfg, area, frozenset(files), reviewable, hidden, context)
            ),
        )
        for agent in agents
    )
    result = Plan("orchestrated", assignments, "")
    names = ", ".join(dict.fromkeys(a.agent.harness for a in assignments))
    return replace(result, reason=f"{why}: {result.task_count} task(s) over {len(areas)} area(s) by {names}")
