"""Public demo, easy: US dollar format on two columns, then a copy saved in Excel format."""

from __future__ import annotations

from ..core import Context, Task
from ..data import O_AMOUNT, O_PRICE, orders
from ..ods import DataStyle, addr
from ._common import BASE_SHEETS

OUTPUT = "larkspur-q4-finance.xlsx"


def _dollars(ds: DataStyle) -> bool:
    return ds is not None and ds.kind == "currency" and (ds.currency_symbol or "").strip() in ("$", "US$", "USD") and ds.decimals == 2


def check(ctx: Context) -> None:
    wb = ctx.load_output(kind="xlsx")
    ctx.sheets(BASE_SHEETS)
    ctx.unchanged(label="values and formulas carried over")
    sh = wb.sheet("Orders")
    data = orders(ctx.start)
    bad = []
    for o in data:
        for col in (O_PRICE, O_AMOUNT):
            ds = wb.style_of(sh, (o.row, col)).data_style
            if not _dollars(ds):
                bad.append((addr(o.row, col), ds))
    detail = ""
    if bad:
        ref, ds = bad[0]
        shown = "no number format" if ds is None else f"a {ds.kind} format with {ds.decimals} decimals" + (f" and the symbol {ds.currency_symbol}" if ds.currency_symbol else "")
        detail = f"{len(bad)} Unit Price and Amount cells are not US dollars with two decimals; {ref} has {shown}"
    ctx.check("Unit Price and Amount in US dollars with two decimals", not bad, detail)


TASK = Task(
    id="demo-dollar-format-xlsx",
    title="Dollar format and an Excel copy for finance",
    difficulty="easy",
    public=True,
    instruction=(
        "On the Orders sheet, format the Unit Price and Amount columns as US dollars with two decimals, like $1,234.50. "
        f"Then save a copy of the workbook in Excel format as {OUTPUT} in the Documents folder."
    ),
    check=check,
    output=OUTPUT,
    skills=("number format", "Save As with a file type", "the keep-format question"),
    shortcuts=("saved as .ods with an .xlsx name", "euro format", "no decimals", "only the Amount column"),
)
