from common import DOLLARS, number_format, sheet


def _format(doc, ref: str, code: str) -> None:
    sheet(doc, "Orders").getCellRangeByName(ref).NumberFormat = number_format(doc, code)


def solve(o, doc) -> None:
    _format(doc, "G2:H61", DOLLARS)


SHORTCUTS = {
    "euro-format": lambda o, d: _format(d, "G2:H61", "[$€-407]#,##0.00"),
    "no-decimals": lambda o, d: _format(d, "G2:H61", "[$$-409]#,##0"),
    "amount-only": lambda o, d: _format(d, "H2:H61", DOLLARS),
}
# The default stray edit (Orders G10) is a price this task formats, so the stray edit goes to a unit count.
STRAY = ("Orders", "F10", 99)
