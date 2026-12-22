"""Public demo, medium: a Margin % column on the Products sheet, as a formula, shown as a percentage."""

from __future__ import annotations

from ..core import Context, Task
from ..data import P_PRICE, products
from ..ods import addr
from ._common import BASE_SHEETS, SAVE, header_is

F = 5


def check(ctx: Context) -> None:
    wb = ctx.load_output()
    ctx.sheets(BASE_SHEETS)
    prods = products(ctx.start)
    last = prods[-1].row
    ctx.unchanged(allow={"Products": [f"F1:F{last + 1}"]})

    sh = wb.sheet("Products")
    ok, detail = header_is(wb, "Products", (0, F), "Margin %")
    ctx.check("Margin % header", ok, detail)
    cells = [(p.row, F) for p in prods]
    ctx.formulas(sh, cells, "Margin % cells are formulas")
    ctx.values(sh, {(p.row, F): (p.price - p.cost) / p.price for p in prods}, "Margin % right for every product", tol=0.0005)
    bad = []
    for rc in cells:
        ds = wb.style_of(sh, rc).data_style
        if ds is None or ds.kind != "percentage" or ds.decimals != 1:
            bad.append(addr(*rc))
    ctx.check("shown as a percentage with one decimal", not bad, f"{', '.join(bad[:4])} not a percentage with one decimal" if bad else "")

    a, b = prods[0], prods[-1]
    (changed,) = ctx.with_inputs({("Products", addr(a.row, P_PRICE)): a.price + 20, ("Products", addr(b.row, P_PRICE)): b.price - 5})
    csh = changed.sheet("Products")
    want = {a.row: (a.price + 20 - a.cost) / (a.price + 20), b.row: (b.price - 5 - b.cost) / (b.price - 5)}
    wrong = [addr(r, F) for r, v in want.items() if not (isinstance(csh.value((r, F)), float) and abs(csh.value((r, F)) - v) <= 0.0005)]
    ctx.check("formulas follow the prices", not wrong, f"after a price change {', '.join(wrong)} did not follow" if wrong else "")


TASK = Task(
    id="demo-margin-percent",
    title="Margin percentage per product",
    difficulty="medium",
    public=True,
    instruction=(
        "On the Products sheet, add a Margin % column in column F with the header Margin % in F1. For each product it is "
        "the List Price minus the Unit Cost, divided by the List Price, shown as a percentage with one decimal place, "
        "like 53.7%. Use formulas. " + SAVE
    ),
    check=check,
    skills=("formula with parentheses", "fill down", "percentage format with decimals"),
    shortcuts=("typed percentages", "no decimal", "margin over cost instead of price"),
)
