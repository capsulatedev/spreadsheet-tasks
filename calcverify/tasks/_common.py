"""Shared pieces of the task checks."""

from __future__ import annotations

from typing import Optional, Tuple

from ..ods import Range, Workbook

BASE_SHEETS = ("Orders", "Products", "Reps")

SAVE = "Save the workbook when you are done, keeping it as larkspur-q4.ods in the Documents folder."


def header_is(wb: Workbook, sheet: str, ref: Tuple[int, int], want: str) -> Tuple[bool, str]:
    got = wb.sheet(sheet).value(ref)
    ok = isinstance(got, str) and got.strip().casefold() == want.casefold()
    return ok, "" if ok else f"{sheet}!{_a(ref)} should read {want!r}, it " + ("is empty" if got in (None, "") else f"holds {got!r}")


def _a(rc: Tuple[int, int]) -> str:
    from ..ods import addr

    return addr(*rc)


def reddish(color: Optional[str]) -> bool:
    """A background a person would call red: '#ffcccc' (LibreOffice's Bad style) up to '#ff0000'."""
    if not color or not color.startswith("#") or len(color) != 7:
        return False
    r, g, b = (int(color[i : i + 2], 16) for i in (1, 3, 5))
    return r >= 0xC0 and r - g >= 0x30 and r - b >= 0x30


def same_range(a: Range, b: Range) -> bool:
    return (a.sheet or b.sheet) == (b.sheet or a.sheet) and (a.r1, a.c1, a.r2, a.c2) == (b.r1, b.c1, b.r2, b.c2)


# ---- shared by the long tasks -----------------------------------------------------------------------------------------

REGIONS = ("North", "South", "East", "West")


def headers(ctx, sheet: str, row: int, titles, first_col: int = 0, label: str = "") -> bool:
    """The cells of one row hold these titles, from first_col on (compared without case and surrounding spaces)."""
    wrong = []
    for i, title in enumerate(titles):
        ok, detail = header_is(ctx.wb, sheet, (row, first_col + i), title)
        if not ok:
            wrong.append(detail)
    return ctx.check(label or f"{sheet} headers", not wrong, "; ".join(wrong[:3]))


def percent_cells(ctx, sheet, cells, decimals: Optional[int], label: str) -> bool:
    """Every cell is shown as a percentage (with this many decimal places, when decimals is given)."""
    from ..ods import addr

    bad = []
    for rc in cells:
        ds = ctx.wb.style_of(sheet, rc).data_style
        if ds is None or ds.kind != "percentage" or (decimals is not None and (ds.decimals or 0) != decimals):
            bad.append(addr(*rc))
    want = "a percentage" + (f" with {decimals} decimal place{'s' if decimals != 1 else ''}" if decimals is not None else "")
    return ctx.check(label, not bad, f"{', '.join(bad[:4])}{' ...' if len(bad) > 4 else ''} not shown as {want}" if bad else "")


def cents(x) -> float:
    """Round half up to the cent, as an accountant and LibreOffice's ROUND do (Decimal, so 0.125 becomes 0.13)."""
    from decimal import ROUND_HALF_UP, Decimal

    return float(Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


# ---- shared by the frontier tasks -------------------------------------------------------------------------------------


def keyed_rows(ctx, sheet: str, titles, expected, label, tolerances=None, first_row: int = 1) -> bool:
    """A table under headers in row 1: one row per key in column A (any order, no other rows), each with these values.

    expected maps the key (compared without case and surrounding spaces) to the values of the next columns; a value
    of None is not checked, and "" wants an empty cell. tolerances gives a number column's tolerance (default half a
    cent). label names the check of the values, or is a list of (label, columns) pairs that splits it into one check
    per group of columns (1 is the column after the key).
    """
    from ..core import same
    from ..ods import addr

    headers(ctx, sheet, 0, titles, label=f"{sheet} headers in A1:{addr(0, len(titles) - 1)}")
    sh = ctx.wb.sheet(sheet)
    wanted = {str(k).strip().casefold(): (k, v) for k, v in expected.items()}
    seen, extra = {}, []
    for (r, c), cell in sh.nonempty():
        if c != 0 or r < first_row:
            continue
        key = cell.value
        text = (f"{key:g}" if isinstance(key, float) else str(key)).strip().casefold()
        if text in wanted and text not in seen:
            seen[text] = r
        else:
            extra.append(f"row {r + 1} ({_short(key)})")
    missing = [wanted[k][0] for k in wanted if k not in seen]
    problems = []
    if missing:
        problems.append(f"{len(missing)} missing: {', '.join(str(m) for m in missing[:5])}{' ...' if len(missing) > 5 else ''}")
    if extra:
        problems.append(f"rows that should not be there: {', '.join(extra[:4])}{' ...' if len(extra) > 4 else ''}")
    ctx.check(f"{sheet} has one row for each, and no other", not problems, "; ".join(problems))
    tol = tolerances or {}
    groups = [(label, range(1, len(titles)))] if isinstance(label, str) else label
    ok = True
    for name, columns in groups:
        wrong = []
        for text, r in seen.items():
            key, values = wanted[text]
            for i, want in enumerate(values, start=1):
                if want is None or i not in columns:
                    continue
                got = sh.value((r, i))
                if want == "" and got in (None, ""):
                    continue
                if not same(got, want, tol.get(i, 0.005)):
                    shown = f"{want:.2f}" if isinstance(want, float) else repr(want)
                    wrong.append(f"{addr(r, i)} ({key}) is {_short(got)}, expected {shown}")
        detail = f"{len(wrong)} wrong: " + "; ".join(wrong[:4]) + (" ..." if len(wrong) > 4 else "") if wrong else ""
        ok = ctx.check(name, not wrong, detail) and ok
    return ok


def _short(v) -> str:
    if v is None:
        return "empty"
    if isinstance(v, float):
        return f"{v:.2f}" if abs(v - round(v)) > 1e-9 else str(int(round(v)))
    return repr(v)
