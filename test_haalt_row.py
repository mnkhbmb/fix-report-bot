"""_find_haalt_row-ийн блок+өдөр олох логикийн шалгалт (Google API хүрэхгүй)."""
import os
os.environ.setdefault("GOOGLE_SHEET_ID", "x")
os.environ.setdefault("GOOGLE_CREDS_FILE", "none")

from sheets import SheetsClient, TOO_HEADERS

rows = [
    ["Өглөө"], TOO_HEADERS, ["2026.7.1"], ["2026.7.2"],
    ["Орой"],  TOO_HEADERS, ["2026.7.1"], ["2026.7.2"],
]
assert SheetsClient._find_haalt_row(rows, "Өглөө", "2026.7.1") == 3
assert SheetsClient._find_haalt_row(rows, "Орой",  "2026.7.2") == 8
assert SheetsClient._find_haalt_row(rows, "Орой",  "2026.7.9") is None

# Хаасан цаг → тооцооны өдөр: 15:00-аас өмнө бол өмнөх өдөр
from datetime import datetime as D
import sheets as sh
assert [sh.haalt_day(D(2027, 1, 1, h, m)) for h, m in ((9, 0), (14, 59), (15, 0), (19, 0))] == ["2026.12.31", "2026.12.31", "2027.1.1", "2027.1.1"]


class Mem(SheetsClient):
    def __init__(self, rows): self.rows = rows
    def _ensure_sheet_exists(self, *a): pass
    def _get_rows(self, *a): return [list(r) for r in self.rows]
    def _append_row(self, tab, row, *a): self.rows.append(list(row))
    def _update_row(self, tab, n, v, *a): self.rows[n - 1][:len(v)] = v
    def _update_cell(self, tab, n, col, v, *a):
        r = self.rows[n - 1]; r += [""] * (19 - len(r)); r[ord(col) - 65] = v


def close(s, now, shift, who, cash):
    sh.datetime = type("DT", (D,), {"now": classmethod(lambda c, tz=None: now)})
    return s.add_haalt("x", shift, who, cash, 0, 0, 0, "", "u")["date"]


# Шинэчлэлтийн зааг: 12.31-ний өглөө хуучин ботоор бичсэн Орой мөр (= 12.30-ны шөнө) дарагдахгүй
s = Mem([["2026.12.31", "Khuslen", "6000", "0", "", "0", "0", "6000", "u", "Орой"]])
assert close(s, D(2026, 12, 31, 19, 5), "Өглөө", "Nandin", 10) == "2026.12.31"
assert close(s, D(2027, 1, 1, 9, 5), "Орой", "tugs", 20) == "2026.12.31"
assert len(s.rows) == 3 and s.get_haalt("x", "Орой", "2026.12.30")["cash"] == 6000
assert s.get_haalt("x", "Орой", "2026.12.31")["cash"] == 20
close(s, D(2027, 1, 1, 9, 20), "Орой", "tugs", 25)        # засаж дахин илгээвэл нэг мөр хэвээр
assert len(s.rows) == 3 and s.get_haalt("x", "Орой", "2026.12.31")["cash"] == 25
close(s, D(2027, 1, 1, 9, 30), "Өглөө", "Khuslen", 7)     # андуурсан ээлж: Nandin-ых дарагдахгүй
assert len(s.rows) == 4 and s.rows[1][1] == "Nandin"
e = sh.parse_haalt(s.rows, 2026, 12)
assert {k: v["cash"] for k, v in e.items()} == {("Орой", 30): 6000, ("Өдөр", 31): 17, ("Орой", 31): 25}
assert sh.parse_haalt(s.rows, 2027, 1) == {}
print("ok")
