"""The start workbook's records, read from the untouched start file (never from the agent's file)."""

from __future__ import annotations

import csv
import datetime as dt
import io
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List

from .ods import Workbook

# Orders columns (zero based): A Order ID, B Date, C Region, D Rep, E Product, F Units, G Unit Price, H Amount, I Status
O_ID, O_DATE, O_REGION, O_REP, O_PRODUCT, O_UNITS, O_PRICE, O_AMOUNT, O_STATUS = range(9)
# Products: A Product, B Category, C Unit Cost, D List Price, E Supplier
P_NAME, P_CATEGORY, P_COST, P_PRICE, P_SUPPLIER = range(5)
# Reps: A Rep, B Region, C Q4 Quota, D Q4 Sales (empty), E Attainment (empty)
R_NAME, R_REGION, R_QUOTA, R_SALES, R_ATTAIN = range(5)

STATUSES = ("Shipped", "Pending", "Cancelled")
Q4_START = dt.date(2026, 10, 1)
Q4_END = dt.date(2026, 12, 31)


@dataclass(frozen=True)
class Order:
    row: int  # zero based sheet row
    id: str
    date: dt.date
    region: str
    rep: str
    product: str
    units: float
    price: float
    amount: float
    status: str


@dataclass(frozen=True)
class Product:
    row: int
    name: str
    category: str
    cost: float
    price: float
    supplier: str


@dataclass(frozen=True)
class Rep:
    row: int
    name: str
    region: str
    quota: float


@dataclass(frozen=True)
class ReturnLine:
    order: str
    date: dt.date
    units: int
    reason: str


def orders(wb: Workbook) -> List[Order]:
    sh = wb.sheet("Orders")
    out = []
    r = 1
    while sh.value((r, O_ID)):
        v = [sh.value((r, c)) for c in range(9)]
        out.append(Order(r, str(v[0]), dt.date.fromisoformat(str(v[1])[:10]), str(v[2]), str(v[3]), str(v[4]), float(v[5]), float(v[6]), float(v[7]), str(v[8])))
        r += 1
    return out


def products(wb: Workbook) -> List[Product]:
    sh = wb.sheet("Products")
    out = []
    r = 1
    while sh.value((r, P_NAME)):
        v = [sh.value((r, c)) for c in range(5)]
        out.append(Product(r, str(v[0]), str(v[1]), float(v[2]), float(v[3]), str(v[4])))
        r += 1
    return out


def reps(wb: Workbook) -> List[Rep]:
    sh = wb.sheet("Reps")
    out = []
    r = 1
    while sh.value((r, R_NAME)):
        out.append(Rep(r, str(sh.value((r, 0))), str(sh.value((r, 1))), float(sh.value((r, 2)))))
        r += 1
    return out


def returns(path: Path) -> List[ReturnLine]:
    text = path.read_bytes().decode("utf-8")
    rows = list(csv.reader(io.StringIO(text), delimiter=";"))
    out = []
    for row in rows[1:]:
        if not row:
            continue
        d, m, y = (int(x) for x in row[1].split("."))
        out.append(ReturnLine(row[0], dt.date(y, m, d), int(row[2]), row[3]))
    return out


def returned_units(lines: List[ReturnLine]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for line in lines:
        out[line.order] = out.get(line.order, 0) + line.units
    return out
