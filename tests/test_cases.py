"""Every verifier passes its reference solution and refuses every shortcut file."""

from __future__ import annotations

from conftest import cases_dir

from calcverify.core import run
from calcverify.tasks import TASKS


def test_case(case):
    tid, name, passes = case
    task = TASKS[tid]
    result = run(task, cases_dir() / tid / name / task.output)
    assert not result.error, result.to_json()
    assert result.passed is passes, result.to_json()
    if not passes:
        failed = [c for c in result.checks if not c.passed]
        assert failed and failed[0].detail, f"a refusal must say why: {result.to_json()}"


def test_every_task_has_its_shortcuts_and_a_solution():
    import json

    cases = json.loads((cases_dir() / "cases.json").read_text())
    assert set(cases) == set(TASKS)
    for tid, want in cases.items():
        assert want.get("solution") is True, tid
        refused = [n for n, p in want.items() if not p]
        generic = {"missing", "empty", "not-a-spreadsheet", "unchanged", "saved-without-changes", "wrong-workbook", "solution-plus-stray-edit"}
        assert generic <= set(refused), (tid, generic - set(refused))
        assert len(refused) >= len(generic) + 2, f"{tid} needs task-specific shortcuts"
