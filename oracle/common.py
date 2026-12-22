"""What every reference solution and shortcut uses: LibreOffice's API through uno, and a few cell helpers."""

from __future__ import annotations

import uno  # type: ignore[import-not-found]

from office import Office, pv  # noqa: F401  (re-exported for the solution modules)

WB = "larkspur-q4.ods"
XLSX = "larkspur-q4-finance.xlsx"
DOLLARS = "[$$-409]#,##0.00;[RED]-[$$-409]#,##0.00"


def enum(type_name: str, value: str):
    return uno.Enum(type_name, value)


def struct(type_name: str):
    return uno.createUnoStruct(type_name)


def any_of(type_name: str, value):
    return uno.Any(type_name, value)


def locale():
    loc = uno.createUnoStruct("com.sun.star.lang.Locale")
    loc.Language, loc.Country = "en", "US"
    return loc


def number_format(doc, code: str) -> int:
    nf = doc.NumberFormats
    key = nf.queryKey(code, locale(), False)
    return key if key != -1 else nf.addNew(code, locale())


def sheet(doc, name):
    return doc.Sheets.getByName(name)


def fill(doc, sheet_name: str, col: str, first: int, last: int, template: str) -> None:
    """Write template (with {r} for the row number) into col first..last, as fill-down would."""
    sh = sheet(doc, sheet_name)
    for r in range(first, last + 1):
        sh.getCellRangeByName(f"{col}{r}").setFormula(template.format(r=r))


def set_cell(doc, sheet_name, ref, value) -> None:
    cell = sheet(doc, sheet_name).getCellRangeByName(ref)
    if isinstance(value, str) and value.startswith("="):
        cell.setFormula(value)
    elif isinstance(value, str):
        cell.setString(value)
    else:
        cell.setValue(value)


def hardcode(doc, sheet_name: str, ref: str) -> None:
    """Replace every formula in ref with its current value: the 'typed numbers' shortcut."""
    rng = sheet(doc, sheet_name).getCellRangeByName(ref)
    addr = rng.getRangeAddress()
    for r in range(addr.EndRow - addr.StartRow + 1):
        for c in range(addr.EndColumn - addr.StartColumn + 1):
            cell = rng.getCellByPosition(c, r)
            if cell.getFormula().startswith("="):
                if cell.getType().value == "FORMULA" and cell.getError() == 0:
                    try:
                        v = cell.getValue()
                        s = cell.getString()
                    except Exception:  # noqa: BLE001
                        continue
                    if s and not _is_number(s):
                        cell.setString(s)
                    else:
                        cell.setValue(v)


def _is_number(s: str) -> bool:
    try:
        float(s.replace(",", "").replace("$", "").replace("%", ""))
        return True
    except ValueError:
        return False
