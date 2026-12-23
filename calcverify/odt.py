"""Read an OpenDocument text document (.odt) with the standard library only.

What the verifiers need from a memo or a note written in LibreOffice Writer: its headings with their outline level,
its paragraphs in order, its tables as rows of cell texts, and all of its text. Python 3.9 or newer, no packages.
"""

from __future__ import annotations

import io
import re
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Union

from .ods import NS, q

TEXT_MIMETYPE = "application/vnd.oasis.opendocument.text"


class NotATextDocument(Exception):
    """The file is missing, not a zip, or not an OpenDocument text document."""


@dataclass
class Block:
    kind: str  # "heading", "paragraph" or "table"
    text: str = ""  # a heading's or paragraph's text; a table's cells joined by tabs and newlines
    level: int = 0  # a heading's outline level (1 for Heading 1); 0 for anything else
    style: str = ""  # the paragraph style as written (an automatic style such as P1, or Heading_20_1)
    rows: List[List[str]] = field(default_factory=list)  # a table's cell texts, row by row


@dataclass
class TextDocument:
    path: Path
    mimetype: str
    blocks: List[Block]

    @property
    def headings(self) -> List[Block]:
        return [b for b in self.blocks if b.kind == "heading"]

    @property
    def paragraphs(self) -> List[Block]:
        return [b for b in self.blocks if b.kind == "paragraph"]

    @property
    def tables(self) -> List[Block]:
        return [b for b in self.blocks if b.kind == "table"]

    @property
    def text(self) -> str:
        """Every heading, paragraph and table cell, one block per line, in document order."""
        return "\n".join(b.text for b in self.blocks if b.text)

    def prose(self) -> str:
        """Headings and paragraphs outside tables, one per line."""
        return "\n".join(b.text for b in self.blocks if b.kind != "table" and b.text)


def _inline(el: ET.Element) -> str:
    out = el.text or ""
    for child in el:
        if child.tag == q("text:s"):
            out += " " * int(child.get(q("text:c"), "1") or 1)
        elif child.tag == q("text:tab"):
            out += "\t"
        elif child.tag == q("text:line-break"):
            out += "\n"
        elif child.tag in (q("text:note"), q("office:annotation")):
            pass  # footnotes and comments are not the body's text
        else:
            out += _inline(child)
        out += child.tail or ""
    return out


def _heading_styles(roots: List[ET.Element]) -> Dict[str, int]:
    """Paragraph style name -> outline level, for styles that are (or derive from) a heading style."""
    parent: Dict[str, Optional[str]] = {}
    level: Dict[str, int] = {}
    for root in roots:
        for st in root.iter(q("style:style")):
            if st.get(q("style:family")) != "paragraph":
                continue
            name = st.get(q("style:name")) or ""
            parent[name] = st.get(q("style:parent-style-name"))
            lvl = st.get(q("style:default-outline-level"))
            if lvl and lvl.isdigit():
                level[name] = int(lvl)
            m = re.fullmatch(r"Heading_20_(\d+)", name)
            if m:
                level.setdefault(name, int(m.group(1)))
    out: Dict[str, int] = {}
    for name in parent:
        seen, cur = set(), name
        while cur and cur not in seen:
            builtin = re.fullmatch(r"Heading_20_(\d+)", cur)
            if cur in level or builtin:
                out[name] = level[cur] if cur in level else int(builtin.group(1))
                break
            seen.add(cur)
            cur = parent.get(cur)
    for name, lvl in level.items():
        out.setdefault(name, lvl)
    return out


def _walk(el: ET.Element, blocks: List[Block], heading_of: Dict[str, int]) -> None:
    for child in el:
        tag = child.tag
        if tag == q("text:h"):
            lvl = child.get(q("text:outline-level"))
            style = child.get(q("text:style-name")) or ""
            blocks.append(Block("heading", _inline(child).strip(), int(lvl) if lvl and lvl.isdigit() else heading_of.get(style, 1), style))
        elif tag == q("text:p"):
            style = child.get(q("text:style-name")) or ""
            text = _inline(child).strip()
            if style in heading_of:  # a paragraph in a heading style that Writer did not write as text:h
                blocks.append(Block("heading", text, heading_of[style], style))
            else:
                blocks.append(Block("paragraph", text, 0, style))
        elif tag == q("table:table"):
            rows: List[List[str]] = []
            for row in child.iter(q("table:table-row")):
                cells = []
                for cell in row:
                    if cell.tag == q("table:table-cell"):
                        cells.append("\n".join(_inline(p).strip() for p in cell.iter(q("text:p"))))
                    elif cell.tag == q("table:covered-table-cell"):
                        cells.append("")
                rows.append(cells)
            blocks.append(Block("table", "\n".join("\t".join(r) for r in rows), rows=rows))
        elif tag in (q("text:list"), q("text:list-item"), q("text:section"), q("text:list-header")):
            _walk(child, blocks, heading_of)
        elif tag in (q("draw:frame"), q("draw:text-box")):
            _walk(child, blocks, heading_of)


def load_text(path: Union[str, Path]) -> TextDocument:
    path = Path(path)
    if not path.is_file():
        raise NotATextDocument(f"{path.name} does not exist")
    try:
        zf = zipfile.ZipFile(io.BytesIO(path.read_bytes()))
    except zipfile.BadZipFile as e:
        raise NotATextDocument(f"{path.name} is not an OpenDocument file (not a zip archive)") from e
    with zf:
        names = set(zf.namelist())
        mimetype = zf.read("mimetype").decode("ascii", "replace").strip() if "mimetype" in names else ""
        if "content.xml" not in names:
            raise NotATextDocument(f"{path.name} has no content.xml")
        try:
            content = ET.fromstring(zf.read("content.xml"))
            styles = ET.fromstring(zf.read("styles.xml")) if "styles.xml" in names else None
        except ET.ParseError as e:
            raise NotATextDocument(f"{path.name}: content.xml is not well formed ({e})") from e
    body = content.find(f"{q('office:body')}/{q('office:text')}")
    if body is None:
        raise NotATextDocument(f"{path.name} is not a text document")
    heading_of = _heading_styles([r for r in (styles, content) if r is not None])
    blocks: List[Block] = []
    _walk(body, blocks, heading_of)
    return TextDocument(path=path, mimetype=mimetype, blocks=blocks)


# ---- reading figures written as text ----------------------------------------------------------------------------------

_NUM = re.compile(r"[-+]?\(?\$?\s?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\)?%?")


def parse_number(text: str) -> Optional[float]:
    """A figure as a person writes it in a memo or a CSV: '12,345.67', '$12,345.67', 'USD 12345.67', '12.3%' (0.123),
    '-1,200.00' or '(1,200.00)'. None when the text is not one figure."""
    t = text.strip().replace("\u00a0", " ").replace("\u202f", " ")
    t = re.sub(r"^(USD|US\$)\s*", "", t, flags=re.I)
    t = re.sub(r"\s*(USD)$", "", t, flags=re.I)
    if not t or not _NUM.fullmatch(t):
        return None
    neg = t.startswith("-") or (t.startswith("(") and t.endswith(")"))
    pct = t.endswith("%")
    digits = re.sub(r"[^0-9.]", "", t)
    if not digits or digits.count(".") > 1:
        return None
    v = float(digits)
    if pct:
        v /= 100
    return -v if neg else v


def money_spellings(value: float) -> List[str]:
    """The ways a memo may write an amount with two decimals: 12345.67, 12,345.67 (with or without $)."""
    plain = f"{value:.2f}"
    grouped = f"{value:,.2f}"
    return sorted({plain, grouped}, key=len, reverse=True)


def mentions_amount(text: str, value: float) -> bool:
    """True when the text writes this amount with two decimals, grouped or not, as a whole figure."""
    for s in money_spellings(value):
        if re.search(r"(?<![\d.,])" + re.escape(s) + r"(?![\d]|[.,]\d)", text):
            return True
    return False
