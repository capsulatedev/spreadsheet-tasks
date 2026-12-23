"""The tasks, one module each (each defines TASK); IDS sets their order."""

from __future__ import annotations

from importlib import import_module
from typing import Dict, List

from ..core import Task

# In the order the README lists them: easy, medium, hard, the two public demos, then the long tasks and the frontier
# tasks (private).
IDS = [
    "demo-dollar-format-xlsx",
    "demo-margin-percent",
]


def _load() -> Dict[str, Task]:
    out: Dict[str, Task] = {}
    for tid in IDS:
        try:
            mod = import_module(f".{tid.replace('-', '_')}", __name__)
        except ModuleNotFoundError as e:
            if e.name and e.name.endswith(tid.replace("-", "_")):
                continue  # a public copy ships only the demo tasks
            raise
        task: Task = mod.TASK
        assert task.id == tid, (task.id, tid)
        out[tid] = task
    return out


TASKS: Dict[str, Task] = _load()


def all_tasks() -> List[Task]:
    return list(TASKS.values())


def get(task_id: str) -> Task:
    if task_id not in TASKS:
        raise KeyError(f"unknown task {task_id!r}; known: {', '.join(TASKS)}")
    return TASKS[task_id]
