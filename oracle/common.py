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


# ---- files next to the workbook, CSV export, Writer documents ---------------------------------------------------------


def folder(doc):
    """The folder the workbook was opened from (the case's Documents folder)."""
    from pathlib import Path

    return Path(uno.fileUrlToSystemPath(doc.getURL())).parent


def order_row(order_id: str) -> int:
    """The sheet row (1 based) of an order: SO-1001 is on row 2."""
    return int(order_id.split("-")[1]) - 999


def export_csv(o, doc, sheet_name: str, path) -> None:
    """Save one sheet as comma-separated text, figures as shown, as File > Save As with Text CSV does for the active
    sheet. The workbook stays open as it was."""
    ctl = doc.getCurrentController()
    ctl.setActiveSheet(sheet(doc, sheet_name))
    opts = "44,34,76,1,,0,false,true,true,false,false"  # comma, double quotes, UTF-8, from row 1, ..., save as shown
    doc.storeToURL(uno.systemPathToFileUrl(str(path)), (pv("FilterName", "Text - txt - csv (StarCalc)"), pv("FilterOptions", opts)))


PARAGRAPH_BREAK = 0


class Writer:
    """Write a Writer document through the API, block by block: headings, paragraphs and tables."""

    def __init__(self, o) -> None:
        self.doc = o.desktop.loadComponentFromURL("private:factory/swriter", "_blank", 0, (pv("Hidden", True),))
        self.text = self.doc.Text
        self.cur = self.text.createTextCursor()
        self.first = True

    def _para(self, style: str) -> None:
        if not self.first:
            self.text.insertControlCharacter(self.cur, PARAGRAPH_BREAK, False)
        self.first = False
        self.cur.ParaStyleName = style

    def heading(self, text: str, level: int = 1) -> "Writer":
        self._para(f"Heading {level}")
        self.text.insertString(self.cur, text, False)
        return self

    def paragraph(self, text: str, bold: bool = False) -> "Writer":
        self._para("Standard")
        self.cur.CharWeight = 150.0 if bold else 100.0
        self.text.insertString(self.cur, text, False)
        self.cur.CharWeight = 100.0
        return self

    def table(self, rows) -> "Writer":
        self._para("Standard")
        t = self.doc.createInstance("com.sun.star.text.TextTable")
        t.initialize(len(rows), len(rows[0]))
        self.text.insertTextContent(self.cur, t, False)
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                t.getCellByPosition(c, r).setString(str(value))
        return self

    def save(self, path, filter_name: str = "writer8") -> None:
        try:
            self.doc.storeToURL(uno.systemPathToFileUrl(str(path)), (pv("FilterName", filter_name),))
        finally:
            self.doc.close(True)
