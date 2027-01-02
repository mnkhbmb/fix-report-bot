"""Ирц / тооллого / checklist логикийн шалгалт (Google API хүрэхгүй, санах ойд)."""
import os
os.environ.setdefault("GOOGLE_SHEET_ID", "x")
os.environ.setdefault("GOOGLE_CREDS_FILE", "none")

import sheets as sh


class Mem(sh.SheetsClient):
    def __init__(self): self.data = {}
    def _ensure_tab(self, tab, headers, sheet_id=None): self.data.setdefault(tab, [list(headers)])
    def _get_rows(self, tab, sheet_id=None): return [list(r) for r in self.data[tab]]
    def _append_rows(self, tab, rows, sheet_id=None): self.data[tab] += [list(r) for r in rows]
    def _update_cell(self, tab, n, col, value, sheet_id=None):
        r = self.data[tab][n - 1]; i = ord(col) - 65
        r += [""] * (i + 1 - len(r)); r[i] = value


s = Mem()
T = ["2026-12-01 09:00"]
sh._now = lambda: T[0]

# Ирц: Ажилчид табаас (идэвхгүй, өөр салбар харагдахгүй), тогтмол цаг, өдөрт давхар бүртгэхгүй
s._ensure_tab(sh.STAFF_TAB, sh.STAFF_HEADERS)
s.data[sh.STAFF_TAB] += [
    ["Дөлгөөн", "4-муис", "Админ", "10", "", "7000", "TDB", "111", "1"],
    ["Ринчинсүрэн", "4-муис", "Админ", "10", "14", "7000", "TDB", "222"],
    ["Гарсан", "4-муис", "Админ", "10", "", "7000", "", "", "0"],
    ["Цолмон", "4-МУИС", "Үйлчлэгч", "7", "", "7,000"],
    ["Галбадрах", "4-ps", "Админ", "12", "", "10000"]]
st = {p["name"]: p for p in s.get_staff("4-муис")}
assert list(st) == ["Дөлгөөн", "Ринчинсүрэн", "Цолмон"] and st["Цолмон"]["rate"] == 7000
r = s.irts_add("4-муис", [(st["Дөлгөөн"], "Өдөр"), (st["Ринчинсүрэн"], "Орой")], "admin")
assert r["added"] == [("Админ", "Дөлгөөн (Өдөр, 10ц)"), ("Админ", "Ринчинсүрэн (Орой, 14ц)")], r
assert s.irts_add("4-муис", [(st["Дөлгөөн"], "Өдөр")], "admin")["skipped"] == ["Дөлгөөн"]
assert s.irts_add("4-ps", [(st["Дөлгөөн"], "Өдөр")], "a")["skipped"] == ["Дөлгөөн"]   # өөрийн салбараар бичигдэнэ
T[0] = "2026-12-16 19:00"; s.irts_add("4-муис", [(st["Ринчинсүрэн"], "Орой"), (st["Цолмон"], "Өдөр")], "a")
T[0] = "2026-12-17 09:00"; s.irts_add("4-муис", [(st["Ринчинсүрэн"], "Өдөр")], "a")
s.data["Ирц 2026-12"].append(["2026-12-17", "Шинэхүү", "4-ps", "Өдөр", "12", "10000", "a"])   # Ажилчид-д алга

# Өөр цаг: шинэ бүртгэл, аль хэдийн бүртгэснийг засах; v3-ийн бодит цагийг хөндөхгүй; тооцоонд тэр цаг нь
assert [sh.parse_hours(x) for x in ("12", "7,5", "12ц", "9-21", "09:30 - 21:00", "21-9", "0", "25", "9-9", "abc", "")] == [
    12, 7.5, 12, 12, 11.5, 12, None, None, None, None, None]
z = Mem(); z._ensure_tab("Ирц 2026-12", sh.IRTS_HEADERS)
A, C = ({"name": n, "branch": "4-муис", "role": "Заал", "day": 8, "night": 0, "rate": 7000} for n in ("Алтансүх", "Тэргүүн"))
r = z.irts_add("4-муис", [({**A, "custom": (12, "9-21")}, "Өдөр"), (C, "Өдөр")], "a")
assert r["added"] == [("Заал", "Алтансүх (Өдөр, 12ц) 🕒 9-21"), ("Заал", "Тэргүүн (Өдөр, 8ц)")]
assert z.data["Ирц 2026-12"][1][4:] == ["12", "7000", "a", "өөр цаг: 9-21 (тогтмол 8ц)"]
r = z.irts_add("4-муис", [({**C, "custom": (12, "12")}, "Өдөр"), (A, "Өдөр")], "b")
assert r["changed"] == ["Тэргүүн (Өдөр, 8ц → 12ц)"] and r["skipped"] == ["Алтансүх"] and z.data["Ирц 2026-12"][2][4] == "12"
z.data["Ирц 2026-12"][2][7] = "v3:1"
assert z.irts_add("4-муис", [({**C, "custom": (9, "9")}, "Өдөр")], "b")["skipped"] == ["Тэргүүн"] and len(z.data["Ирц 2026-12"]) == 3
tt = sh.build_tootsoo([A, C], z.data["Ирц 2026-12"][1:], 12, 16, 31)["Заалны ажилчид"][1]
assert [(t["hours"], t["pay"]) for t in tt] == [(12, 84000), (12, 84000)]

# Шинэ ажилтан: салбарын цагийн үнэлгээ, давхар нэмэхгүй, гарсан хүнийг буцаана
assert s.add_staff("4-МУИС", "Шинэ", "Заал", 8, 0) == "added" and s.data[sh.STAFF_TAB][-1][:6] == ["Шинэ", "4-муис", "Заал", "8", "", "7000"]
assert s.add_staff("4-муис", "Шинэ", "Заал", 8, 0) == "exists"
assert s.add_staff("4-муис", "Гарсан", "Админ", 0, 14, 8000) == "back" and "Гарсан" in [p["name"] for p in s.get_staff("4-муис")]
assert s.staff_leave("4-муис", ["Шинэ", "Галбадрах"]) == ["Шинэ"] and "Шинэ" not in [p["name"] for p in s.get_staff()]
s.data[sh.STAFF_TAB] = [r for r in s.data[sh.STAFF_TAB] if r[0] not in ("Шинэ", "Гарсан")]
# Нэмэлт цаг: өөрийн салбарт, нэг өдөр нийлнэ
T[0] = "2026-12-16 22:00"; s.irts_extra([st["Цолмон"]], 3, "4-ps", "a")

# Тооцоо: 16-31 → салбар бүрт таб; 12-01-ийн мөр орохгүй
rows = [r for r in s.data["Ирц 2026-12"][1:] if r[0] >= "2026-12-16"]
out = sh.build_tootsoo(s.get_staff(), rows, 12, 16, 31)
assert list(out) == ["4-муис", "Үйлчлэгч эгч нар", "4-ps"], list(out)
grid, tot, blocks = out["4-муис"]
assert {t["name"]: (t["days"], t["pay"], t["hours"]) for t in tot} == {
    "Дөлгөөн": (0, 0, 0), "Ринчинсүрэн": (2, 168000, 24)}
assert grid[0] == ["Админ"] and grid[2][4] == "Ринчинсүрэн" and grid[1][6] == "222"
assert grid[3][4:7] == ["12,16 Орой", "7000", "14"] and grid[3 + 16][4:7] == ["Нийт", "168000", "24"]
assert ["Үйлчлэгч"] not in grid
g2, t2, _ = out["Үйлчлэгч эгч нар"]   # үйлчлэгч салбараараа бүлэглэгдэнэ
assert g2[0] == ["4-муис"] and g2[2][0] == "Цолмон" and t2[0]["hours"] == 10 and t2[0]["pay"] == 70000
assert ["12,16 Өдөр+Нэмэлт", "7000", "10", ""] in [row[0:4] for row in g2]
assert blocks[:3] == [("role", 0, 0), ("person", 1, 0), ("person", 1, 4)], blocks
assert [t["name"] for t in out["4-ps"][1]] == ["Галбадрах", "Шинэхүү"]
# гарсан хүн: ирцтэй бол үүргээрээ гарна, ирцгүй бол гарахгүй
x = sh.build_tootsoo([{"name": "Г", "branch": "a", "role": "Үйлчлэгч", "left": True}, {"name": "Х", "branch": "a", "role": "Админ", "left": True}],
                     [["2026-12-16", "Г", "a", "Өдөр", "7", "7000"]], 12, 16, 31)
assert list(x) == ["Үйлчлэгч эгч нар"]
# ижил нэр, өөр салбар → холилдохгүй
x = sh.build_tootsoo([{"name": "Буян", "branch": "a", "role": ""}, {"name": "Буян", "branch": "b", "role": ""}],
                     [["2026-12-16", "Буян", "A", "Өдөр", "7", "7000"]], 12, 16, 31)
assert x["a"][1][0]["days"] == 1 and x["b"][1][0]["days"] == 0

# Тооллого: агуулахыг тоолсон тоогоор тавьж, зөрүүг бичнэ
sh._now = lambda: "2026-12-03 10:00"
s.adjust_stock("4-муис", "mouse", 5)
s.adjust_stock("4-муис", "keyboard", 3)
r = s.toollogo("4-муис", {"mouse": 4, "keyboard": 3}, "bat")
assert [x["diff"] for x in r] == [-1, 0]
assert {i["item"]: i["qty"] for i in s.get_aguulakh("4-муис")} == {"mouse": 4, "keyboard": 3}
assert len(s.data["Тооллого 2026-12"]) == 3
s.adjust_stock("4-муис", "аяга", 10, "", "Гал тогоо"); s.adjust_stock("4-муис", "mouse", 0, "", "PC нөөц")
assert [i["item"] for i in s.get_aguulakh("4-муис", "Гал тогоо")] == ["аяга"]
assert [i["item"] for i in s.get_aguulakh("4-муис", "PC нөөц")] == ["mouse"] and len(s.get_aguulakh("4-муис")) == 3
assert s.add_stock_new("4-муис", [("шүүр", 3, "Цэвэрлэгээ"), ("Mouse", 9, "PC нөөц"), ("x", 1, "буруу")]) == ["шүүр", "x"]
assert {i["item"]: i["cat"] for i in s.get_aguulakh("4-муис")}["x"] == "Бусад"

# Checklist: салбар хоосон = бүгдэд, өөр салбарынх харагдахгүй
s._ensure_tab(sh.TAB_CHECK, sh.CHECK_HEADERS)
s.data[sh.TAB_CHECK] += [["Шал угаах", ""], ["PC асаах", "4-МУИС"], ["Касс", "түмэн"], ["", ""]]
assert s.get_checklist("4-муис") == ["Шал угаах", "PC асаах"]
# v3 ээлж → Ирц: бодит цаг, давхардахгүй, гараар бичсэнийг дарахгүй, нэг ээлжийн хэсгүүд нийлнэ
T[0] = "2026-12-20 09:00"; sh._now = lambda: T[0]
add = lambda n, d, h, i: s.irts_shift(n, "4-муис", d, "Орой", h, i)
assert add("Ринчинсүрэн", "2026-12-18", 11.85, "a1") == "added" and add("Ринчинсүрэн", "2026-12-18", 11.85, "a1") == "exists"
assert add("Ринчинсүрэн", "2026-12-18", 2.78, "a2") == "added"
assert add("Ринчинсүрэн", "2026-12-16", 14.2, "a3") == "replaced" and add("Хэн ч биш", "2026-12-18", 1, "a4") == "no_staff"
assert [r[4:] for r in s.data["Ирц 2026-12"] if r[:2] == ["2026-12-16", "Ринчинсүрэн"]] == [["14", "7000", "v3", "v3:a3"]]
assert add("Ринчинсүрэн", "2026-12-16", 14.2, "a3") == "exists"
assert s.irts_done("2026-12-18", "Орой") == {"4-муис"} and s.irts_done("2026-12-18", "Өдөр") == set()
g = sh.build_tootsoo(s.get_staff("4-муис"), [r for r in s.data["Ирц 2026-12"] if r[0] == "2026-12-18"], 12, 16, 31)
assert [round(t["hours"], 2) for t in g["4-муис"][1] if t["name"] == "Ринчинсүрэн"] == [15]
from datetime import datetime as D
import v3
assert v3.slot(D(2026, 12, 17, 9, 7)) == ("2026-12-17", "Өдөр") and v3.slot(D(2026, 12, 17, 18, 43)) == ("2026-12-17", "Орой")
assert v3.slot(D(2026, 12, 17, 6, 23)) == ("2026-12-16", "Орой")
# Haalt-ын мөрөнд системийн report + томьёо (K:M), хуучин толгойд K:M нэмнэ
s.data["Тооцоо-x"] = [["Өглөө"], sh.TOO_HEADERS, ["2026.12.24", "Мөнхболд", "31500"], ["Орой"], sh.TOO_HEADERS, ["2026.12.24", "Б"]]
sent = []
class _V:
    def batchUpdate(self, spreadsheetId, body): sent.append(body); return self
    def execute(self): pass
s.svc = type("Svc", (), {"values": lambda self: _V()})()
assert s.set_haalt_report("x", "Орой", "2026.12.23", 4000, {"qr": 71959, "tpos": 3000})
assert not s.set_haalt_report("x", "Бүтэн гараа", "2026.12.24", 1)
d = sent[0]["data"]
assert d[0] == {"range": "'Тооцоо-x'!K6:R6", "values": [[4000, "", "", 71959, "", "", 3000, ""]]}
assert [x["range"] for x in d[1:]] == ["'Тооцоо-x'!K2:S2", "'Тооцоо-x'!K5:S5"]
# Хувааж хаасан ээлж: системийн дүн 2 мөрөнд давхардахгүй
s.data["Тооцоо-y"] = [["2026.12.31", "А", "1"] + [""] * 6 + ["Орой", "5000"] + [""] * 7 + ["x"], ["2026.12.31", "Б", "2"] + [""] * 6 + ["Орой"] + [""] * 8 + ["x"]]
sent.clear()
assert s.set_haalt_report("y", "Орой", "2026.12.31", 5000) and not sent
assert s.set_haalt_report("y", "Орой", "2026.12.31", 7000) and sent[0]["data"][0]["range"] == "'Тооцоо-y'!K2:R2"
sent.clear(); assert s.set_haalt_reports("y", [("Орой", "2026.12.31", 12000, {})]) == []
assert [(x["range"][-5:], x["values"][0][0]) for x in sent[0]["data"]] == [("K2:R2", 12000), ("K1:R1", "")]
# Сарын тооцоо: Бүтэн гараа → Өдөр, J тэмдэгтэй мөр, нэг өдрийн 2 мөр нийлнэ, өөр сар орохгүй
raw = [["Өглөө"], sh.TOO_HEADERS,
       ["2026.12.1", "Мөнхболд", "10,000", "0", "хоол", "", "42000", "", "", "", "52000", "", "", "45,500", "32000", "", "40000", "65486"],
       ["2026.11.30", "Х", "5"], ["Орой"], sh.TOO_HEADERS, ["2026.12.2", "Б", "100"],
       ["Бүтэн гараа"], ["2026.12.2", "Мөнхболд", "1000", "30000", "", "", "2000"],
       ["2026.12.1", "В", "50", "", "", "", "", "", "", "Орой"] + [""] * 8 + ["2026-12-02 09:03"]]
e = sh.parse_haalt(raw, 2026, 12)
assert sorted(e) == [("Орой", 1), ("Өдөр", 1), ("Өдөр", 2)] and e[("Орой", 1)]["worker"] == ["Б", "В"] and e[("Орой", 1)]["cash"] == 150
d1 = e[("Өдөр", 1)]
assert (d1["cash"], d1["report"], d1["qr"], d1["pos"], d1["tqr"], d1["tpos"], d1["member"], d1["notes"]) == (10000, 52000, 45500, 32000, None, 40000, 65486, ["хоол"])
g, b, s0 = sh.build_haalt_grid("3-peace", e, 2026, 12)
assert b == [(0, 31), (36, 31)] and s0 == 72
assert g[2][:8] == ["2026.12.1", "Мөнхболд", 52000, 10000, 42000, 0, 0, "=D3+E3+F3+G3"] and g[2][9:13] == [45500, 32000, "", 40000]
assert g[2][13:17] == ["=SUM(J3:M3)", '=IF(C3="",H3,C3)+N3', 65486, "хоол"] and "✅ Таарсан" in g[2][8] and g[3][2] == ""
assert g[33][2] == "=SUM(C3:C33)" and g[74][14] == "=O34+O70"
# Шөнө 02:00-д бүртгэсэн Орой → өмнөх өдөр (сар дамжина), Өдөр → тэр өдөр
sh._now = lambda: "2027-01-01 02:00"
s.irts_add("4-муис", [(st["Ринчинсүрэн"], "Орой"), (st["Дөлгөөн"], "Өдөр")], "a")
assert s.data["Ирц 2026-12"][-1][:4] == ["2026-12-31", "Ринчинсүрэн", "4-муис", "Орой"]
assert s.data["Ирц 2027-01"][-1][:4] == ["2027-01-01", "Дөлгөөн", "4-муис", "Өдөр"]
print("ok")
# v3 админ өгсөн цаг: шууд зогсоосон → тооцохгүй; ижил минутын төлөгдсөн сунгалт ≤60с → зөвхөн анхааруулга
from datetime import datetime as DT, timedelta as TD
t0 = DT(2026, 12, 26, 14)
lg = lambda sid, kind, mins, amt, sec=0: {"session": sid, "kind": kind, "durationMinutes": mins, "calculatedAmount": amt,
                                          "createdAt": t0 + TD(seconds=sec)}
L = v3.flag_logs([lg("A", "create", 60, 6000), lg("B", "extend", 30, 3000), lg("C", "extend", 30, 3000), lg("D", "create", 60, 5000)],
                 {"A"}, [{"sessionId": "B", "durationMinutes": 30, "updatedAt": t0 + TD(seconds=45)},
                         {"sessionId": "C", "durationMinutes": 30, "updatedAt": t0 + TD(seconds=90)}])
assert [l["flag"] for l in L] == ["stopped", "dup", None, None]
assert sum(l["calculatedAmount"] for l in L if l["flag"] != "stopped") == 11000   # dup хасагдахгүй
assert [l["flag"] for l in v3.flag_logs([lg("X", "create", 60, 6000)], set(), [])] == [None]   # зогсоосонгүй → өөрчлөлтгүй
import discord
_orig, sh.SheetsClient = sh.SheetsClient, type("S", (), {"__init__": lambda s, *a, **k: None})
discord.Client.run = lambda *a, **k: None
import bot as B
sh.SheetsClient = _orig
txt = B.grants_text("9-суис", "2026-12-26", "Орой", [{"admin": "huslen", "start": t0, "end": t0 + TD(hours=14), "logs": [
    {"at": t0, "pc": "PC-1", "min": 60, "amount": 6000, "kind": "create", "flag": "stopped"},
    {"at": t0, "pc": "PC-139", "min": 30, "amount": 4000, "kind": "extend", "flag": "dup"}]}])
assert "шууд зогсоосон, тооцоогүй" in txt and "QR-аар бас төлсөн, шалгах" in txt and "НИЙТ: 1 удаа · 0ц 30м · 4,000₮" in txt
# Ирц: үүргээр бүлэглэж зураасаар тусгаарлана; ганц үүрэгтэй бол зураасгүй
txt = B.irts_text([("Үйлчлэгч", "Очмаа"), ("Админ", "Дөлгөөн"), ("Тогооч", "Эрдэнэбадрах"), ("Админ", "Билгүүн")])
assert txt.count("━━━\n") == 2 and [w for w in txt.replace("*", "").split() if w[0] not in "✅━👤🍳👩"] == [
    "Админ", "Дөлгөөн", "Билгүүн", "Тогооч", "Эрдэнэбадрах", "Үйлчлэгч", "Очмаа"], txt
assert "━" not in B.irts_text([("Админ", "Дөлгөөн")])
async def _view():
    v = B.IrtsView("4-муис", [{"name": n, "role": r, "day": 7, "night": 0} for n, r in (("Очмаа", "Үйлчлэгч"), ("Дөлгөөн", "Админ"))])
    assert [o.label for o in v.sel.options] == ["Дөлгөөн", "Очмаа"] and [p["name"] for p in v.staff] == ["Дөлгөөн", "Очмаа"]
    v.picked = list(v.staff); assert v.set_hours("Дөлгөөн: 9-21\nочмаа: 7\nБат: 5") == ["Бат: 5"]
    assert v.staff[0]["custom"] == (12, "9-21") and not v.staff[1]["custom"] and "**12ц** 🕒" in v.text() and "`Бат: 5`" in v.text(["Бат: 5"])
    assert v.set_hours("Дөлгөөн: 30") and v.staff[0]["custom"][0] == 12   # буруу бол хэвээр
    assert B.HoursModal(v).lines.default == "Дөлгөөн: 9-21\nОчмаа: 7"
import asyncio; asyncio.run(_view())
print(txt)
# /haalt засвар: хуучин → шинэ, шалтгаан; анхны хаалт өөрчлөгдөөгүй хэлбэрээр
base = {"branch": "4-муис", "shift": "Орой", "date": "2026.12.30", "worker": "Шид-Очир", "cash": 27000, "kart": 1247670, "zardal": 78600,
        "qpay": 0, "notes": "a", "net_total": 1274670, "saved": True, "old": None}
em = B.haalt_embed(base, "lof4")
assert "ЗАСВАР" not in em.title and "~~" not in em.fields[0].value and len(em.fields) == 2
fx = {**base, "old": {**base, "cash": 40500, "stamp": "2026-12-31 08:30"}}
em = B.haalt_embed(fx, "lof4", "буруу тоолсон")
assert "ЗАСВАР" in em.title and "~~40,500₮~~ → `27,000₮`" in em.fields[0].value and "~~1,288,170₮~~ → `1,274,670₮`" in em.fields[0].value
assert em.fields[-1].value == "буруу тоолсон" and "анх 12/31 08:30" in em.footer.text and B.haalt_changes(fx) == ["Бэлэн мөнгө 40,500₮ → 27,000₮"]
assert "ХАДГАЛАГДААГҮЙ" in B.haalt_exists_embed(fx).title


class _Msg:
    def __init__(s): s.edits = []
    async def edit(s, **k): s.edits.append(k)
class _I:   # хуурамч interaction
    def __init__(s): s.user = type("U", (), {"id": 1, "__str__": lambda u: "lof4"})(); s.sent, s.msg, s.response, s.followup = [], _Msg(), s, s
    async def defer(s, **k): pass
    async def send(s, *a, **k): s.sent.append((a, k)); return s.msg
    async def edit_message(s, **k): s.sent.append(((), k))
    async def send_message(s, *a, **k): s.sent.append((a, k))
async def _fix_flow():
    calls, posts = [], []
    def add(**d): calls.append(d); return {**fx, "same": False, "saved": bool(d["mode"])}
    B.client.sheets = type("S", (), {"add_haalt": staticmethod(add), "haalt_month": staticmethod(lambda *a: posts.append(a))})()
    async def mg(t): posts.append(t)
    B.to_mgmt = mg
    data = {k: base[k] for k in ("branch", "shift", "worker", "cash", "kart", "zardal", "qpay", "notes")}
    i = _I(); await B.save_haalt(i, data)
    v = i.sent[0][1]["view"]
    assert [b.label for b in v.children] == ["Засвар", "Болих"] and not posts   # ижил нэр → "Тусдаа хаалт" алга
    await v.finish(i, "fix", "буруу тоолсон"); await v.finish(i, "fix", "x")   # 2 дахь даралт хадгалахгүй
    assert [c["mode"] for c in calls] == ["", "fix"] and "ЗАСВАР" in i.msg.edits[0]["embed"].title and i.msg.edits[0]["view"] is None
    assert "40,500₮ → 27,000₮" in posts[0] and "буруу тоолсон" in posts[0] and posts[1] == ("4-муис", "2026-12")
    v = B.HaaltExistsView({**data, "worker": "Shid"}, fx["old"], 1)
    assert len(v.children) == 3
asyncio.run(_fix_flow())
print("ok v3 flags")
assert v3.haalt_key("2026-12-26", "Орой") == ("Орой", "2026.12.26") and v3.haalt_key("2026-12-31", "Орой") == ("Орой", "2026.12.31")
assert v3.haalt_key("2026-12-26", "Өдөр") == ("Өглөө", "2026.12.26")
print("ok haalt_key")
# Орлогын мессежүүд нэг загвартай, дүн нь нийлдэг (2027-01-01-ний 3-peace-ийн бодит ээлж)
sx = {"id": "6b37", "branch": "3-peace", "admin": "munkhbold", "active": False, "start": DT(2027, 1, 1, 11, 3), "end": DT(2027, 1, 1, 18, 48),
      "date": "2027-01-01", "shift": "Өдөр", "hours": 7.75, "qr": 60877, "pos": 0, "top_qr": 0, "top_pos": 26000, "buffet": 0, "buffet_qpay": 0,
      "member": 75752, "manual": 103560, "cash": 12000, "g41": 1, "g41_sum": 12000, "money": 202437, "till": 115560,
      "direct": {"qr": 60877, "pos": 0, "tqr": 0, "tpos": 26000, "member": 75752}}
hx = {"date": "2027.1.1", "worker": "Мөнхболд", "cash": 62500, "kart": 50000, "qpay": 0, "zardal": 0}
rx = {"total": 1790400, "expense": 40000, "startedAt": "2026-12-31 09:00:00", "createdAt": "2027-01-01 08:55:00", "admin_cash": 62500, "admin_qpay": 0,
      "admin_card": 1687900, "deposits": {"cash": 20000, "qpay": 30000}}
e1, e2 = B.v3_shift_embed(sx, "📋 Ирц: Мөнхболд 7ц 45м → 8ц"), B.v3_haalt_embed("3-peace", "Өглөө", hx, sx, "Бүртгэсэн: lof3")
e3 = B.tulgalt_embed("5-paradise", "Орой", {**hx, "kart": 1687900}, rx, 4, "Бүртгэсэн: lof5")
e4 = B.daily_embed([{"name": "4-муис", "total": 0, "expense": 0, "shifts": 0}, {"name": "5-paradise", "total": 1790400, "expense": 0, "shifts": 1}],
                   DT(2026, 12, 31, 9), DT(2027, 1, 1, 9))
assert e1.title == "🌅 3-peace · 01/01 Өдөр · munkhbold — ээлж хаагдлаа" and e2.title == "🌅 3-peace · 01/01 Өдөр · Мөнхболд — хаалтын тулгалт"
assert e1.footer.text == "v3:6b37"   # давхардлаас хамгаалах тэмдэг
for e in (e1, e2): assert all(x in e.description for x in ("Шууд дансанд орсон — `86,877₮`", "`115,560₮`", "Нийт орлого — `202,437₮`"))
assert "⚠ 3,060₮ дутуу" in e2.description and e2.color.value == 0xE74C3C and len(e2.description) < 1024   # field-д ч багтана
assert "✅ Таарсан" in e3.description and "🕘 12/31 09:00 → 01/01 08:55" in e3.description and "— `1,750,400₮`" in e3.description and "Нийт орлого — `1,790,400₮`" in e3.description
assert "⚠ ээлж хаагаагүй" in e4.description and "Нийт орлого — `1,790,400₮`" in e4.description
assert all(B.LINE in e.description and "🕘" in e.description for e in (e1, e2, e3, e4))
b = B.v3_shift_embed({**sx, "buffet": 9000, "buffet_qpay": 4000, "money": 211437, "till": 120560}, "").description
assert "Шууд дансанд орсон — `90,877₮`" in b and "Буфет, QR-аар — `4,000₮`" in b and "Буфет, бэлэн ба карт — `5,000₮`" in b
assert "сүүлийн 4 цагт" in B.tulgalt_embed("4-муис", "Орой", hx, None, 4, "f").description
# Өглөөний тайлан 10:30: v3 салбарууд, 10:30-аас өмнө хаасан шөнийн ээлж өчигдрийнхөд; өдөр бүрийн цонх давхцахгүй
assert (B.DAILY_AT.hour, B.DAILY_AT.minute) == (10, 30) and B.DAILY_AT.utcoffset() == TD(hours=8)
ends = [DT(2027, 1, 1, 10, 29), DT(2026, 12, 31, 19), DT(2027, 1, 1, 10, 30), DT(2026, 12, 31, 10, 29), DT(2027, 1, 1, 10)]   # UB
class _Shifts:
    def find(s, q):
        lo, hi = q["endedAt"]["$gte"], q["endedAt"]["$lt"]
        return [{"e": e} for e in ends if lo <= e - TD(hours=8) < hi] if str(q["branch"]) == v3.BRANCH_MAP["3-peace"] else []
_old = v3._db, v3.summarize, v3.enabled
v3.enabled, v3._db = lambda: True, lambda: type("D", (), {"shifts": _Shifts()})()
v3.summarize = lambda d, x, n: {"hours": 0 if x["e"].hour == 10 and x["e"].minute == 0 else 12, "money": 0 if x["e"].hour == 10 and x["e"].minute == 0 else 100000, "member": 0}
day = v3.daily_totals(DT(2026, 12, 31, 10, 30), DT(2027, 1, 1, 10, 30))
assert day == [{"name": "3-peace", "shifts": 2, "total": 200000, "expense": 0}, {"name": "9-суис", "shifts": 0, "total": 0, "expense": 0}], day
def _boom(): raise OSError("x")
v3._db = _boom; assert v3.daily_totals(DT(2026, 12, 31), DT(2027, 1, 1)) is None
v3._db, v3.summarize, v3.enabled = _old
sent_d = []
B.TULGALT_CHANNEL_ID = 1
async def _ready(): pass
async def _send(**k): sent_d.append(k["embed"])
B.client.wait_until_ready, B.client.get_channel = _ready, lambda i: type("C", (), {"send": staticmethod(_send)})()
vo = [{"name": "5-paradise", "total": 1790400, "expense": 0, "shifts": 1}]
B.vtms.daily_totals, v3.daily_totals = lambda a, b: vo, lambda a, b: [{"name": "3-peace", "total": 202437, "expense": 0, "shifts": 2}]
asyncio.run(B.daily_report.coro())
v3.daily_totals = lambda a, b: None; asyncio.run(B.daily_report.coro())
assert "Нийт орлого — `1,992,837₮`" in sent_d[0].description and "3-peace" in sent_d[0].description and "10:30" in sent_d[0].description
assert "⚠ v3-ээс уншиж чадсангүй" in sent_d[1].description and "1,790,400₮" in sent_d[1].description
e4 = B.daily_embed([{"name": "4-муис", "total": 0, "expense": 0, "shifts": 0}, {"name": "4-ps", "total": 0, "expense": 0, "shifts": 0}] + vo
                   + [{"name": "3-peace", "total": 402437, "expense": 0, "shifts": 2}, {"name": "9-суис", "total": 650000, "expense": 0, "shifts": 2}],
                   DT(2026, 12, 31, 10, 30), DT(2027, 1, 1, 10, 30))
print("ok money messages")
# Claude ажлын тайлан → Тайлан таб: зөвхөн тухайн өдөр, давхардахгүй, хоосон бол юу ч нэмэхгүй
sh.CLAUDE_LOG_SHEET_ID = "c"
s.data["Sheet1"] = [["Огноо", "Төсөл", "Хийсэн ажил", "Үр дүн", "Эх сурвалж"],
                    ["2027-01-02", "Lof", "Bot засвар", "push хийсэн", "claude"],
                    ["2027-01-02", "Viot", "Landing", "", ""], ["2027-01-01", "Lof", "Хуучин", "", ""]]
s._ensure_tab(sh.TAB_LOG, sh.LOG_HEADERS)
assert s.import_claude_log("2027-01-02") == 2 and s.import_claude_log("2027-01-02") == 0
assert [r[2:4] for r in s.data[sh.TAB_LOG][1:]] == [["Lof: Bot засвар — push хийсэн", "Lof"], ["Viot: Landing", "Viot"]]
assert s.import_claude_log("2027-01-03") == 0
print("ok claude_log")
