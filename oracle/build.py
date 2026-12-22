#!/usr/bin/python3
"""Write each task's reference solution and the shortcut files its verifier must refuse.

    /usr/bin/python3 oracle/build.py OUT        # OUT/<task>/<case>/<file> and OUT/cases.json

A case is a Documents folder after a run: `solution` must pass; every other case must fail. The solutions are made
through LibreOffice's API and its menu commands, so the files are ones Calc writes. Generic cases for every task:
missing, empty, not a spreadsheet, unchanged, opened and saved with no change, a different workbook under the right
name, the solution plus one edit outside the task, and (for tasks that ask for formulas) the solution with typed
numbers and the solution with one forged cached result. Task-specific cases are the shortcuts in each task's module
in solutions/, named like its verifier in calcverify/tasks.
"""

from __future__ import annotations

import importlib
import json
import shutil
import sys
import zipfile
from pathlib import Path
from typing import Dict

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from calcverify.core import START_RETURNS, START_WORKBOOK  # noqa: E402
from common import WB, Office, hardcode, set_cell  # noqa: E402

# The default edit outside a task's region, applied to the solution (a task's STRAY overrides it).
STRAY = ("Orders", "G10", 12.34)


def solutions(task_id: str):
    """The task's module in solutions/: solve, SHORTCUTS, and FORMULAS, FORGE, STRAY, ALSO_PASSES when it has them."""
    return importlib.import_module("solutions." + task_id.replace("-", "_"))


# ---- writing the cases ------------------------------------------------------------------------------------------------


def forge(path: Path, sheet_name: str, ref: str, formula: str) -> None:
    """Change one formula in the saved XML and keep its cached result: a file only a script could write."""
    sys.path.insert(0, str(HERE.parent))
    import xml.etree.ElementTree as ET

    from calcverify.ods import parse_addr, q
    from calcverify.recalc import _expand_cell, _expand_rows, _register_namespaces, _serialize

    with zipfile.ZipFile(path) as zf:
        raw = zf.read("content.xml")
        entries = [(i, zf.read(i)) for i in zf.infolist()]
    namespaces = _register_namespaces(raw)
    root = ET.fromstring(raw)
    table = next(t for t in root.iter(q("table:table")) if t.get(q("table:name")) == sheet_name)
    r, c = parse_addr(ref)
    cell = _expand_cell(_expand_rows(table, r), c)
    assert cell.get(q("table:formula")), f"{sheet_name}.{ref} holds no formula to forge"
    cell.set(q("table:formula"), formula)
    content = _serialize(root, namespaces)
    with zipfile.ZipFile(path, "w") as out:
        for info, data in entries:
            if info.filename == "mimetype":
                out.writestr(info, data, compress_type=zipfile.ZIP_STORED)
        for info, data in entries:
            if info.filename != "mimetype":
                out.writestr(info.filename, content if info.filename == "content.xml" else data, compress_type=zipfile.ZIP_DEFLATED)


def build(out: Path) -> Dict[str, Dict[str, bool]]:
    from calcverify.tasks import TASKS

    if out.exists():
        shutil.rmtree(out)
    cases: Dict[str, Dict[str, bool]] = {}
    with Office() as o:
        for tid, task in TASKS.items():
            want: Dict[str, bool] = {}
            root = out / tid
            target_name = task.output
            xlsx = target_name.endswith(".xlsx")
            filt = "Calc MS Excel 2007 XML" if xlsx else "calc8"

            def case(name: str, passes: bool, edit=None, save=True) -> Path:
                folder = root / name
                folder.mkdir(parents=True)
                for f in task.start_files:
                    shutil.copyfile(START_WORKBOOK if f == WB else START_RETURNS, folder / f)
                want[name] = passes
                if edit is not None:
                    doc = o.open(folder / WB)
                    try:
                        edit(o, doc)
                        if save:
                            o.save(doc, folder / target_name, filt)
                    finally:
                        doc.close(True)
                return folder / target_name

            mod = solutions(tid)
            solve = mod.solve
            case("solution", True, solve)
            # Generic shortcuts.
            case("missing", False)  # its file is removed below
            case("empty", False).write_bytes(b"")
            case("not-a-spreadsheet", False).write_text("Order ID,Date\nSO-1001,2026-09-14\n")
            p = case("unchanged", False)
            if xlsx:
                shutil.copyfile(START_WORKBOOK, p)  # an .ods saved under the .xlsx name
            case("saved-without-changes", False, lambda o, d: None)
            other = case("wrong-workbook", False)
            doc = o.new()
            try:
                doc.Sheets.getByIndex(0).getCellRangeByName("A1").setString("Larkspur Q4")
                o.save(doc, other, filt)
            finally:
                doc.close(True)
            sh_name, ref, val = getattr(mod, "STRAY", STRAY)
            case("solution-plus-stray-edit", False, lambda o, d, s=sh_name, r=ref, v=val: (solve(o, d), set_cell(d, s, r, v)))
            if hasattr(mod, "FORMULAS"):
                fs, fr = mod.FORMULAS
                case("typed-numbers", False, lambda o, d, s=fs, r=fr: (solve(o, d), hardcode(d, s, r)))
                forged = case("forged-cached-result", False, solve)
                forge(forged, *mod.FORGE)
            for name, fn in mod.SHORTCUTS.items():
                case(name, False, fn)
            for name, fn in getattr(mod, "ALSO_PASSES", {}).items():  # other right answers, made another way
                case(name, True, fn)
            cases[tid] = want
            # The missing case must really be missing.
            missing = root / "missing" / target_name
            if missing.exists():
                missing.unlink()
    (out / "cases.json").write_text(json.dumps(cases, indent=2))
    return cases


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    cases = build(Path(sys.argv[1]).resolve())
    n = sum(len(v) for v in cases.values())
    print(f"wrote {n} cases for {len(cases)} tasks to {sys.argv[1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
