"""The Writer reader and the figure parser the verifiers use for memos, notes and CSV copies."""

from __future__ import annotations

import zipfile

from calcverify.odt import load_text, mentions_amount, parse_number

CONTENT = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"
 xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" office:version="1.3">
<office:automatic-styles>
 <style:style style:name="P1" style:family="paragraph" style:parent-style-name="Heading_20_2"/>
</office:automatic-styles>
<office:body><office:text>
 <text:h text:style-name="Heading_20_1" text:outline-level="1">Title <text:span>here</text:span></text:h>
 <text:p text:style-name="P1">A paragraph in a heading style</text:p>
 <text:p text:style-name="Standard">Total<text:s text:c="2"/>1,234.50 in all.</text:p>
 <table:table table:name="T"><table:table-column table:number-columns-repeated="2"/>
  <table:table-row><table:table-cell><text:p>A</text:p></table:table-cell><table:table-cell><text:p>B</text:p></table:table-cell></table:table-row>
  <table:table-row><table:table-cell><text:p>x</text:p></table:table-cell><table:table-cell><text:p>$2,000.00</text:p></table:table-cell></table:table-row>
 </table:table>
</office:text></office:body></office:document-content>"""


def test_reader(tmp_path):
    path = tmp_path / "memo.odt"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/vnd.oasis.opendocument.text", compress_type=zipfile.ZIP_STORED)
        zf.writestr("content.xml", CONTENT)
    doc = load_text(path)
    assert [(h.level, h.text) for h in doc.headings] == [(1, "Title here"), (2, "A paragraph in a heading style")]
    assert [p.text for p in doc.paragraphs] == ["Total  1,234.50 in all."]
    assert doc.tables[0].rows == [["A", "B"], ["x", "$2,000.00"]]
    assert mentions_amount(doc.prose(), 1234.5) and not mentions_amount(doc.prose(), 234.5)


def test_parse_number():
    assert parse_number("12,345.67") == 12345.67
    assert parse_number("$12,345.67") == 12345.67
    assert parse_number("USD 1200") == 1200
    assert abs(parse_number("58.2%") - 0.582) < 1e-12
    assert parse_number("(1,200.00)") == -1200
    assert parse_number("-25") == -25
    assert parse_number("North") is None and parse_number("") is None and parse_number("1.2.3") is None
