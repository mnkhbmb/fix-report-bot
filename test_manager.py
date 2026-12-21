"""Ирц / тооллого / checklist логикийн шалгалт (Google API хүрэхгүй, санах ойд)."""
import os
os.environ.setdefault("GOOGLE_SHEET_ID", "x")
os.environ.setdefault("GOOGLE_CREDS_FILE", "none")

import sheets as sh


class Mem(sh.SheetsClient):
    def __init__(self): self.data = {}
    def _ensure_tab(self, tab, headers, sheet_id=None): self.data.setdefault(tab, [list(headers)])
    def _get_rows(self, tab, sheet_id=None): return [list(r) for r in self.data[tab]]
    def _append_row(self, tab, row, sheet_id=None): self.data[tab].append(list(row))
    def _update_cell(self, tab, n, col, value, sheet_id=None):
        r = self.data[tab][n - 1]; i = ord(col) - 65
        r += [""] * (i + 1 - len(r)); r[i] = value


s = Mem()
T = ["2026-12-01 09:00"]
sh._now = lambda: T[0]

# Ирц: ирсэн → дахин ирсэн гэж дарвал анхныхаа цагийг хэлнэ → явсан → цаг
assert s.irts_in("4-муис", "Бат", "1")["already"] is False
assert s.irts_in("4-муис", "Бат", "1")["already"] is True                 # давхар ирэхгүй
T[0] = "2026-12-01 18:30"; assert s.irts_out("1")["hours"] == 9.5
assert s.irts_out("1") is None                                     # ирээгүй байж явлаа
T[0] = "2026-12-02 09:00"; s.irts_in("4-муис", "Бат", "1")                # явсангүй
m = s.irts_month("2026-12")["Бат"]
assert m == {"hours": 9.5, "days": 2, "open": 1}, m
# сарын заагийн шөнө: 11-30-нд ирж, 12-01-нд явсан → 11 сарын мөр хаагдана
T[0] = "2026-11-30 22:00"; s.irts_in("түмэн", "Дорж", "2")
T[0] = "2026-12-01 06:00"; assert s.irts_out("2")["hours"] == 8.0
assert s.data["Ирц 2026-11"][1][1] == "2026-12-01 06:00"

# Тооллого: агуулахыг тоолсон тоогоор тавьж, зөрүүг бичнэ
sh._now = lambda: "2026-12-03 10:00"
s.adjust_stock("4-муис", "mouse", 5)
s.adjust_stock("4-муис", "keyboard", 3)
r = s.toollogo("4-муис", {"mouse": 4, "keyboard": 3}, "bat")
assert [x["diff"] for x in r] == [-1, 0]
assert {i["item"]: i["qty"] for i in s.get_aguulakh("4-муис")} == {"mouse": 4, "keyboard": 3}
assert len(s.data["Тооллого 2026-12"]) == 3

# Checklist: салбар хоосон = бүгдэд, өөр салбарынх харагдахгүй
s._ensure_tab(sh.TAB_CHECK, sh.CHECK_HEADERS)
s.data[sh.TAB_CHECK] += [["Шал угаах", ""], ["PC асаах", "4-МУИС"], ["Касс", "түмэн"], ["", ""]]
assert s.get_checklist("4-муис") == ["Шал угаах", "PC асаах"]
print("ok")
