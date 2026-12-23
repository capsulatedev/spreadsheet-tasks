"""Recalculate a workbook with headless LibreOffice, and change input cells to see whether formulas follow.

A saved .ods holds each formula's last result. A program can write any result next to any formula, so the verifiers
never trust those cached results: LibreOffice opens the file in a private profile that recalculates everything on
load (ODF and OOXML alike) and saves an .ods copy, and the checks read that copy. The same path turns an .xlsx into
.ods, so one reader serves both formats.

`perturb` writes a copy of a workbook with some input cells changed. After a recalculation, a formula that really
reads those inputs moves; a typed number does not. That is how "use formulas" is checked without parsing formulas.
"""

from __future__ import annotations

import datetime as dt

import os
import re
import shutil
import subprocess
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

from .ods import NS, parse_addr, q

RECALC_TIMEOUT = 180

_PROFILE_XCU = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Calc/Formula/Load"><prop oor:name="ODFRecalcMode" oor:op="fuse"><value>0</value></prop></item>
<item oor:path="/org.openoffice.Office.Calc/Formula/Load"><prop oor:name="OOXMLRecalcMode" oor:op="fuse"><value>0</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Misc"><prop oor:name="FirstRun" oor:op="fuse"><value>false</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Misc"><prop oor:name="ShowTipOfTheDay" oor:op="fuse"><value>false</value></prop></item>
</oor:items>
"""


class RecalcError(Exception):
    """LibreOffice is missing, failed, or produced no file."""


def soffice_path() -> str:
    exe = os.environ.get("SOFFICE") or shutil.which("soffice") or shutil.which("libreoffice")
    for guess in ("/usr/bin/soffice", "/usr/lib/libreoffice/program/soffice", "/opt/libreoffice/program/soffice"):
        if not exe and os.path.exists(guess):
            exe = guess
    if not exe:
        raise RecalcError("LibreOffice (soffice) is not installed or not on PATH; set SOFFICE to its path")
    return exe


def recalc(paths: List[Path], workdir: Path) -> List[Path]:
    """Recalculate each file in one LibreOffice run and return the .ods copies, in order.

    Each input must have a distinct file stem; the copies land in workdir/out.
    """
    return convert(paths, workdir, "ods")


def convert(paths: List[Path], workdir: Path, to: str) -> List[Path]:
    """Open each file in one headless LibreOffice run, in a private profile, and save it as `to` (a file extension
    such as ods or odt, or 'ext:Filter Name'). Returns the copies in workdir/out, in order."""
    stems = [p.stem for p in paths]
    if len(set(stems)) != len(stems):
        raise ValueError("recalc needs distinct file names")
    profile = workdir / "lo-profile"
    (profile / "user").mkdir(parents=True, exist_ok=True)
    (profile / "user" / "registrymodifications.xcu").write_text(_PROFILE_XCU, encoding="utf-8")
    out = workdir / "out"
    out.mkdir(exist_ok=True)
    env = dict(os.environ)
    env.pop("DISPLAY", None)  # headless: never touch the desktop the agent used
    env["SAL_USE_VCLPLUGIN"] = "svp"
    cmd = [
        soffice_path(),
        f"-env:UserInstallation={profile.resolve().as_uri()}",
        "--headless",
        "--invisible",
        "--norestore",
        "--nologo",
        "--nodefault",
        "--nolockcheck",
        "--convert-to",
        to,
        "--outdir",
        str(out),
        *[str(p) for p in paths],
    ]
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=RECALC_TIMEOUT, env=env)
    except subprocess.TimeoutExpired as e:
        raise RecalcError(f"LibreOffice did not finish within {RECALC_TIMEOUT} s") from e
    results = []
    ext = to.split(":", 1)[0]
    for p in paths:
        dest = out / f"{p.stem}.{ext}"
        if not dest.is_file() or dest.stat().st_size == 0:
            tail = (proc.stderr or b"").decode("utf-8", "replace").strip()[-400:]
            raise RecalcError(f"LibreOffice could not open {p.name} (exit {proc.returncode}){': ' + tail if tail else ''}")
        results.append(dest)
    return results


# ---- perturbation -----------------------------------------------------------------------------------------------------

Edit = Dict[Tuple[str, str], Union[float, str, dt.date]]  # (sheet, "C3") -> new value


def _register_namespaces(raw: bytes) -> List[Tuple[str, str]]:
    """Keep the document's own prefixes when ElementTree writes it back, and return them."""
    import io

    found = []
    for _, (prefix, uri) in ET.iterparse(io.BytesIO(raw), events=("start-ns",)):
        found.append((prefix, uri))
        try:
            ET.register_namespace(prefix, uri)
        except ValueError:
            pass  # reserved prefixes such as 'xml'
    return found


def _serialize(root: ET.Element, namespaces: List[Tuple[str, str]]) -> bytes:
    """ElementTree drops a namespace that only appears inside attribute values, such as 'of:' in every formula
    (table:formula="of:=SUM(...)"), so declare every original prefix again on the root element."""
    body = ET.tostring(root)
    end = body.index(b">")
    head = body[:end]
    extra = b""
    for prefix, uri in namespaces:
        decl = (f'xmlns:{prefix}="' if prefix else 'xmlns="').encode()
        if decl not in head and decl not in extra:
            extra += b" " + decl + uri.encode() + b'"'
    if head.endswith(b"/"):
        head = head[:-1] + extra + b"/"
    else:
        head = head + extra
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + head + body[end:]


def _expand_rows(table: ET.Element, row_index: int) -> ET.Element:
    """Return the row element for row_index, splitting a repeated row if needed (direct children and groups)."""
    r = 0
    order: List[Tuple[ET.Element, ET.Element]] = []

    def walk(el: ET.Element) -> None:
        for child in list(el):
            if child.tag == q("table:table-row"):
                order.append((el, child))
            elif child.tag in (q("table:table-header-rows"), q("table:table-row-group"), q("table:table-rows")):
                walk(child)

    walk(table)
    for parent, row in order:
        n = int(row.get(q("table:number-rows-repeated"), "1"))
        if r <= row_index < r + n:
            if n == 1:
                return row
            before, after = row_index - r, r + n - row_index - 1
            idx = list(parent).index(row)
            parts = []
            for count in (before, 1, after):
                if count:
                    copy = ET.fromstring(ET.tostring(row))
                    if count == 1:
                        copy.attrib.pop(q("table:number-rows-repeated"), None)
                    else:
                        copy.set(q("table:number-rows-repeated"), str(count))
                    parts.append((count, copy))
            parent.remove(row)
            for k, (_, el) in enumerate(parts):
                parent.insert(idx + k, el)
            return parts[1][1] if before else parts[0][1]
        r += n
    # Past the last row: append rows up to it.
    parent = order[-1][0] if order else table
    new = ET.SubElement(parent, q("table:table-row"))
    if row_index > r:
        new.set(q("table:number-rows-repeated"), str(row_index - r))
        ET.SubElement(new, q("table:table-cell"))
        new = ET.SubElement(parent, q("table:table-row"))
    return new


def _expand_cell(row: ET.Element, col_index: int) -> ET.Element:
    c = 0
    cells = [el for el in row if el.tag in (q("table:table-cell"), q("table:covered-table-cell"))]
    for el in cells:
        n = int(el.get(q("table:number-columns-repeated"), "1"))
        if c <= col_index < c + n:
            if n == 1:
                return el
            before, after = col_index - c, c + n - col_index - 1
            idx = list(row).index(el)
            parts = []
            for count in (before, 1, after):
                if count:
                    copy = ET.fromstring(ET.tostring(el))
                    if count == 1:
                        copy.attrib.pop(q("table:number-columns-repeated"), None)
                    else:
                        copy.set(q("table:number-columns-repeated"), str(count))
                    parts.append(copy)
            row.remove(el)
            for k, part in enumerate(parts):
                row.insert(idx + k, part)
            return parts[1] if before else parts[0]
        c += n
    new = None
    while c <= col_index:
        new = ET.SubElement(row, q("table:table-cell"))
        c += 1
    assert new is not None
    return new


def _set_value(cell: ET.Element, value: Union[float, str, dt.date]) -> None:
    for k in list(cell.attrib):
        if k.startswith("{%s}" % NS["office"]) or k == q("table:formula") or k.startswith("{%s}" % NS["calcext"]):
            del cell.attrib[k]
    for child in list(cell):
        if child.tag == q("text:p"):
            cell.remove(child)
    p = ET.Element(q("text:p"))
    if isinstance(value, str):
        cell.set(q("office:value-type"), "string")
        p.text = value
    elif isinstance(value, dt.date):
        cell.set(q("office:value-type"), "date")
        cell.set(q("office:date-value"), value.isoformat())
        p.text = value.isoformat()
    else:
        cell.set(q("office:value-type"), "float")
        cell.set(q("office:value"), repr(float(value)))
        p.text = repr(float(value))
    cell.insert(0, p)


def _strip_cached(root: ET.Element) -> int:
    """Remove every formula's cached result, so LibreOffice must compute it. Returns how many were removed."""
    n = 0
    for cell in root.iter(q("table:table-cell")):
        if cell.get(q("table:formula")) is None:
            continue
        for k in list(cell.attrib):
            if k.startswith("{%s}" % NS["office"]) or k == q("calcext:value-type"):
                del cell.attrib[k]
        for child in list(cell):
            if child.tag == q("text:p"):
                cell.remove(child)
        n += 1
    return n


def rewrite(src: Path, dest: Path, edits: Optional[Edit] = None, strip: bool = True) -> None:
    """Copy the workbook src to dest, with the given cells set to new constant values and, by default, every cached
    formula result removed."""
    with zipfile.ZipFile(src) as zf:
        raw = zf.read("content.xml")
        namespaces = _register_namespaces(raw)
        root = ET.fromstring(raw)
        sheet_el = {t.get(q("table:name")): t for t in root.iter(q("table:table"))}
        for (sheet, ref), value in (edits or {}).items():
            table = sheet_el.get(sheet)
            if table is None:
                raise KeyError(f"no sheet {sheet!r} to change")
            r, c = parse_addr(ref)
            _set_value(_expand_cell(_expand_rows(table, r), c), value)
        if strip:
            _strip_cached(root)
        new_content = _serialize(root, namespaces)
        with zipfile.ZipFile(dest, "w") as out:
            for info in zf.infolist():
                if info.filename == "mimetype":
                    out.writestr(info, zf.read(info), compress_type=zipfile.ZIP_STORED)
            for info in zf.infolist():
                if info.filename == "mimetype":
                    continue
                data = new_content if info.filename == "content.xml" else zf.read(info)
                out.writestr(info.filename, data, compress_type=zipfile.ZIP_DEFLATED)


def perturb(src: Path, dest: Path, edits: Edit) -> None:
    rewrite(src, dest, edits)


def safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", text).strip("-") or "file"


def scratch_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="calcverify-"))
