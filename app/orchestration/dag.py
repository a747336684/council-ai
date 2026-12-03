"""Task DAG: validation, layering, and a cooperative async scheduler.

The scheduler is event-driven: a task starts the moment all its dependencies
have completed successfully, bounded by a global concurrency semaphore (which
in production equals the usable LLM Gateway account count). If a dependency
fails or is skipped, dependents are skipped rather than run on bad input.

The scheduler is agnostic to what a task actually does -- the caller injects an
async `executor(task) -> result`. This keeps the kernel free of network/config
imports and fully unit-testable with fake executors.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any


class DagError(ValueError):
    """Raised for structural DAG problems (dup ids, unknown deps, cycles)."""


@dataclass(frozen=True)
class TaskSpec:
    id: str
    role: str
    objective: str = ""
    dependencies: tuple[str, ...] = ()
    acceptance_criteria: tuple[str, ...] = ()


def _check_refs(tasks: Sequence[TaskSpec]) -> None:
    ids = [t.id for t in tasks]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise DagError(f"duplicate task ids: {sorted(dupes)}")
    idset = set(ids)
    for t in tasks:
        for dep in t.dependencies:
            if dep not in idset:
                raise DagError(f"task {t.id!r} depends on unknown task {dep!r}")


def topological_layers(tasks: Sequence[TaskSpec]) -> list[list[str]]:
    """Group task ids into layers where every task in a layer can run in
    parallel (all dependencies satisfied by earlier layers). Raises DagError on
    a cycle. Within a layer, ids are sorted for deterministic output.
    """
    _check_refs(tasks)
    indeg: dict[str, int] = {t.id: len(set(t.dependencies)) for t in tasks}
    dependents: dict[str, list[str]] = {t.id: [] for t in tasks}
    for t in tasks:
        for dep in set(t.dependencies):
            dependents[dep].append(t.id)

    layers: list[list[str]] = []
    ready = sorted(tid for tid, d in indeg.items() if d == 0)
    resolved = 0
    while ready:
        layers.append(ready)
        nxt: list[str] = []
        for tid in ready:
            resolved += 1
            for child in dependents[tid]:
                indeg[child] -= 1
                if indeg[child] == 0:
                    nxt.append(child)
        ready = sorted(nxt)
    if resolved != len(tasks):
        raise DagError("cycle detected in task DAG")
    return layers


def validate_dag(tasks: Sequence[TaskSpec]) -> bool:
    """Raise DagError if the DAG is malformed; otherwise return True."""
    topological_layers(tasks)
    return True


# Executor + hook types.
Executor = Callable[[TaskSpec], Awaitable[Any]]
StartHook = Callable[[TaskSpec], None]
FinishHook = Callable[[TaskSpec, str, Any], None]


@dataclass
class TaskResult:
    status: str  # "done" | "failed" | "skipped" | "cancelled"
    result: Any = None
    error: str | None = None


async def run_dag(
    tasks: Sequence[TaskSpec],
    executor: Executor,
    *,
    concurrency: int = 3,
    cancel: asyncio.Event | None = None,
    on_start: StartHook | None = None,
    on_finish: FinishHook | None = None,
) -> dict[str, TaskResult]:
    """Execute a task DAG, returning {task_id: TaskResult}.

    - A task runs only after all dependencies finish with status "done".
    - If any dependency is not "done", the task is "skipped".
    - If `cancel` is set, not-yet-started tasks become "cancelled"; in-flight
      tasks are expected to observe the same event cooperatively.
    """
    validate_dag(tasks)
    by_id: dict[str, TaskSpec] = {t.id: t for t in tasks}
    results: dict[str, TaskResult] = {}
    sem = asyncio.Semaphore(max(1, concurrency))
    running: dict[asyncio.Future[tuple[str, Any, str | None]], str] = {}

    def deps_resolved(tid: str) -> bool:
        return all(dep in results for dep in by_id[tid].dependencies)

    def deps_ok(tid: str) -> bool:
        return all(
            results[dep].status == "done" for dep in by_id[tid].dependencies
        )

    async def _run_one(t: TaskSpec) -> tuple[str, Any, str | None]:
        async with sem:
            if cancel is not None and cancel.is_set():
                return ("cancelled", None, None)
            if on_start is not None:
                on_start(t)
            try:
                res = await executor(t)
                return ("done", res, None)
            except Exception as exc:  # noqa: BLE001 - surfaced as task failure
                return ("failed", None, str(exc))

    def schedulable() -> list[str]:
        live = set(running.values())
        out = [
            tid
            for tid in by_id
            if tid not in results and tid not in live and deps_resolved(tid)
        ]
        return sorted(out)

    def record(t: TaskSpec, tr: TaskResult) -> None:
        results[t.id] = tr
        if on_finish is not None:
            payload = tr.result if tr.status == "done" else tr.error
            on_finish(t, tr.status, payload)

    while len(results) < len(by_id):
        cancelling = cancel is not None and cancel.is_set()
        for tid in schedulable():
            t = by_id[tid]
            if not deps_ok(tid):
                record(t, TaskResult("skipped", error="dependency did not succeed"))
            elif cancelling:
                record(t, TaskResult("cancelled"))
            else:
                fut = asyncio.ensure_future(_run_one(t))
                running[fut] = tid

        if not running:
            # No progress possible: mark any stragglers skipped (defensive).
            for tid, t in by_id.items():
                if tid not in results:
                    record(t, TaskResult("skipped", error="unreachable"))
            break

        done, _pending = await asyncio.wait(
            running.keys(), return_when=asyncio.FIRST_COMPLETED
        )
        for fut in done:
            tid = running.pop(fut)
            status, res, err = fut.result()
            record(by_id[tid], TaskResult(status=status, result=res, error=err))

    return results
