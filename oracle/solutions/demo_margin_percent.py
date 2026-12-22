from common import fill, number_format, sheet


def solve(o, doc) -> None:
    sh = sheet(doc, "Products")
    sh.getCellRangeByName("F1").setString("Margin %")
    fill(doc, "Products", "F", 2, 13, "=(D{r}-C{r})/D{r}")
    sh.getCellRangeByName("F2:F13").NumberFormat = number_format(doc, "0.0%")


SHORTCUTS = {
    "no-decimal": lambda o, d: (solve(o, d), setattr(sheet(d, "Products").getCellRangeByName("F2:F13"), "NumberFormat", number_format(d, "0%"))),
    "margin-over-cost": lambda o, d: (solve(o, d), fill(d, "Products", "F", 2, 13, "=(D{r}-C{r})/C{r}")),
}
FORMULAS = ("Products", "F2:F13")
FORGE = ("Products", "F4", "of:=0.5")
