"""The verifier framework: a task, the context its checks read, and the result they return."""

from __future__ import annotations

import hashlib
import json
import shutil
import time
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from . import __version__
from .ods import Cell, NotASpreadsheet, Range, Sheet, Workbook, addr, load, parse_range
from .recalc import Edit, RecalcError, recalc, rewrite, safe_name, scratch_dir

START_DIR = Path(__file__).resolve().parent / "start"
START_WORKBOOK = START_DIR / "larkspur-q4.ods"
WORKBOOK_NAME = "larkspur-q4.ods"
TOL = 0.005  # money is compared to half a cent

# What every task's prompt starts with: the agent sees the desktop, not this repository.
CONTEXT = (
    "You are using an Ubuntu desktop. The workbook larkspur-q4.ods, the Q4 2026 orders of Larkspur Trail Supply (a "
    "small outdoor retailer), is open in LibreOffice Calc. It is in the Documents folder of your home folder. Work "
    "through Calc's own menus, dialogs, mouse and keyboard; do not write or run macros or scripts."
)

# Tasks that also use LibreOffice Writer say so.
def context_office(workbook: str, what: str) -> str:
    """CONTEXT_OFFICE for a task that starts from another workbook."""
    return (
        f"You are using an Ubuntu desktop. The workbook {workbook}, {what}, is open in LibreOffice Calc. It is in the "
        "Documents folder of your home folder. Work through LibreOffice's own menus, dialogs, mouse and keyboard (Calc, "
        "and Writer where the task needs it); do not write or run macros or scripts, and do not open a terminal."
    )


CONTEXT_OFFICE = (
    "You are using an Ubuntu desktop. The workbook larkspur-q4.ods, the Q4 2026 orders of Larkspur Trail Supply (a "
    "small outdoor retailer), is open in LibreOffice Calc. It is in the Documents folder of your home folder. Work "
    "through LibreOffice's own menus, dialogs, mouse and keyboard (Calc, and Writer where the task needs it); do not "
    "write or run macros or scripts, and do not open a terminal."
)


@dataclass
class Check:
    name: str
    passed: bool
    detail: str = ""


@dataclass
class Result:
    task: str
    passed: bool
    reason: str
    checks: List[Check] = field(default_factory=list)
    error: bool = False
    seconds: float = 0.0
    verifier: str = f"calcverify {__version__}"

    @property
    def score(self) -> float:
        return 1.0 if self.passed else 0.0

    def to_json(self) -> str:
        d = asdict(self)
        d["score"] = self.score
        return json.dumps(d, indent=2)


class Fail(Exception):
    """A check failed in a way that makes the rest meaningless."""


@dataclass
class Task:
    id: str
    title: str
    difficulty: str  # easy, medium or hard
    public: bool  # one of the two demo tasks shown in the open; never sold
    instruction: str
    check: Callable[["Context"], None]
    output: str = WORKBOOK_NAME  # the file the verifier reads, in the Documents folder
    start_files: Tuple[str, ...] = (WORKBOOK_NAME,)  # files placed in the Documents folder before the run
    skills: Tuple[str, ...] = ()  # what the GUI work involves, for the README table
    shortcuts: Tuple[str, ...] = ()  # task-specific shortcuts the tests try against the verifier
    group: str = "sample"  # "sample": the ten tasks and two demos; "hard": the long tasks; "frontier": the hardest
    keep: Tuple[str, ...] = ()  # other files the task asks for besides `output` (a CSV copy, a memo), kept with a run
    context: str = CONTEXT  # what the prompt says about the desktop, before the instruction
    start: str = WORKBOOK_NAME  # the workbook open in Calc at the start, the one the agent edits and the checks compare with

    @property
    def prompt(self) -> str:
        """The whole prompt an agent gets: the desktop it is on, then the instruction."""
        return f"{self.context}\n\n{self.instruction}"


class Context:
    """What a task's checks read: the saved file, its recalculated copy, and the untouched start workbook."""

    def __init__(self, task: Task, output: Path, workdir: Path, start: Path = START_WORKBOOK) -> None:
        self.task = task
        self.output = output
        self.workdir = workdir
        self.checks: List[Check] = []
        self.start = load(start)
        self._start_bytes = start.read_bytes()
        self.raw: Optional[Workbook] = None
        self.wb: Optional[Workbook] = None
        self._perturbed = 0
        self.base = workdir / "base.ods"

    @property
    def documents(self) -> Path:
        """The Documents folder the agent saved into (the folder of the task's output file)."""
        return self.output.parent

    # ---- recording checks ----

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append(Check(name, bool(ok), "" if ok else detail))
        return bool(ok)

    def require(self, name: str, ok: bool, detail: str = "") -> None:
        if not self.check(name, ok, detail):
            raise Fail(detail or name)

    # ---- loading ----

    def load_output(self, kind: str = "ods") -> Workbook:
        """Check the file was saved as the right kind of file, then load it as saved and recalculated."""
        p = self.output
        self.require("file exists", p.is_file(), f"{p.name} was not found in the Documents folder")
        data = p.read_bytes()
        self.require("file is not empty", len(data) > 0, f"{p.name} is empty")
        if kind == "ods":
            self.require("file was changed", data != self._start_bytes, f"{p.name} is byte for byte the start file: nothing was saved")
            try:
                self.raw = load(p)
            except NotASpreadsheet as e:
                raise Fail(str(e))
            self.require(
                "file is an OpenDocument spreadsheet",
                self.raw.mimetype == "application/vnd.oasis.opendocument.spreadsheet",
                f"{p.name} is not saved as an OpenDocument spreadsheet (mimetype {self.raw.mimetype or 'missing'})",
            )
        elif kind == "xlsx":
            try:
                with zipfile.ZipFile(p) as zf:
                    names = set(zf.namelist())
            except zipfile.BadZipFile:
                raise Fail(f"{p.name} is not an Excel workbook (not a zip archive)")
            self.require("file is an Excel workbook", "xl/workbook.xml" in names, f"{p.name} is not an Excel .xlsx workbook")
        saved = self.workdir / f"{safe_name(p.stem)}-saved{p.suffix.lower() or '.ods'}"
        shutil.copyfile(p, saved)
        try:
            if kind == "xlsx":
                # Excel to OpenDocument first (LibreOffice recalculates OOXML on load in the verifier's profile),
                # then the same path as an .ods.
                (saved,) = recalc([saved], self.workdir / "xlsx")
            self.base = self.workdir / "base.ods"
            rewrite(saved, self.base)  # every cached formula result removed
            (recalculated,) = recalc([self.base], self.workdir)
            self.wb = load(recalculated)
        except (RecalcError, NotASpreadsheet, KeyError, zipfile.BadZipFile) as e:
            raise Fail(f"LibreOffice could not open the saved file: {e}")
        if self.raw is None:
            self.raw = self.wb
        return self.wb

    def with_inputs(self, *edit_sets: Edit) -> List[Workbook]:
        """The saved workbook recalculated after changing some input cells, once per edit set."""
        assert self.wb is not None, "load_output first"
        sources = []
        for edits in edit_sets:
            self._perturbed += 1
            dest = self.workdir / f"changed-{self._perturbed}.ods"
            rewrite(self.base, dest, edits)
            sources.append(dest)
        try:
            return [load(p) for p in recalc(sources, self.workdir)]
        except (RecalcError, NotASpreadsheet) as e:
            raise Fail(f"LibreOffice could not recalculate the changed copy: {e}")

    # ---- common checks ----

    def sheets(self, required: Sequence[str], new: Sequence[str] = (), helpers: bool = False) -> None:
        """The start sheets are all there, plus exactly the new ones the task asks for (and any others, with helpers)."""
        assert self.wb is not None
        have = self.wb.sheet_names()
        missing = [s for s in required if s not in have]
        self.require("sheets kept", not missing, f"sheet{'s' if len(missing) > 1 else ''} {', '.join(missing)} missing")
        extra = [s for s in have if s not in required and s not in new]
        if not helpers:
            self.check("no unexpected sheets", not extra, f"unexpected sheet{'s' if len(extra) > 1 else ''}: {', '.join(extra)}" if extra else "")
        absent = [s for s in new if s not in have]
        self.require("new sheets added", not absent, f"no sheet named {', '.join(absent)}" if absent else "")

    def unchanged(
        self, allow: Optional[Dict[str, Iterable[str]]] = None, sheets: Optional[Sequence[str]] = None, label: str = "", where: str = "outside the task"
    ) -> bool:
        """Every start cell keeps its value and formula, except in the allowed ranges ('Orders': ['J1:K61'])."""
        assert self.wb is not None
        allowed: Dict[str, List[Range]] = {s: [parse_range(r) for r in rs] for s, rs in (allow or {}).items()}
        diffs: List[str] = []
        for name in sheets or self.start.sheet_names():
            if name not in self.wb.sheets:
                continue
            before = self.start.sheet(name).snapshot()
            after = self.wb.sheet(name).snapshot()
            for rc in sorted(set(before) | set(after)):
                if any(rc in r for r in allowed.get(name, [])):
                    continue
                b, a = before.get(rc), after.get(rc)
                if b != a:
                    if b and a and b[2] and b[2] == a[2]:
                        diffs.append(f"{name}!{addr(*rc)} {b[2]} now gives {_val(a[1])} (was {_val(b[1])})")
                    else:
                        diffs.append(f"{name}!{addr(*rc)} {_show(b)} -> {_show(a)}")
        detail = ""
        if diffs:
            detail = f"{len(diffs)} cell{'s' if len(diffs) > 1 else ''} {where} changed: " + "; ".join(diffs[:4]) + (" ..." if len(diffs) > 4 else "")
        return self.check(label or "nothing else changed", not diffs, detail)

    def formulas(self, sheet: Sheet, cells: Iterable[Tuple[int, int]], label: str) -> bool:
        missing = [addr(*rc) for rc in cells if not sheet.get(rc).formula]
        detail = ""
        if missing:
            detail = f"{len(missing)} cell{'s' if len(missing) > 1 else ''} hold{'' if len(missing) > 1 else 's'} a typed value, not a formula: {', '.join(missing[:6])}{' ...' if len(missing) > 6 else ''}"
        return self.check(label, not missing, detail)

    def values(self, sheet: Sheet, expected: Dict[Tuple[int, int], Union[float, str]], label: str, tol: float = TOL) -> bool:
        wrong = []
        for rc, want in expected.items():
            got = sheet.get(rc).value
            if not same(got, want, tol):
                wrong.append(f"{addr(*rc)} is {_val(got)}, expected {_val(want)}")
        detail = ""
        if wrong:
            detail = f"{len(wrong)} wrong: " + "; ".join(wrong[:4]) + (" ..." if len(wrong) > 4 else "")
        return self.check(label, not wrong, detail)


def same(got: object, want: object, tol: float = TOL) -> bool:
    if isinstance(want, (int, float)) and not isinstance(want, bool):
        return isinstance(got, float) and abs(got - float(want)) <= tol
    if isinstance(want, str):
        return isinstance(got, str) and got.strip().casefold() == want.strip().casefold()
    return got == want


def _val(v: object) -> str:
    if isinstance(v, float):
        return f"{v:.2f}" if abs(v - round(v)) > 1e-9 else str(int(round(v)))
    if v is None:
        return "empty"
    return repr(v)


def _show(key: Optional[Tuple]) -> str:
    if key is None:
        return "empty"
    vtype, value, formula = key
    return f"={formula[1:]}" if formula else _val(value)


def run(task: Task, output: Path, start: Optional[Path] = None, keep: bool = False) -> Result:
    t0 = time.monotonic()
    workdir = scratch_dir()
    ctx = Context(task, output, workdir, start or START_DIR / task.start)
    error = False
    try:
        task.check(ctx)
    except Fail as e:
        if all(c.passed for c in ctx.checks):
            ctx.check("file readable", False, str(e))
    except RecalcError as e:
        ctx.check("verifier ran", False, str(e))
        error = True
    except Exception as e:  # a bug in a verifier must not read as the agent's failure
        ctx.check("verifier ran", False, f"{type(e).__name__}: {e}")
        error = True
    finally:
        if not keep:
            shutil.rmtree(workdir, ignore_errors=True)
    failed = [c for c in ctx.checks if not c.passed]
    passed = bool(ctx.checks) and not failed and not error
    reason = "all checks passed" if passed else (failed[0].detail or failed[0].name)
    return Result(task=task.id, passed=passed, reason=reason, checks=ctx.checks, error=error, seconds=round(time.monotonic() - t0, 2))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
