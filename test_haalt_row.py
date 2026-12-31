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
    def __init__(self, rows): self.rows, self.fixes = rows, []
    def _ensure_tab(self, tab, *a): assert tab == sh.FIX_TAB
    def _ensure_sheet_exists(self, *a): pass
    def _get_rows(self, *a): return [list(r) for r in self.rows]
    def _append_row(self, tab, row, *a): (self.fixes if tab == sh.FIX_TAB else self.rows).append(list(row))
    def _update_row(self, tab, n, v, *a): self.rows[n - 1][:len(v)] = v
    def _update_cell(self, tab, n, col, v, *a):
        r = self.rows[n - 1]; r += [""] * (19 - len(r)); r[ord(col) - 65] = v


def close(s, now, shift, who, cash, **kw):
    sh.datetime = type("DT", (D,), {"now": classmethod(lambda c, tz=None: now)})
    return s.add_haalt("x", shift, who, cash, 0, 0, 0, "", "u", **kw)


# Шинэчлэлтийн зааг: 12.31-ний өглөө хуучин ботоор бичсэн Орой мөр (= 12.30-ны шөнө) дарагдахгүй
s = Mem([["2026.12.31", "Khuslen", "6000", "0", "", "0", "0", "6000", "u", "Орой"]])
assert close(s, D(2026, 12, 31, 19, 5), "Өглөө", "Nandin", 10)["date"] == "2026.12.31"
assert close(s, D(2027, 1, 1, 9, 5), "Орой", "tugs", 20)["date"] == "2026.12.31"
assert len(s.rows) == 3 and s.get_haalt("x", "Орой", "2026.12.30")["cash"] == 6000
assert s.get_haalt("x", "Орой", "2026.12.31")["cash"] == 20
r = close(s, D(2027, 1, 1, 9, 20), "Орой", "tugs", 25)    # дахин илгээвэл эхлээд асууна, юу ч бичихгүй
assert not r["saved"] and not r["same"] and r["old"]["cash"] == 20 and s.get_haalt("x", "Орой", "2026.12.31")["cash"] == 20
assert close(s, D(2027, 1, 1, 9, 20), "Орой", "tugs", 20)["same"] and not s.fixes
# засвар (нэрийг өөрөөр бичсэн ч) → нэг мөр хэвээр, хуучин дүн түүхэнд; 15–18 цагт ч өнгөрсөн шөнийнх
r = close(s, D(2027, 1, 1, 16, 0), "Орой", "Tugsuu", 25, mode="fix", reason="буруу тоолсон")
assert r["saved"] and r["date"] == "2026.12.31" and r["old"]["cash"] == 20
assert len(s.fixes) == 1 and len(s.fixes[0]) == len(sh.FIX_LOG_HEADERS)
assert (s.fixes[0][4:6], s.fixes[0][10:12], s.fixes[0][16:]) == (["tugs", 20], ["Tugsuu", 25], ["буруу тоолсон", "u", "2027-01-01 09:05"])
assert len(s.rows) == 3 and s.get_haalt("x", "Орой", "2026.12.31")["cash"] == 25
assert not close(s, D(2027, 1, 1, 9, 30), "Өглөө", "Khuslen", 7)["saved"] and len(s.rows) == 3
close(s, D(2027, 1, 1, 9, 30), "Өглөө", "Khuslen", 7, mode="new")     # тусдаа хаалт: Nandin-ых дарагдахгүй
assert len(s.rows) == 4 and s.rows[1][1] == "Nandin"
e = sh.parse_haalt(s.rows, 2026, 12)
assert {k: v["cash"] for k, v in e.items()} == {("Орой", 30): 6000, ("Өдөр", 31): 17, ("Орой", 31): 25}
assert sh.parse_haalt(s.rows, 2027, 1) == {}
# Хуучин дүрмээр (хаасан өдрөөр) бичигдсэн өнөө өглөөний мөрийг засах
s = Mem([["2026.12.31", "Шид-Очир", "27000", "78600", "", "0", "1247670", "1274670", "lof4", "Орой", "1481450"]])
r = close(s, D(2026, 12, 31, 10, 0), "Орой", "Шид-Очир", 30000, mode="fix", reason="x")
assert r["old"]["cash"] == 27000 and len(s.rows) == 1 and s.rows[0][0] == "2026.12.30" and s.rows[0][10] == "1481450"
print("ok")
