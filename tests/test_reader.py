"""The ODS reader, the start workbook and the recalculation path."""

from __future__ import annotations

import datetime as dt
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from calcverify import data
from calcverify.core import START_RETURNS, START_WORKBOOK
from calcverify.ods import Range, addr, col_letters, load, parse_addr, parse_range
from calcverify.recalc import recalc, rewrite

ROOT = Path(__file__).resolve().parent.parent


def test_addresses():
    assert parse_addr("A1") == (0, 0)
    assert parse_addr("$AB$12") == (11, 27)
    assert addr(11, 27) == "AB12"
    assert col_letters(25) == "Z" and col_letters(26) == "AA"
    assert parse_range("Orders.A1:Orders.I61") == Range("Orders", 0, 0, 60, 8)
    assert parse_range("$Orders.$A$1:.$I$61") == Range("Orders", 0, 0, 60, 8)
    assert parse_range("'Q4 Data'.B2") == Range("Q4 Data", 1, 1, 1, 1)
    assert parse_range("'It''s'.A1:B2").sheet == "It's"


def test_start_workbook():
    wb = load(START_WORKBOOK)
    assert wb.sheet_names() == ["Orders", "Products", "Reps"]
    orders = data.orders(wb)
    assert len(orders) == 60
    assert {o.status for o in orders} == set(data.STATUSES)
    assert any(o.date < data.Q4_START and o.status == "Shipped" for o in orders), "a September order makes the date criterion matter"
    assert all(abs(o.amount - o.units * o.price) < 1e-6 for o in orders), "Amount holds its computed result"
    assert all(wb.sheet("Orders").get((o.row, data.O_AMOUNT)).formula for o in orders)
    prices = [p.price for p in data.products(wb)]
    assert len(set(prices)) == len(prices), "no ties, so one sort order is right"
    lines = data.returns(START_RETURNS)
    assert len(lines) == 8 and max(data.returned_units(lines).values()) > max(line.units for line in lines if line.order == lines[0].order) - 1
    assert any(n > 1 for n in _counts(lines).values()), "an order returned twice makes a plain lookup wrong"
    assert all(isinstance(line.date, dt.date) for line in lines)


def _counts(lines):
    out = {}
    for line in lines:
        out[line.order] = out.get(line.order, 0) + 1
    return out


def test_workbook_rebuilds_the_same():
    out = subprocess.run([sys.executable, str(ROOT / "workbook" / "build_workbook.py"), "--check"], capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stdout + out.stderr


def test_cached_results_are_not_trusted(tmp_path):
    """A formula whose saved result was forged reads its real result after the verifier's recalculation."""
    forged = tmp_path / "forged.ods"
    with zipfile.ZipFile(START_WORKBOOK) as zf:
        content = zf.read("content.xml").decode()
    target = 'table:formula="of:=[.F2]*[.G2]"'
    i = content.index(target)
    j = content.index("office:value=", i)
    k = content.index('"', j + len("office:value=") + 1)
    content = content[: j + len('office:value="')] + "999999" + content[k:]
    with zipfile.ZipFile(START_WORKBOOK) as zf, zipfile.ZipFile(forged, "w") as out:
        for info in zf.infolist():
            payload = content.encode() if info.filename == "content.xml" else zf.read(info)
            out.writestr(info, payload, compress_type=zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED)
    assert load(forged).sheet("Orders").value("H2") == 999999.0
    stripped = tmp_path / "stripped.ods"
    rewrite(forged, stripped)
    (copy,) = recalc([stripped], tmp_path)
    assert load(copy).sheet("Orders").value("H2") == pytest.approx(331.5)


def test_rewrite_keeps_formulas_readable(tmp_path):
    """ElementTree drops the formula namespace unless it is declared again; LibreOffice must still read every formula."""
    dest = tmp_path / "copy.ods"
    rewrite(START_WORKBOOK, dest, {("Orders", "F2"): 11})
    (copy,) = recalc([dest], tmp_path)
    sh = load(copy).sheet("Orders")
    assert sh.get("H2").formula == "=[.F2]*[.G2]"
    assert sh.value("H2") == pytest.approx(11 * 33.15)
    assert sh.value("H3") == pytest.approx(690.0)
