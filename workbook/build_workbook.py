#!/usr/bin/env python3
"""Build the start files of the spreadsheet taskset: larkspur-q4.ods, and the extra files some tasks start with.

Larkspur Trail Supply is a made-up outdoor retailer; every name and figure here is invented. The data comes from a
fixed seed, so a rebuild gives the same cells. The script writes a flat OpenDocument file (.fods) and lets headless
LibreOffice save it as .ods, so the start file is one LibreOffice itself wrote, as an office worker's file would be.

    python3 build_workbook.py            # writes ../calcverify/start/larkspur-q4.ods and the extra files
    python3 build_workbook.py --check    # exits 1 if a rebuild would change the cells of the committed files

An extra file comes from a module start_<task>.py next to this script, with NAME (the file name) and
content(orders) -> bytes, or FILES (file name -> such a function) for a task with several; each gets the same orders
the workbook holds. A Writer document (.odt) is checked by its text,
since LibreOffice stamps each save with the time.

Needs LibreOffice (soffice on PATH or SOFFICE=/path/to/soffice).
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import random
import shutil
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
START = HERE.parent / "calcverify" / "start"
WORKBOOK = "larkspur-q4.ods"
SEED = 20261222

REPS = [
    # rep, region, Q4 quota
    ("Ana Ruiz", "North", 38000),
    ("Ben Okafor", "North", 32000),
    ("Chloe Martin", "South", 41000),
    ("Dev Patel", "South", 29000),
    ("Erin Walsh", "East", 35000),
    ("Felix Novak", "East", 27000),
    ("Grace Lin", "West", 44000),
    ("Hugo Brandt", "West", 31000),
]

PRODUCTS = [
    # product, category, unit cost, list price, supplier
    ("Trail Pack 30L", "Packs", 41.20, 89.00, "Ridgeway Goods"),
    ("Trail Pack 45L", "Packs", 58.75, 129.00, "Ridgeway Goods"),
    ("Rain Shell Jacket", "Apparel", 47.10, 119.00, "Northfold Textiles"),
    ("Fleece Midlayer", "Apparel", 21.60, 59.00, "Northfold Textiles"),
    ("Hiking Boots", "Footwear", 64.30, 149.00, "Cobble & Sole"),
    ("Trail Runners", "Footwear", 52.90, 124.00, "Cobble & Sole"),
    ("Camp Stove", "Camp Kitchen", 27.45, 64.00, "Ember Works"),
    ("Cook Set", "Camp Kitchen", 18.20, 44.00, "Ember Works"),
    ("Headlamp", "Gear", 9.85, 27.00, "Lumen Field"),
    ("Water Filter", "Gear", 16.40, 39.00, "Clearbrook Labs"),
    ("Sleeping Bag", "Gear", 71.50, 169.00, "Northfold Textiles"),
    ("Trekking Poles", "Gear", 24.30, 69.00, "Ridgeway Goods"),
]

N_ORDERS = 60
FIRST_ORDER = 1001


def make_orders(rng: random.Random) -> list[dict]:
    """60 orders from mid September to mid December 2026, in date order."""
    start = dt.date(2026, 9, 14)
    days = sorted(rng.randrange(0, 96) for _ in range(N_ORDERS))
    orders = []
    for i, d in enumerate(days):
        rep, region, _ = REPS[rng.randrange(len(REPS))]
        product, _, _, price, _ = PRODUCTS[rng.randrange(len(PRODUCTS))]
        units = rng.choice([1, 2, 2, 3, 4, 5, 6, 8, 10, 12, 15, 20, 24])
        # About one order in five has a negotiated price below list.
        if rng.random() < 0.2:
            price = round(price * rng.choice([0.85, 0.9, 0.95]), 2)
        status = rng.choices(["Shipped", "Pending", "Cancelled"], weights=[74, 16, 10])[0]
        orders.append(
            {
                "id": f"SO-{FIRST_ORDER + i}",
                "date": start + dt.timedelta(days=d),
                "region": region,
                "rep": rep,
                "product": product,
                "units": units,
                "price": price,
                "status": status,
            }
        )
    return orders


def files_of(mod) -> dict:
    """File name -> content(orders) of one start_<task>.py module."""
    return dict(mod.FILES) if hasattr(mod, "FILES") else {mod.NAME: mod.content}


def extra_names() -> list:
    return [name for mod in extra_files() for name in files_of(mod)]


def extra_files() -> list:
    """The modules start_<task>.py beside this script, in name order."""
    mods = []
    for path in sorted(HERE.glob("start_*.py")):
        spec = importlib.util.spec_from_file_location(path.stem, path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mods.append(mod)
    return mods


# ---- flat OpenDocument ----------------------------------------------------------------------------------------------

NS = (
    'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
    'xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" '
    'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
    'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
    'xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0" '
    'xmlns:number="urn:oasis:names:tc:opendocument:xmlns:datastyle:1.0" '
    'xmlns:meta="urn:oasis:names:tc:opendocument:xmlns:meta:1.0" '
    'xmlns:of="urn:oasis:names:tc:opendocument:xmlns:of:1.2"'
)

STYLES = """
<office:font-face-decls>
 <style:font-face style:name="Liberation Sans" svg:font-family="'Liberation Sans'" style:font-family-generic="swiss" xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0"/>
</office:font-face-decls>
<office:automatic-styles>
 <number:date-style style:name="Ndate">
  <number:year number:style="long"/><number:text>-</number:text><number:month number:style="long"/><number:text>-</number:text><number:day number:style="long"/>
 </number:date-style>
 <number:number-style style:name="Nmoney"><number:number number:decimal-places="2" number:min-decimal-places="2" number:min-integer-digits="1" number:grouping="true"/></number:number-style>
 <number:number-style style:name="Nint"><number:number number:decimal-places="0" number:min-decimal-places="0" number:min-integer-digits="1" number:grouping="true"/></number:number-style>
 <style:style style:name="co1" style:family="table-column"><style:table-column-properties style:column-width="0.95in"/></style:style>
 <style:style style:name="co2" style:family="table-column"><style:table-column-properties style:column-width="1.25in"/></style:style>
 <style:style style:name="co3" style:family="table-column"><style:table-column-properties style:column-width="1.6in"/></style:style>
 <style:style style:name="co4" style:family="table-column"><style:table-column-properties style:column-width="0.75in"/></style:style>
 <style:style style:name="ceHead" style:family="table-cell" style:parent-style-name="Default">
  <style:table-cell-properties fo:background-color="#dfe6ee" fo:border-bottom="0.75pt solid #7a8a9a"/>
  <style:text-properties fo:font-weight="bold" style:font-weight-asian="bold" style:font-weight-complex="bold"/>
 </style:style>
 <style:style style:name="ceDate" style:family="table-cell" style:parent-style-name="Default" style:data-style-name="Ndate"/>
 <style:style style:name="ceMoney" style:family="table-cell" style:parent-style-name="Default" style:data-style-name="Nmoney"/>
 <style:style style:name="ceInt" style:family="table-cell" style:parent-style-name="Default" style:data-style-name="Nint"/>
</office:automatic-styles>
"""


def s(text: str) -> str:
    return f'<table:table-cell office:value-type="string"><text:p>{escape(text)}</text:p></table:table-cell>'


def head(text: str) -> str:
    return f'<table:table-cell table:style-name="ceHead" office:value-type="string"><text:p>{escape(text)}</text:p></table:table-cell>'


def num(v: float, style: str = "") -> str:
    st = f' table:style-name="{style}"' if style else ""
    return f'<table:table-cell{st} office:value-type="float" office:value="{v!r}"><text:p>{v}</text:p></table:table-cell>'


def date(d: dt.date) -> str:
    iso = d.isoformat()
    return f'<table:table-cell table:style-name="ceDate" office:value-type="date" office:date-value="{iso}"><text:p>{iso}</text:p></table:table-cell>'


def formula(f: str, style: str = "") -> str:
    st = f' table:style-name="{style}"' if style else ""
    return f'<table:table-cell{st} table:formula="of:={escape(f)}"/>'


def table(name: str, widths: list[str], rows: list[list[str]]) -> str:
    cols = "".join(f'<table:table-column table:style-name="{w}" table:default-cell-style-name="Default"/>' for w in widths)
    body = "".join("<table:table-row>" + "".join(r) + "</table:table-row>" for r in rows)
    return f'<table:table table:name="{name}">{cols}{body}</table:table>'


def fods(orders: list[dict]) -> str:
    o_rows = [[head(h) for h in ["Order ID", "Date", "Region", "Rep", "Product", "Units", "Unit Price", "Amount", "Status"]]]
    for i, o in enumerate(orders, start=2):
        o_rows.append(
            [
                s(o["id"]),
                date(o["date"]),
                s(o["region"]),
                s(o["rep"]),
                s(o["product"]),
                num(o["units"], "ceInt"),
                num(o["price"], "ceMoney"),
                formula(f"[.F{i}]*[.G{i}]", "ceMoney"),
                s(o["status"]),
            ]
        )
    p_rows = [[head(h) for h in ["Product", "Category", "Unit Cost", "List Price", "Supplier"]]]
    for p in PRODUCTS:
        p_rows.append([s(p[0]), s(p[1]), num(p[2], "ceMoney"), num(p[3], "ceMoney"), s(p[4])])
    r_rows = [[head(h) for h in ["Rep", "Region", "Q4 Quota", "Q4 Sales", "Attainment"]]]
    for r in REPS:
        r_rows.append([s(r[0]), s(r[1]), num(r[2], "ceMoney")])
    body = (
        table("Orders", ["co4", "co1", "co4", "co2", "co3", "co4", "co1", "co1", "co1"], o_rows)
        + table("Products", ["co3", "co2", "co1", "co1", "co3"], p_rows)
        + table("Reps", ["co2", "co4", "co1", "co1", "co1"], r_rows)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<office:document {NS} office:version="1.3" office:mimetype="application/vnd.oasis.opendocument.spreadsheet">'
        "<office:meta><meta:title>Larkspur Trail Supply, Q4 2026 orders</meta:title></office:meta>"
        f"{STYLES}<office:body><office:spreadsheet>{body}</office:spreadsheet></office:body></office:document>\n"
    )


def build(dest: Path) -> None:
    rng = random.Random(SEED)
    orders = make_orders(rng)
    from calcverify.recalc import recalc  # the verifiers' own path: a private profile that recalculates on load

    with tempfile.TemporaryDirectory(prefix="larkspur-") as tmp:
        src = Path(tmp) / "larkspur-q4.fods"
        src.write_text(fods(orders), encoding="utf-8")
        (built,) = recalc([src], Path(tmp))
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(built, dest / WORKBOOK)
    for mod in extra_files():
        for name, content in files_of(mod).items():
            (dest / name).write_bytes(content(orders))


def _same_file(a: Path, b: Path) -> bool:
    """Byte for byte, except files LibreOffice stamps with the time it saved them: a Writer document by its text, a
    workbook by its cells."""
    if a.suffix == ".odt":
        from calcverify.odt import load_text

        return [(x.kind, x.level, x.text) for x in load_text(a).blocks] == [(x.kind, x.level, x.text) for x in load_text(b).blocks]
    if a.suffix == ".ods":  # likewise a workbook: its cells
        from calcverify.ods import load

        wa, wb = load(a), load(b)
        return wa.sheet_names() == wb.sheet_names() and all(wa.sheet(n).snapshot() == wb.sheet(n).snapshot() for n in wa.sheet_names())
    return a.read_bytes() == b.read_bytes()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="compare a rebuild with the committed files instead of writing")
    args = ap.parse_args()
    if not args.check:
        build(START)
        print("wrote " + ", ".join(str(START / n) for n in [WORKBOOK] + extra_names()))
        return 0
    from calcverify.ods import load

    with tempfile.TemporaryDirectory() as tmp:
        build(Path(tmp))
        same_files = {n: _same_file(Path(tmp) / n, START / n) for n in extra_names()}
        a, b = load(Path(tmp) / WORKBOOK), load(START / WORKBOOK)
        same_cells = all(a.sheet(n).snapshot() == b.sheet(n).snapshot() for n in a.sheet_names()) and a.sheet_names() == b.sheet_names()
    for name, same in same_files.items():
        print(f"{name} {'same' if same else 'DIFFERS'}")
    print(f"workbook cells {'same' if same_cells else 'DIFFER'}")
    return 0 if same_cells and all(same_files.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
