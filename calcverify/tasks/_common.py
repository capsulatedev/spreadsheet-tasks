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
