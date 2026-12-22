"""Read an OpenDocument spreadsheet (.ods) with the standard library only.

What the verifiers need from a saved workbook: each cell's value, type, formula and resolved style; the data styles
(currency, percentage, decimals); content validations; conditional formats; AutoFilter ranges; pivot tables (data
pilots); charts; and the per-sheet view settings (frozen rows) from settings.xml. Python 3.9 or newer, no packages.
"""

from __future__ import annotations

import io
import re
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple, Union

NS = {
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "style": "urn:oasis:names:tc:opendocument:xmlns:style:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "fo": "urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0",
    "number": "urn:oasis:names:tc:opendocument:xmlns:datastyle:1.0",
    "draw": "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0",
    "xlink": "http://www.w3.org/1999/xlink",
    "chart": "urn:oasis:names:tc:opendocument:xmlns:chart:1.0",
    "calcext": "urn:org:documentfoundation:names:experimental:calc:xmlns:calcext:1.0",
    "config": "urn:oasis:names:tc:opendocument:xmlns:config:1.0",
    "loext": "urn:org:documentfoundation:names:experimental:office:xmlns:loext:1.0",
    "svg": "urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0",
}

MAX_CELLS = 2_000_000  # a guard against a file that repeats a cell a billion times


def q(name: str) -> str:
    """'table:table-cell' -> '{urn:...table:1.0}table-cell'."""
    prefix, local = name.split(":", 1)
    return "{%s}%s" % (NS[prefix], local)


class NotASpreadsheet(Exception):
    """The file is missing, not a zip, or not an OpenDocument spreadsheet."""


# ---- addresses --------------------------------------------------------------------------------------------------------

_ADDR = re.compile(r"^\$?([A-Za-z]{1,3})\$?(\d+)$")


def col_index(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def col_letters(index: int) -> str:
    out = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        out = chr(65 + rem) + out
    return out


def parse_addr(addr: str) -> Tuple[int, int]:
    """'B7' -> (row 6, col 1), zero based."""
    m = _ADDR.match(addr.strip())
    if not m:
        raise ValueError(f"not a cell address: {addr!r}")
    return int(m.group(2)) - 1, col_index(m.group(1))


def addr(row: int, col: int) -> str:
    return f"{col_letters(col)}{row + 1}"


@dataclass(frozen=True)
class Range:
    sheet: Optional[str]
    r1: int
    c1: int
    r2: int
    c2: int

    def __contains__(self, rc: Tuple[int, int]) -> bool:
        r, c = rc
        return self.r1 <= r <= self.r2 and self.c1 <= c <= self.c2

    def covers(self, other: "Range") -> bool:
        return self.r1 <= other.r1 and self.c1 <= other.c1 and self.r2 >= other.r2 and self.c2 >= other.c2

    def __str__(self) -> str:
        s = f"{self.sheet}." if self.sheet else ""
        return f"{s}{addr(self.r1, self.c1)}:{addr(self.r2, self.c2)}"


def _unquote_sheet(name: str) -> str:
    name = name.lstrip("$")
    if len(name) >= 2 and name[0] == "'" and name[-1] == "'":
        name = name[1:-1].replace("''", "'")
    return name


def parse_range(text: str) -> Range:
    """'Orders.A1:Orders.I61', '$Orders.$A$1:.$I$61', 'Orders.I2', "'My Sheet'.A1:B2" -> Range."""
    text = text.strip()
    parts = _split_range(text)
    if len(parts) == 1:
        parts = parts * 2
    sheets = []
    cells = []
    for part in parts:
        if "." in part:
            sh, _, cell = part.rpartition(".")
            sheets.append(_unquote_sheet(sh) if sh else None)
        else:
            sheets.append(None)
            cell = part
        cells.append(parse_addr(cell))
    sheet = sheets[0] or sheets[1]
    (r1, c1), (r2, c2) = cells
    return Range(sheet, min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2))


def _split_range(text: str) -> List[str]:
    """Split on the ':' that is not inside a quoted sheet name."""
    out, cur, quoted = [], "", False
    for ch in text:
        if ch == "'":
            quoted = not quoted
        if ch == ":" and not quoted:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return out


def parse_ranges(text: str) -> List[Range]:
    """A space separated list of ranges (ODF cell-range-address-list)."""
    out = []
    for part in _split_spaces(text):
        if part:
            out.append(parse_range(part))
    return out


def _split_spaces(text: str) -> List[str]:
    out, cur, quoted = [], "", False
    for ch in text:
        if ch == "'":
            quoted = not quoted
        if ch == " " and not quoted:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return out


# ---- styles -----------------------------------------------------------------------------------------------------------


@dataclass
class DataStyle:
    name: str
    kind: str  # number, currency, percentage, date, time, boolean, text
    decimals: Optional[int] = None
    currency_symbol: Optional[str] = None
    grouping: bool = False
    maps: List[str] = field(default_factory=list)  # style names applied by style:map (negative numbers in red, ...)


@dataclass
class CellStyle:
    name: str
    parent: Optional[str] = None
    data_style: Optional[str] = None
    bold: Optional[bool] = None
    background: Optional[str] = None  # '#rrggbb' or 'transparent'
    color: Optional[str] = None


@dataclass
class ResolvedStyle:
    bold: bool = False
    background: Optional[str] = None
    color: Optional[str] = None
    data_style: Optional[DataStyle] = None


# ---- workbook parts ---------------------------------------------------------------------------------------------------

Value = Union[float, str, bool, None]


@dataclass
class Cell:
    vtype: Optional[str] = None  # float, percentage, currency, date, time, boolean, string, error, or None for empty
    value: Value = None  # float for numbers, ISO text for dates and times, bool, str
    text: str = ""  # the text LibreOffice displayed
    formula: Optional[str] = None  # without its 'of:' namespace, e.g. '=SUM([.F2:.F61])'
    style: Optional[str] = None  # the cell's own style name (the row's or column's default if it has none)
    validation: Optional[str] = None

    @property
    def empty(self) -> bool:
        return self.vtype is None and self.formula is None

    def key(self) -> Tuple:
        """What 'unchanged' compares: the kind of value, the value and the formula. A number is a number whatever its
        format (float, currency, percentage), so a format change alone is not a changed value."""
        v = self.value
        kind = self.vtype
        if isinstance(v, float):
            v = round(v, 9)
            kind = "number"
        elif kind == "string" and v == "":
            kind = None
        return (kind, v, self.formula)


@dataclass
class ConditionalFormat:
    ranges: List[Range]
    conditions: List[Tuple[str, str, Optional[str]]]  # (condition text, applied style name, base cell)
    kind: str = "condition"  # condition, color-scale, data-bar, icon-set, date-is


@dataclass
class Validation:
    name: str
    condition: str
    allow_empty: bool
    display_list: str  # unsorted, sort-ascending, none
    error_display: bool
    error_type: str  # stop, warning, information


@dataclass
class Pilot:
    name: str
    target: Range
    source: Optional[Range]
    fields: List[Dict[str, str]]  # source-field-name, orientation, function, is-data-layout-field, selected-page
    filters: List[Dict[str, str]]
    hidden_members: Dict[str, List[str]]  # field -> members not shown


@dataclass
class Chart:
    sheet: str
    anchor: Optional[str]
    chart_class: str  # e.g. 'chart:bar'
    vertical: bool  # ODF: True means horizontal bars
    title: str
    legend: bool
    series: List[Dict[str, Optional[str]]]  # values, label, class
    categories: List[str]
    stacked: bool = False
    percent: bool = False
    three_d: bool = False


@dataclass
class Sheet:
    name: str
    cells: Dict[Tuple[int, int], Cell] = field(default_factory=dict)
    column_styles: List[Tuple[int, int, str]] = field(default_factory=list)  # (first col, last col, default cell style)
    hidden_rows: List[int] = field(default_factory=list)
    filtered_rows: List[int] = field(default_factory=list)
    conditional_formats: List[ConditionalFormat] = field(default_factory=list)
    charts: List[Chart] = field(default_factory=list)
    shape_count: int = 0

    def get(self, ref: Union[str, Tuple[int, int]]) -> Cell:
        rc = parse_addr(ref) if isinstance(ref, str) else ref
        return self.cells.get(rc) or Cell()

    def value(self, ref: Union[str, Tuple[int, int]]) -> Value:
        return self.get(ref).value

    @property
    def max_row(self) -> int:
        return max((r for (r, _), c in self.cells.items() if not c.empty), default=-1)

    @property
    def max_col(self) -> int:
        return max((c for (_, c), cell in self.cells.items() if not cell.empty), default=-1)

    def nonempty(self) -> Iterator[Tuple[Tuple[int, int], Cell]]:
        for rc in sorted(self.cells):
            cell = self.cells[rc]
            if not cell.empty:
                yield rc, cell

    def row(self, r: int, c1: int = 0, c2: Optional[int] = None) -> List[Cell]:
        c2 = self.max_col if c2 is None else c2
        return [self.get((r, c)) for c in range(c1, c2 + 1)]

    def snapshot(self) -> Dict[Tuple[int, int], Tuple]:
        return {rc: cell.key() for rc, cell in self.nonempty()}

    def column_style(self, col: int) -> Optional[str]:
        for c1, c2, name in self.column_styles:
            if c1 <= col <= c2:
                return name
        return None


@dataclass
class Workbook:
    path: Path
    sheets: Dict[str, Sheet]
    cell_styles: Dict[str, CellStyle]
    data_styles: Dict[str, DataStyle]
    validations: Dict[str, Validation]
    database_ranges: List[Dict[str, str]]
    pilots: List[Pilot]
    named_ranges: Dict[str, str]
    view: Dict[str, Dict[str, str]]  # sheet -> view setting -> value (from settings.xml)
    active_sheet: Optional[str]
    mimetype: str
    generator: str

    def sheet_names(self) -> List[str]:
        return list(self.sheets)

    def sheet(self, name: str) -> Sheet:
        if name not in self.sheets:
            raise KeyError(f"no sheet named {name!r} (sheets: {', '.join(self.sheets)})")
        return self.sheets[name]

    def style_of(self, sheet: Sheet, rc: Tuple[int, int]) -> ResolvedStyle:
        cell = sheet.cells.get(rc)
        name = (cell.style if cell else None) or sheet.column_style(rc[1]) or "Default"
        return self.resolve(name)

    def resolve(self, name: Optional[str]) -> ResolvedStyle:
        out = ResolvedStyle()
        seen = set()
        chain = []
        while name and name not in seen and name in self.cell_styles:
            seen.add(name)
            chain.append(self.cell_styles[name])
            name = self.cell_styles[name].parent
        for st in reversed(chain):  # the parent first, the child wins
            if st.bold is not None:
                out.bold = st.bold
            if st.background is not None:
                out.background = st.background
            if st.color is not None:
                out.color = st.color
            if st.data_style is not None:
                out.data_style = self.data_styles.get(st.data_style)
        return out


# ---- parsing ----------------------------------------------------------------------------------------------------------


def _attr(el: ET.Element, name: str, default: Optional[str] = None) -> Optional[str]:
    return el.get(q(name), default)


def _text(el: ET.Element) -> str:
    """The text of a cell or title: its text:p paragraphs joined by newlines, spans and spaces included."""
    paras = []
    for p in el.findall(q("text:p")):
        paras.append(_inline_text(p))
    return "\n".join(paras)


def _inline_text(el: ET.Element) -> str:
    out = el.text or ""
    for child in el:
        if child.tag == q("text:s"):
            out += " " * int(_attr(child, "text:c", "1") or 1)
        elif child.tag == q("text:tab"):
            out += "\t"
        elif child.tag == q("text:line-break"):
            out += "\n"
        else:
            out += _inline_text(child)
        out += child.tail or ""
    return out


def _cell(el: ET.Element) -> Cell:
    vtype = _attr(el, "office:value-type")
    if _attr(el, "calcext:value-type") == "error":
        vtype = "error"  # a formula that fails: #N/A, #VALUE!, Err:502 ...
    formula = _attr(el, "table:formula")
    if formula is not None:
        formula = formula.split(":", 1)[1] if re.match(r"^[a-z]+:=", formula) else formula
    text = _text(el)
    value: Value = None
    if vtype in ("float", "percentage", "currency"):
        try:
            value = float(_attr(el, "office:value", "nan") or "nan")
        except ValueError:
            value = None
    elif vtype == "date":
        value = _attr(el, "office:date-value")
    elif vtype == "time":
        value = _attr(el, "office:time-value")
    elif vtype == "boolean":
        value = (_attr(el, "office:boolean-value") or "").lower() == "true"
    elif vtype == "string":
        sv = _attr(el, "office:string-value")
        value = sv if sv is not None else text
    elif vtype == "error":
        value = text
    return Cell(
        vtype=vtype,
        value=value,
        text=text,
        formula=formula,
        style=_attr(el, "table:style-name"),
        validation=_attr(el, "table:content-validation-name"),
    )


def _rows(table: ET.Element) -> Iterator[Tuple[ET.Element, bool]]:
    """Rows in order, through header-rows, row-groups and soft page breaks. Yields (row, is_visible_attr)."""
    for child in table:
        if child.tag == q("table:table-row"):
            yield child, True
        elif child.tag in (q("table:table-header-rows"), q("table:table-row-group"), q("table:table-rows")):
            yield from _rows(child)


def _columns(table: ET.Element) -> Iterator[ET.Element]:
    for child in table:
        if child.tag == q("table:table-column"):
            yield child
        elif child.tag in (q("table:table-header-columns"), q("table:table-column-group"), q("table:table-columns")):
            yield from _columns(child)


def _parse_sheet(table: ET.Element) -> Sheet:
    sheet = Sheet(name=_attr(table, "table:name") or "")
    col = 0
    for c in _columns(table):
        n = int(_attr(c, "table:number-columns-repeated", "1") or 1)
        st = _attr(c, "table:default-cell-style-name")
        if st and st != "Default":
            sheet.column_styles.append((col, col + n - 1, st))
        col += n
    r = 0
    budget = MAX_CELLS
    for row, _ in _rows(table):
        rrep = int(_attr(row, "table:number-rows-repeated", "1") or 1)
        vis = _attr(row, "table:visibility", "visible")
        row_style = _attr(row, "table:default-cell-style-name")
        cells: List[Tuple[int, Cell]] = []
        c = 0
        for el in row:
            if el.tag not in (q("table:table-cell"), q("table:covered-table-cell")):
                continue
            crep = int(_attr(el, "table:number-columns-repeated", "1") or 1)
            cell = _cell(el)
            if cell.style is None and row_style:
                cell.style = row_style
            if not cell.empty or cell.validation or (cell.style and cell.style != "Default"):
                # Repeated empty styled cells are stored only up to a sane width.
                for k in range(min(crep, 1024 if cell.empty else crep)):
                    cells.append((c + k, cell))
            c += crep
        interesting = any(not cell.empty or cell.validation for _, cell in cells)
        count = rrep if interesting else 0
        if interesting and rrep > 1 and all(cell.empty for _, cell in cells):
            count = min(rrep, 1000)  # validation on empty rows: 1,000 rows are enough to judge a range
        for k in range(count):
            for cc, cell in cells:
                budget -= 1
                if budget < 0:
                    raise NotASpreadsheet("the sheet has more cells than a verifier reads")
                sheet.cells[(r + k, cc)] = cell
        if vis in ("collapse", "filter") and rrep < 100000:
            (sheet.filtered_rows if vis == "filter" else sheet.hidden_rows).extend(range(r, r + rrep))
        r += rrep
    cfs = table.find(q("calcext:conditional-formats"))
    if cfs is not None:
        for cf in cfs.findall(q("calcext:conditional-format")):
            ranges = parse_ranges(_attr(cf, "calcext:target-range-address", "") or "")
            conds = []
            kind = "condition"
            for cond in cf:
                if cond.tag == q("calcext:condition"):
                    conds.append((_attr(cond, "calcext:value", "") or "", _attr(cond, "calcext:apply-style-name", "") or "", _attr(cond, "calcext:base-cell-address")))
                elif cond.tag == q("calcext:date-is"):
                    conds.append(("date-is " + (_attr(cond, "calcext:date", "") or ""), _attr(cond, "calcext:style", "") or "", None))
                else:
                    kind = cond.tag.split("}", 1)[1]
            sheet.conditional_formats.append(ConditionalFormat(ranges, conds, kind))
    return sheet


def _parse_styles(root: ET.Element, cell_styles: Dict[str, CellStyle], data_styles: Dict[str, DataStyle]) -> None:
    for container in (root.find(q("office:styles")), root.find(q("office:automatic-styles"))):
        if container is None:
            continue
        for el in container:
            tag = el.tag
            name = _attr(el, "style:name")
            if not name:
                continue
            if tag == q("style:style") and _attr(el, "style:family") == "table-cell":
                cs = CellStyle(name=name, parent=_attr(el, "style:parent-style-name"), data_style=_attr(el, "style:data-style-name"))
                tp = el.find(q("style:text-properties"))
                if tp is not None:
                    fw = _attr(tp, "fo:font-weight")
                    if fw is not None:
                        cs.bold = fw in ("bold", "600", "700", "800", "900")
                    cs.color = _attr(tp, "fo:color")
                cp = el.find(q("style:table-cell-properties"))
                if cp is not None:
                    cs.background = _attr(cp, "fo:background-color")
                cell_styles[name] = cs
                # Conditional formats (calcext:apply-style-name) name a style by its display name, which differs
                # from style:name when it has spaces ("Cancelled Order" is stored as "Cancelled_20_Order").
                shown = _attr(el, "style:display-name")
                if shown and shown != name:
                    cell_styles.setdefault(shown, cs)
            elif tag.startswith("{%s}" % NS["number"]) and tag.endswith("-style"):
                kind = tag.split("}", 1)[1][: -len("-style")]
                ds = DataStyle(name=name, kind=kind)
                n = el.find(q("number:number"))
                if n is not None:
                    dp = _attr(n, "number:decimal-places")
                    ds.decimals = int(dp) if dp is not None else None
                    ds.grouping = (_attr(n, "number:grouping") or "") == "true"
                sym = el.find(q("number:currency-symbol"))
                if sym is not None:
                    ds.currency_symbol = (sym.text or "").strip()
                ds.maps = [_attr(m, "style:apply-style-name") or "" for m in el.findall(q("style:map"))]
                data_styles[name] = ds


def _parse_settings(raw: bytes) -> Tuple[Dict[str, Dict[str, str]], Optional[str]]:
    view: Dict[str, Dict[str, str]] = {}
    active = None
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return view, active
    for item_set in root.iter(q("config:config-item-set")):
        if _attr(item_set, "config:name") != "ooo:view-settings":
            continue
        for views in item_set.iter(q("config:config-item-map-indexed")):
            if _attr(views, "config:name") != "Views":
                continue
            entry = views.find(q("config:config-item-map-entry"))
            if entry is None:
                continue
            for it in entry.findall(q("config:config-item")):
                if _attr(it, "config:name") == "ActiveTable":
                    active = it.text
            for named in entry.findall(q("config:config-item-map-named")):
                if _attr(named, "config:name") != "Tables":
                    continue
                for tab in named.findall(q("config:config-item-map-entry")):
                    props = {(_attr(it, "config:name") or ""): (it.text or "") for it in tab.findall(q("config:config-item"))}
                    view[_attr(tab, "config:name") or ""] = props
    return view, active


def _parse_chart(zf: zipfile.ZipFile, href: str, sheet: str, anchor: Optional[str]) -> Optional[Chart]:
    href = href[2:] if href.startswith("./") else href
    try:
        root = ET.fromstring(zf.read(f"{href}/content.xml"))
    except (KeyError, ET.ParseError):
        return None
    chart = root.find(f".//{q('chart:chart')}")
    if chart is None:
        return None
    styles: Dict[str, Dict[str, str]] = {}
    auto = root.find(q("office:automatic-styles"))
    if auto is not None:
        for st in auto.findall(q("style:style")):
            props = st.find(q("style:chart-properties"))
            if props is not None:
                styles[_attr(st, "style:name") or ""] = {k.split("}", 1)[1]: v for k, v in props.attrib.items()}
    title_el = chart.find(q("chart:title"))
    plot = chart.find(q("chart:plot-area"))
    pprops = styles.get(_attr(plot, "chart:style-name", "") or "", {}) if plot is not None else {}
    series = []
    categories = []
    if plot is not None:
        for s in plot.findall(q("chart:series")):
            series.append(
                {
                    "values": _attr(s, "chart:values-cell-range-address"),
                    "label": _attr(s, "chart:label-cell-address"),
                    "class": _attr(s, "chart:class"),
                }
            )
        for axis in plot.findall(q("chart:axis")):
            cat = axis.find(q("chart:categories"))
            if cat is not None:
                categories.append(_attr(cat, "table:cell-range-address") or "")
    return Chart(
        sheet=sheet,
        anchor=anchor,
        chart_class=_attr(chart, "chart:class", "") or "",
        vertical=pprops.get("vertical") == "true",
        title=_text(title_el) if title_el is not None else "",
        legend=chart.find(q("chart:legend")) is not None,
        series=series,
        categories=categories,
        stacked=pprops.get("stacked") == "true",
        percent=pprops.get("percentage") == "true",
        three_d=pprops.get("three-dimensional") == "true",
    )


def load(path: Union[str, Path]) -> Workbook:
    path = Path(path)
    if not path.is_file():
        raise NotASpreadsheet(f"{path.name} does not exist")
    try:
        zf = zipfile.ZipFile(io.BytesIO(path.read_bytes()))
    except zipfile.BadZipFile as e:
        raise NotASpreadsheet(f"{path.name} is not an OpenDocument file (not a zip archive)") from e
    with zf:
        names = set(zf.namelist())
        mimetype = zf.read("mimetype").decode("ascii", "replace").strip() if "mimetype" in names else ""
        if "content.xml" not in names:
            raise NotASpreadsheet(f"{path.name} has no content.xml")
        try:
            content = ET.fromstring(zf.read("content.xml"))
            styles_root = ET.fromstring(zf.read("styles.xml")) if "styles.xml" in names else None
        except ET.ParseError as e:
            raise NotASpreadsheet(f"{path.name}: content.xml is not well formed ({e})") from e
        spreadsheet = content.find(f"{q('office:body')}/{q('office:spreadsheet')}")
        if spreadsheet is None:
            raise NotASpreadsheet(f"{path.name} is not a spreadsheet document")
        cell_styles: Dict[str, CellStyle] = {}
        data_styles: Dict[str, DataStyle] = {}
        if styles_root is not None:
            _parse_styles(styles_root, cell_styles, data_styles)
        _parse_styles(content, cell_styles, data_styles)

        sheets: Dict[str, Sheet] = {}
        for table in spreadsheet.findall(q("table:table")):
            sheet = _parse_sheet(table)
            for frame in table.iter(q("draw:frame")):
                sheet.shape_count += 1
                obj = frame.find(q("draw:object"))
                if obj is None:
                    continue
                anchor = _attr(frame, "table:end-cell-address")
                chart = _parse_chart(zf, _attr(obj, "xlink:href", "") or "", sheet.name, anchor)
                if chart is not None:
                    sheet.charts.append(chart)
            sheets[sheet.name] = sheet

        validations: Dict[str, Validation] = {}
        cv = spreadsheet.find(q("table:content-validations"))
        if cv is not None:
            for v in cv.findall(q("table:content-validation")):
                err = v.find(q("table:error-message"))
                validations[_attr(v, "table:name") or ""] = Validation(
                    name=_attr(v, "table:name") or "",
                    condition=_attr(v, "table:condition", "") or "",
                    allow_empty=(_attr(v, "table:allow-empty-cell", "true") == "true"),
                    display_list=_attr(v, "table:display-list", "unsorted") or "unsorted",
                    error_display=err is not None and _attr(err, "table:display", "false") == "true",
                    error_type=(_attr(err, "table:message-type", "stop") or "stop") if err is not None else "stop",
                )

        dbranges = []
        dbs = spreadsheet.find(q("table:database-ranges"))
        if dbs is not None:
            for d in dbs.findall(q("table:database-range")):
                dbranges.append({k.split("}", 1)[1]: v for k, v in d.attrib.items()})
        # A sheet-local AutoFilter (LibreOffice 7.x and later write the anonymous range inside the sheet's own block).
        for table in spreadsheet.findall(q("table:table")):
            for d in table.iter(q("table:database-range")):
                entry = {k.split("}", 1)[1]: v for k, v in d.attrib.items()}
                if entry not in dbranges:
                    dbranges.append(entry)

        pilots = []
        dps = spreadsheet.find(q("table:data-pilot-tables"))
        if dps is not None:
            for p in dps.findall(q("table:data-pilot-table")):
                src = p.find(q("table:source-cell-range"))
                fields = []
                hidden: Dict[str, List[str]] = {}
                for f in p.findall(q("table:data-pilot-field")):
                    fields.append({k.split("}", 1)[1]: v for k, v in f.attrib.items()})
                    fname = _attr(f, "table:source-field-name") or ""
                    for m in f.iter(q("table:data-pilot-member")):
                        if _attr(m, "table:display", "true") == "false":
                            hidden.setdefault(fname, []).append(_attr(m, "table:name") or "")
                filters = []
                if src is not None:
                    for cond in src.iter(q("table:filter-condition")):
                        filters.append({k.split("}", 1)[1]: v for k, v in cond.attrib.items()})
                target = _attr(p, "table:target-range-address") or ""
                pilots.append(
                    Pilot(
                        name=_attr(p, "table:name") or "",
                        target=parse_range(target) if target else Range(None, 0, 0, 0, 0),
                        source=parse_range(_attr(src, "table:cell-range-address") or "") if src is not None else None,
                        fields=fields,
                        filters=filters,
                        hidden_members=hidden,
                    )
                )

        named = {}
        ne = spreadsheet.find(q("table:named-expressions"))
        if ne is not None:
            for n in ne:
                named[_attr(n, "table:name") or ""] = _attr(n, "table:cell-range-address") or _attr(n, "table:expression") or ""

        view, active = ({}, None)
        if "settings.xml" in names:
            view, active = _parse_settings(zf.read("settings.xml"))
        generator = ""
        if "meta.xml" in names:
            try:
                gen = ET.fromstring(zf.read("meta.xml")).find(f".//{{urn:oasis:names:tc:opendocument:xmlns:meta:1.0}}generator")
                generator = (gen.text or "") if gen is not None else ""
            except ET.ParseError:
                pass

    return Workbook(
        path=path,
        sheets=sheets,
        cell_styles=cell_styles,
        data_styles=data_styles,
        validations=validations,
        database_ranges=dbranges,
        pilots=pilots,
        named_ranges=named,
        view=view,
        active_sheet=active,
        mimetype=mimetype,
        generator=generator,
    )
