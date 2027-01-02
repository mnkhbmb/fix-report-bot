"""
sheets.py — Google Sheets клиент (3 tab)

[Repairs]   — Засварлаж байгаа REP бүртгэл
[Fixed]     — Дууссан REP бүртгэл (тайлбартай)
[Shipments] — SHP багцын бүртгэл

Repairs баганууд:
  A: REP ID   B: SHP ID   C: Салбар   D: Зүйл   E: Тоо
  F: Бүртгэсэн   G: Огноо   H: Статус

Fixed баганууд:
  A: REP ID   B: SHP ID   C: Салбар   D: Зүйл   E: Тоо
  F: Бүртгэсэн   G: Бүртгэсэн огноо
  H: Засварласан хүн   I: Засварласан огноо   J: Тайлбар

Shipments баганууд:
  A: SHP ID   B: Салбар   C: Бүртгэсэн   D: Огноо
  E: Статус   F: Хүлээж авсан хүн   G: Хүлээж авсан огноо   H: Тайлбар
"""

import os
import re
import json
import base64
import calendar
import math
import time
import asyncio
import threading
from datetime import datetime, timedelta

# Railway UTC-ээр явдаг — Монголын цаг (UTC+8, зуны цаггүй). POSIX TZ тул tzdata хэрэггүй.
if hasattr(time, "tzset"):   # ponytail: Windows-д tzset алга, тэнд локал цаг аль хэдийн зөв
    os.environ.setdefault("TZ", "ULAT-8")
    time.tzset()
from typing import Optional
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from dotenv import load_dotenv

load_dotenv()


SCOPES     = ["https://www.googleapis.com/auth/spreadsheets"]
# Засварын бүртгэл (Repairs / Fixed / Shipments)
SHEET_ID   = os.environ["GOOGLE_SHEET_ID"]
# Тооцоо/Хаалт + Агуулах + Солилт — тусдаа spreadsheet.
# Тохируулаагүй бол засварын sheet-тэй ижил болж буцна.
REPORT_SHEET_ID = os.environ.get("GOOGLE_REPORT_SHEET_ID", SHEET_ID)
CREDS_FILE = os.environ.get("GOOGLE_CREDS_FILE", "credentials.json")

TAB_REP = "Repairs"
TAB_FIX = "Fixed"
TAB_SHP = "Shipments"
TAB_SWAP = "Солилт"
TAB_ACT = "Акт"   # хүлээлцэх акт — зүйл бүр нэг мөр (серийн дугаараар хайхад хялбар)
ACT_HEADERS = [
    "Акт ID", "Огноо", "Хаанаас", "Хаашаа", "Өгсөн", "Хүлээн авсан",
    "Зүйл", "Тоо", "Серийн дугаар", "Тэмдэглэл", "Discord"
]
TAB_LOG = "Тайлан"     # өдөр тутмын хийсэн ажил
LOG_HEADERS = ["Огноо", "Цаг", "Бичлэг", "Tag", "Эх", "Хэн", "Баг"]   # Эх = нэгтгэсэн эх бичлэгийн текст, Хэн = имэйл, Баг = "1"
# ponytail: tag нэр текстэд байвал автомат (жш "Lof 4 орсон" → Lof). LOG_TAGS env-ээр өөрчилнө
TAGS = [t.strip() for t in os.environ.get("LOG_TAGS", "Lof,Viot").split(",") if t.strip()]


def auto_tag(text: str) -> str:
    low = text.lower()
    return next((t for t in TAGS if t.lower() in low), "")
CLAUDE_LOG_SHEET_ID = os.environ.get("CLAUDE_LOG_SHEET_ID", "")   # "Claude ajliin tailan" — service account-д Viewer
TAB_TASK = "Ажлууд"    # хийх ажлын жагсаалт
TAB_NOTE = "Ажлын тэмдэглэл"   # ажил дээр өдөр өдрөөр юу болсныг чөлөөтэй бичнэ
NOTE_HEADERS = ["Ажил ID", "Огноо", "Цаг", "Бичлэг", "Хэн"]
# Хэрэглэгчид: USERS="a@gmail.com=Мөнхбямба,b@gmail.com=Бат". Эхнийх нь админ — эзэнгүй хуучин мөрүүд түүнийх.
USERS = {e.strip().lower(): n.strip() for e, _, n in
         (u.partition("=") for u in os.environ.get("USERS", "").split(",")) if e.strip()}
ADMIN = next(iter(USERS), "")


CLOSED = ("Хийсэн", "Болисон")   # хаагдсан ажлын төлөв (Болисон = цуцалсан)


def can_see(t: dict, me: str) -> bool:
    """Багийн ажил бүгдэд, хувийн ажил зөвхөн эзэндээ."""
    return t["team"] == "1" or t["owner"] == me
TASK_HEADERS = ["ID", "Ажил", "Төлөв", "Нэмсэн", "Дууссан", "Тэмдэглэл", "Эх", "Зураг", "Tag", "Яаралтай", "Дуусах", "Эзэн", "Баг"]   # Яаралтай = "1", Дуусах = YYYY-MM-DD
# Эх = main ажлын ID (sub бол), Зураг = файлын нэрс таслалаар
# Тооцоо нь салбар бүрт тусдаа tab үүснэ: "Тооцоо-{branch}"
TOO_PREFIX = "Тооцоо-"
# Агуулах бас салбар бүрт тусдаа tab: "Агуулах-{branch}"
AGU_PREFIX = "Агуулах-"

REP_HEADERS = [
    "REP ID", "SHP ID", "Салбар", "Зүйл", "Тоо",
    "Бүртгэсэн", "Огноо", "Статус"
]
FIX_HEADERS = [
    "REP ID", "SHP ID", "Салбар", "Зүйл", "Тоо",
    "Бүртгэсэн", "Бүртгэсэн огноо",
    "Засварласан хүн", "Засварласан огноо", "Тайлбар",
    "Буцаасан хүн", "Буцаасан огноо"
]
SHP_HEADERS = [
    "SHP ID", "Салбар", "Бүртгэсэн", "Огноо",
    "Статус", "Хүлээж авсан хүн", "Хүлээж авсан огноо", "Тайлбар"
]
TOO_HEADERS = [
    "Огноо", "Ажилтан", "Бэлэн мөнгө", "Зардал", "Зардлын задаргаа",
    "Mobile qpay", "Карт данс", "Нийт орлого", "Бүртгэсэн"
]
# K..R — системийн дүн (v3/VTMS). K = админы гараар дамжих ёстой (v3: админ өгсөн цаг + буфет бэлэн; VTMS: нийт),
# N..Q = админгүй, шууд дансанд орсон (v3), R = гишүүний данснаас (мэдээлэл). L, M хоосон (хуучин томьёо байсан).
TOO_REPORT_HEADERS = ["Систем (админаар)", "", "", "Kiosk QR", "POS", "Цэнэглэлт QR", "Цэнэглэлт POS", "Гишүүний данснаас", "Бүртгэсэн цаг"]
# Салбарт нэг tab, доор нь ээлж бүрийн блок дараалж (нягтлангийн зураг шиг)
SHIFTS = ["Өглөө", "Орой", "Бүтэн гараа"]
AGU_HEADERS = ["Зүйл", "Тоо", "Сүүлд шинэчилсэн", "Тэмдэглэл", "Ангилал"]
AGU_CATS = ["Цэвэрлэгээ", "Гал тогоо", "PC нөөц", "Бусад"]
SWAP_HEADERS = ["Огноо", "Салбар", "Зүйл", "Тоо", "Шалтгаан", "Бүртгэсэн"]

# ── Менежерийн ажил: ирц, тооллого, checklist ──
# Sheet 1 (IRTS_SHEET_ID): ирц + тооцоо, сар бүр шинэ таб.  Sheet 2 (TOOLLOGO_SHEET_ID): агуулах + тооллого + checklist.
IRTS_SHEET_ID = os.environ.get("IRTS_SHEET_ID") or REPORT_SHEET_ID
TOOLLOGO_SHEET_ID = os.environ.get("TOOLLOGO_SHEET_ID") or REPORT_SHEET_ID
IRTS_TAB = "Ирц {}"                     # {} = YYYY-MM; админ нэрээр нь бүртгэнэ
IRTS_HEADERS = ["Огноо", "Нэр", "Салбар", "Ээлж", "Цаг", "Цагийн үнэлгээ", "Бүртгэсэн", "Тайлбар"]
STAFF_TAB = "Ажилчид"                   # удирдлага гараар засна
STAFF_HEADERS = ["Нэр", "Салбар", "Үүрэг", "Өдрийн цаг", "Оройн цаг", "Цагийн үнэлгээ", "Банк", "Данс", "Идэвхтэй"]
ROLE_TABS = {"Заал": "Заалны ажилчид", "Үйлчлэгч": "Үйлчлэгч эгч нар"}   # тооцоонд салбараар биш үүргээр
TOOTSOO_TAB = "{} {} ({})"              # салбар бүр тусдаа: "4-муис 2026-12 (16-31)"
COUNT_TAB = "Тооллого {}"
COUNT_HEADERS = ["Огноо", "Салбар", "Зүйл", "Бүртгэлд", "Тоолсон", "Зөрүү", "Хэн"]
TAB_CHECK = "Checklist"                 # удирдлага ажлуудаа энд бичнэ (сар солигдохгүй)
CHECK_HEADERS = ["Ажил", "Салбар"]      # Салбар хоосон = бүх салбар
CHECK_LOG_TAB = "Checklist {}"
CHECK_LOG_HEADERS = ["Огноо", "Салбар", "Хэн", "Хийсэн", "Хийгээгүй"]

# Repairs баганы индекс
R_ID, R_SHP, R_BRANCH, R_ITEM, R_QTY, R_BY, R_DATE, R_STATUS = range(8)

# Fixed баганы индекс
F_ID, F_SHP, F_BRANCH, F_ITEM, F_QTY, F_BY, F_DATE, F_FIX_BY, F_FIX_DATE, F_NOTES, F_RET_BY, F_RET_DATE = range(12)

# Shipments баганы индекс
S_ID, S_BRANCH, S_BY, S_DATE, S_STATUS, S_REC_BY, S_REC_DATE, S_NOTES = range(8)

# Toootsoo (Хаалт) баганы индекс — ээлж бүр тусдаа tab, салбар нь tab нэрэнд
T_DATE, T_WORKER, T_CASH, T_ZARDAL, T_NOTES, T_QPAY, T_KART, T_TOTAL, T_BY = range(9)

# Агуулах баганы индекс
A_ITEM, A_QTY, A_UPDATED, A_NOTES, A_CAT = range(5)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")

def _check_date(d: str):
    try:
        d and datetime.strptime(d, "%Y-%m-%d")
    except ValueError:
        raise ValueError("Огноо буруу (YYYY-MM-DD)") from None


def _safe(row: list, idx: int) -> str:
    return row[idx] if len(row) > idx else ""


# ponytail: нэг глобал lock — googleapiclient (httplib2) thread-safe биш, бас уншаад-бичих
# (ID, мөрийн дугаар) зэрэг явбал эвдэрнэ. Хурдан дараалан дарахад 500 гарч байсныг засна.
LOCK = threading.Lock()

async def db(fn, *a, **kw):
    def run():
        with LOCK:
            return fn(*a, **kw)
    return await asyncio.to_thread(run)


def _fmt(x) -> str:
    """10.0 → '10', 7.5 → '7.5'"""
    return f"{x:g}" if isinstance(x, (int, float)) else str(x)


def build_tootsoo(staff: list, rows: list, m: int, d0: int, d1: int, per_line: int = 4) -> dict:
    """Excel-ийн хэлбэр → {салбар: (grid, totals)}. Таб доторх бүлэг = үүрэг (Админ, Заал…),
    хүн бүр 3 багана (өдөр | цагийн үнэлгээ | цаг), Нийт = Σ үнэлгээ×цаг + хоосон багана. Ажилчид-д байхгүй нэрийг бас гаргана."""
    by = {}
    for r in rows:
        by.setdefault((_safe(r, 1), _safe(r, 2).lower()), {}).setdefault(int(_safe(r, 0)[8:10]), []).append(r)
    people = [dict(p) for p in staff if not p.get("left") or (p["name"], p["branch"]) in by]   # гарсан: ирцтэй бол л
    known = {(p["name"], p["branch"]) for p in people}
    people += [{"name": n, "branch": b, "role": "?", "bank": "", "acct": ""}
               for (n, b) in by if (n, b) not in known]
    for p in people:   # Excel шиг: заал, үйлчлэгч бүх салбараараа нэг табд, бусад нь салбарын табд
        p["tab"] = ROLE_TABS.get(p.get("role", ""), p["branch"])
    out = {}
    for br in dict.fromkeys(p["tab"] for p in people):
        grid, totals, blocks = [], [], []   # blocks = (мөр, багана) хүн бүрийн хүснэгтийн зүүн дээд
        mine = [p for p in people if p["tab"] == br]
        key = (lambda p: p["branch"]) if br in ROLE_TABS.values() else (lambda p: p.get("role", ""))
        for role in dict.fromkeys(key(p) for p in mine):
            group = [p for p in mine if key(p) == role]
            blocks.append(("role", len(grid), 0))
            grid.append([role or "Ажилчид"])
            for i in range(0, len(group), per_line):
                top, head, foot = [], [], []
                body = [[] for _ in range(d0, d1 + 1)]
                for j, p in enumerate(group[i:i + per_line]):
                    blocks.append(("person", len(grid), j * 4))
                    days = by.get((p["name"], p["branch"]), {})
                    top += ["", p.get("bank", ""), p.get("acct", ""), ""]
                    head += [p["name"], "цагийн үнэлгээ", "гарсан цаг", ""]
                    pay = hrs = 0.0
                    for k, d in enumerate(range(d0, d1 + 1)):
                        rs = days.get(d)
                        if rs:   # нэг өдөр хэд хэдэн мөр бол нийлүүлнэ: "12,21 Өдөр+Нэмэлт"
                            mv, hv = _num(_safe(rs[0], 5)), sum(_num(_safe(r, 4)) for r in rs)
                            pay += sum(_num(_safe(r, 5)) * _num(_safe(r, 4)) for r in rs); hrs += hv
                            body[k] += [f"{m},{d} " + "+".join(_safe(r, 3) for r in rs), _fmt(mv), _fmt(hv), ""]
                        else:
                            body[k] += ["", "", "", ""]
                    foot += ["Нийт", _fmt(pay), _fmt(hrs), ""]
                    totals.append({"name": p["name"], "days": len(days), "pay": pay, "hours": hrs})
                grid += [top, head] + body + [foot, []]
        out[br] = (grid, totals, blocks)
    return out


HAALT_VIEW_TAB = "Тооцоо {} {}"   # салбар, YYYY-MM — Тооцоо-{салбар}-аас үүснэ
HAALT_VIEW_HEAD = ["Огноо", "Админ", "Систем: админаар", "Бэлэн", "Карт", "QPay", "Зардал", "Админ тушаасан", "Тулгалт",
                   "Kiosk QR", "POS", "Цэнэглэлт QR", "Цэнэглэлт POS", "Шууд дансанд",
                   "Нийт орлого (① + ②)", "Гишүүний данснаас (мэдээлэл)", "Зардлын задаргаа"]
_DIRECT = (("qr", 13), ("pos", 14), ("tqr", 15), ("tpos", 16), ("member", 17))


HAALT_CUTOFF = 15   # цаг: үүнээс өмнө хаасан (09:00-ийн) хаалт өмнөх өдрийн тооцоонд орно


HAALT_NIGHT = 18    # Орой ээлж үүнээс өмнө эхлээгүй → 15–18 цагт илгээсэн Орой нь өнгөрсөн шөнийнх (засвар)
FIX_TAB = "Хаалт засвар"   # /haalt-ын засварын түүх; тооцоонд орохгүй
FIX_LOG_HEADERS = ["Зассан цаг", "Салбар", "Өдөр", "Ээлж", "Хуучин: ажилтан", "Бэлэн", "Зардал", "QPay", "Карт", "Задаргаа",
                   "Шинэ: ажилтан", "Бэлэн", "Зардал", "QPay", "Карт", "Задаргаа", "Шалтгаан", "Хэн", "Анх бүртгэсэн"]


def haalt_day(now: datetime, shift: str = "") -> str:
    d = now - timedelta(days=now.hour < (HAALT_NIGHT if shift == "Орой" else HAALT_CUTOFF))
    return f"{d.year}.{d.month}.{d.day}"


def _haalt_row_day(r: list, shift: str) -> str:
    """Мөрийн тооцооны өдөр. S багана (бүртгэсэн цаг) хоосон = 2026-12-31-ээс өмнөх хуучин мөр:
    тэнд Орой ээлж хаасан (маргааш) өдрөөрөө бичигдсэн тул 1 хоног ухраана."""
    a = _safe(r, 0).strip()
    if shift != "Орой" or not _safe(r, 1).strip() or _safe(r, 18).strip() or not re.fullmatch(r"\d{4}\.\d{1,2}\.\d{1,2}", a):
        return a
    d = datetime.strptime(a, "%Y.%m.%d") - timedelta(days=1)
    return f"{d.year}.{d.month}.{d.day}"


def parse_haalt(rows: list, y: int, m: int) -> dict:
    """Тооцоо-{салбар}-ын түүхий мөрүүд → {("Өдөр"|"Орой", өдөр): {...}}. Бүтэн гараа → Өдөр. Нэг ээлжид хэд байвал нийлүүлнэ."""
    out, cur = {}, None
    for r in rows:
        a = _safe(r, 0).strip()
        if a in SHIFTS:
            cur = a
            continue
        sh = _safe(r, 9).strip() or cur
        mt = re.fullmatch(r"(\d{4})\.(\d{1,2})\.(\d{1,2})", _haalt_row_day(r, sh))
        if not mt or not _safe(r, 1).strip() or (int(mt[1]), int(mt[2])) != (y, m):
            continue
        e = out.setdefault(("Орой" if sh == "Орой" else "Өдөр", int(mt[3])),
                           {"worker": [], "notes": [], "cash": 0, "zardal": 0, "qpay": 0, "kart": 0, "report": None,
                            **{k: None for k, _ in _DIRECT}})
        e["worker"].append(_safe(r, 1).strip())
        if _safe(r, 4).strip():
            e["notes"].append(_safe(r, 4).strip())
        for k, i in (("cash", 2), ("zardal", 3), ("qpay", 5), ("kart", 6)):
            e[k] += int(_num(_safe(r, i)))
        for k, i in (("report", 10),) + _DIRECT:
            if _safe(r, i).strip():
                e[k] = (e[k] or 0) + int(_num(_safe(r, i)))
    return out


def _tul(a: str, b: str, empty: str = "") -> str:
    """Тулгалтыг үгээр: ✅ Таарсан / ⚠ X₮ дутуу / ⬆ X₮ илүү (1000₮-өөс бага зөрүү = таарсан)."""
    a, empty = f"({a})", empty or f'{b}=""'   # empty: системийн дүнгүй бол хоосон
    return (f'=IF({empty},"",IF(ABS({a}-{b})<1000,"✅ Таарсан",IF({a}>{b},"⬆ "&TEXT({a}-{b},"#,##0")&"₮ илүү",'
            f'"⚠ "&TEXT({b}-{a},"#,##0")&"₮ дутуу")))')


def build_haalt_grid(branch: str, entries: dict, y: int, m: int) -> tuple[list, list, int]:
    """① админаар (тулгана) · ② шууд дансанд · ③ нийт. Өдөр, Орой тусдаа хүснэгт + сарын нийт.
    → (grid, blocks=[(эхлэх мөр, өдрийн тоо)], нийт хэсгийн мөр)."""
    nd = calendar.monthrange(y, m)[1]
    grid, blocks, foots, matched, crange = [], [], [], [], []   # matched: системтэй мөрүүдийн тушаасан (тулгалтад л)
    for sh, title in (("Өдөр", "☀ ӨДӨР 9:00–19:00"), ("Орой", "🌙 ОРОЙ 19:00–9:00")):
        r0 = len(grid)
        blocks.append((r0, nd))
        grid.append([f"{branch} · {title}", "", "① АДМИНААР ДАМЖСАН (админ хариуцна)", "", "", "", "", "", "",
                     "② АДМИНГҮЙ — ШУУД ДАНСАНД", "", "", "", "", "③ НИЙТ"])
        grid.append(list(HAALT_VIEW_HEAD))
        for d in range(1, nd + 1):
            n, e = len(grid) + 1, entries.get((sh, d))
            if not e:
                grid.append([f"{y}.{m}.{d}"])
                continue
            v = lambda k: "" if e[k] is None else e[k]
            grid.append([f"{y}.{m}.{d}", " + ".join(e["worker"]), v("report"), e["cash"], e["kart"], e["qpay"], e["zardal"],
                         f"=D{n}+E{n}+F{n}+G{n}", _tul(f"H{n}", f"C{n}"), v("qr"), v("pos"), v("tqr"), v("tpos"),
                         f"=SUM(J{n}:M{n})", f'=IF(C{n}="",H{n},C{n})+N{n}', v("member"), " | ".join(e["notes"])])
        a, b, f = r0 + 3, r0 + 2 + nd, len(grid) + 1
        foots.append(f)
        matched.append(f'SUMIF(C{a}:C{b},"<>",H{a}:H{b})')
        crange.append(f"C{a}:C{b}")
        grid.append(["Нийт", ""] + [f"=SUM({c}{a}:{c}{b})" for c in "CDEFGH"]
                    + [_tul(matched[-1], f"C{f}", f"COUNT(C{a}:C{b})=0")]
                    + [f"=SUM({c}{a}:{c}{b})" for c in "JKLMNOP"])
        grid += [[], []]
    s0 = len(grid)
    plus = lambda c: "=" + "+".join(f"{c}{f}" for f in foots)
    grid.append([f"{branch} · САРЫН НИЙТ (өдөр + орой)"])
    grid.append(["", "", "Систем: админаар", "", "", "", "Зардал", "Админ тушаасан", "Тулгалт", "", "", "", "",
                 "Шууд дансанд", "Нийт орлого"])
    sm = len(grid) + 1
    grid.append(["", "", plus("C"), "", "", "", plus("G"), plus("H"), _tul("+".join(matched), f"C{sm}", f"COUNT({','.join(crange)})=0"), "", "", "", "",
                 plus("N"), plus("O")])
    return grid, blocks, s0


def _num(v: str) -> float:
    try:
        return float(str(v).replace(",", ""))
    except ValueError:
        return 0.0


def round_hours(h: float) -> int:
    """Бодит цаг → бүхэл: .6-аас дээш бол дээш (12.6 → 13), бусад нь доош (12.05 → 12)."""
    return math.floor(round(h, 4) + 0.4)

assert round_hours(12.05) == 12 and round_hours(12.6) == 13 and round_hours(12.59) == 12


def parse_hours(raw: str) -> float | None:
    """"12", "7,5", "9-21", "09:30-21:00", "21-9" (шөнө дамжсан) → цаг; буруу эсвэл 0.5–24-өөс гадуур → None."""
    raw = re.sub(r"(ц|цаг|ts|tsag|h)$", "", raw.strip().lower()).strip()
    if m := re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*[-–—]\s*(\d{1,2})(?::(\d{2}))?", raw):
        a, am, b, bm = (int(x or 0) for x in m.groups())
        if max(a, b) > 24 or max(am, bm) > 59:
            return None
        h = round(((b * 60 + bm) - (a * 60 + am)) % 1440 / 60, 2)
    elif re.fullmatch(r"\d{1,2}([.,]\d{1,2})?", raw):
        h = float(raw.replace(",", "."))
    else:
        return None
    return h if 0.5 <= h <= 24 else None


class SheetsClient:
    def __init__(self):
        creds = self._load_credentials()
        svc = build("sheets", "v4", credentials=creds)
        self.svc = svc.spreadsheets()
        self._ensure_tabs()

    @staticmethod
    def _load_credentials() -> Credentials:
        """
        Service account credentials уншина. Эрэмбэ:
          1) GOOGLE_CREDS_B64  — base64 болгосон JSON (Railway-д хамгийн найдвартай)
          2) GOOGLE_CREDS_JSON — JSON текст шууд
          3) GOOGLE_CREDS_FILE — локал credentials.json файл
        """
        b64 = os.environ.get("GOOGLE_CREDS_B64", "").strip()
        if b64:
            raw = base64.b64decode(b64).decode("utf-8")
            return Credentials.from_service_account_info(json.loads(raw), scopes=SCOPES)

        raw = os.environ.get("GOOGLE_CREDS_JSON", "").strip()
        if raw:
            # Зарим тохиолдолд гадуур илүү хашилттай орж ирдэг — цэвэрлэнэ
            if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
                raw = raw[1:-1].strip()
            return Credentials.from_service_account_info(json.loads(raw), scopes=SCOPES)

        return Credentials.from_service_account_file(CREDS_FILE, scopes=SCOPES)

    # ── Дотоод тусламж ────────────────────────────────────────────────────────

    _BASE_TABS = [
        (TAB_REP, REP_HEADERS), (TAB_FIX, FIX_HEADERS), (TAB_SHP, SHP_HEADERS),
        (TAB_ACT, ACT_HEADERS), (TAB_LOG, LOG_HEADERS), (TAB_TASK, TASK_HEADERS),
        (TAB_NOTE, NOTE_HEADERS),
    ]

    def _ensure_tabs(self):
        # Засварын sheet — Repairs / Fixed / Shipments
        meta = self.svc.get(spreadsheetId=SHEET_ID).execute()
        existing = {s["properties"]["title"] for s in meta["sheets"]}
        new_tabs = [t for t, _ in self._BASE_TABS if t not in existing]
        if new_tabs:
            self.svc.batchUpdate(
                spreadsheetId=SHEET_ID,
                body={"requests": [
                    {"addSheet": {"properties": {"title": t}}} for t in new_tabs
                ]}
            ).execute()
        for tab, headers in self._BASE_TABS:
            self._ensure_header(tab, headers)

    def _ensure_tab(self, tab: str, headers: list, sheet_id: str = SHEET_ID):
        """Tab байхгүй бол үүсгэнэ, толгойг шалгана."""
        meta = self.svc.get(spreadsheetId=sheet_id).execute()
        existing = {s["properties"]["title"] for s in meta["sheets"]}
        if tab not in existing:
            self.svc.batchUpdate(
                spreadsheetId=sheet_id,
                body={"requests": [{"addSheet": {"properties": {"title": tab}}}]}
            ).execute()
        self._ensure_header(tab, headers, sheet_id)

    def _ensure_header(self, tab: str, headers: list, sheet_id: str = SHEET_ID):
        rows = self._get_rows(tab, sheet_id)
        if not rows or rows[0] != headers:
            self.svc.values().update(
                spreadsheetId=sheet_id,
                range=f"{tab}!A1",
                valueInputOption="RAW",
                body={"values": [headers]}
            ).execute()

    def _get_rows(self, tab: str, sheet_id: str = SHEET_ID) -> list:
        result = self.svc.values().get(
            spreadsheetId=sheet_id,
            range=f"{tab}!A:Z"
        ).execute()
        return result.get("values", [])

    def _append_row(self, tab: str, row: list, sheet_id: str = SHEET_ID):
        self._append_rows(tab, [row], sheet_id)

    def _append_rows(self, tab: str, rows: list, sheet_id: str = SHEET_ID):
        self.svc.values().append(
            spreadsheetId=sheet_id,
            range=f"{tab}!A:A",
            valueInputOption="RAW",
            insertDataOption="INSERT_ROWS",
            body={"values": rows}
        ).execute()

    def _update_cell(self, tab: str, row_num: int, col: str, value: str,
                     sheet_id: str = SHEET_ID):
        self.svc.values().update(
            spreadsheetId=sheet_id,
            range=f"{tab}!{col}{row_num}",
            valueInputOption="RAW",
            body={"values": [[value]]}
        ).execute()

    def _delete_row(self, tab: str, row_num: int, sheet_id: str = SHEET_ID):
        """Sheet-ийн тухайн мөрийг устгана (1-based)."""
        meta = self.svc.get(spreadsheetId=sheet_id).execute()
        sheet_gid = next(
            s["properties"]["sheetId"]
            for s in meta["sheets"]
            if s["properties"]["title"] == tab
        )
        self.svc.batchUpdate(
            spreadsheetId=sheet_id,
            body={"requests": [{
                "deleteDimension": {
                    "range": {
                        "sheetId": sheet_gid,
                        "dimension": "ROWS",
                        "startIndex": row_num - 1,   # 0-based
                        "endIndex":   row_num         # exclusive
                    }
                }
            }]}
        ).execute()

    def _next_id(self, tab: str, prefix: str) -> str:
        rows = self._get_rows(tab)
        max_n = 0
        pattern = re.compile(rf"^{prefix}-(\d+)$")
        for row in rows[1:]:
            if row:
                m = pattern.match(row[0])
                if m:
                    max_n = max(max_n, int(m.group(1)))

        # Fixed tab-д ч REP ID байж болно → хоёуланг шалгана
        if prefix == "REP":
            fix_rows = self._get_rows(TAB_FIX)
            for row in fix_rows[1:]:
                if row:
                    m = pattern.match(row[0])
                    if m:
                        max_n = max(max_n, int(m.group(1)))

        return f"{prefix}-{(max_n + 1):04d}"

    def _find_row(self, tab: str, col_idx: int, value: str,
                  sheet_id: str = SHEET_ID) -> Optional[int]:
        """Тухайн утгатай мөрийн дугаарыг буцаана (1-based)."""
        rows = self._get_rows(tab, sheet_id)
        for i, row in enumerate(rows):
            if len(row) > col_idx and row[col_idx] == value:
                return i + 1
        return None

    # ── Нийтийн методууд ──────────────────────────────────────────────────────

    def create_shipment(self, branch: str, items: list[dict],
                        reported_by: str, notes: str = "") -> tuple[str, list[dict]]:
        """SHP үүсгэж, зүйл бүрт REP үүсгэнэ."""
        shp_id = self._next_id(TAB_SHP, "SHP")
        now    = _now()

        self._append_row(TAB_SHP, [
            shp_id, branch, reported_by, now,
            "Илгээсэн", "", "", notes
        ])

        created = []
        for it in items:
            rep_id = self._next_id(TAB_REP, "REP")
            self._append_row(TAB_REP, [
                rep_id, shp_id, branch,
                it["item"], str(it["qty"]),
                reported_by, now,
                "Хүлээгдэж байна"
            ])
            created.append({"rep_id": rep_id, "qty": it["qty"], "item": it["item"]})

        return shp_id, created

    def mark_received(self, shp_id: str, received_by: str) -> Optional[dict]:
        """SHP + бүх холбоотой REP → 'Хүлээж авсан'."""
        shp_row = self._find_row(TAB_SHP, S_ID, shp_id)
        if shp_row is None:
            return None

        shp_data = self._get_rows(TAB_SHP)[shp_row - 1]
        now = _now()

        self._update_cell(TAB_SHP, shp_row, "E", "Хүлээж авсан")
        self._update_cell(TAB_SHP, shp_row, "F", received_by)
        self._update_cell(TAB_SHP, shp_row, "G", now)

        rep_rows = self._get_rows(TAB_REP)
        reps_info = []
        for i, row in enumerate(rep_rows[1:], start=2):
            if _safe(row, R_SHP) == shp_id:
                self._update_cell(TAB_REP, i, "H", "Хүлээж авсан")
                reps_info.append({
                    "rep_id": _safe(row, R_ID),
                    "qty":    _safe(row, R_QTY),
                    "item":   _safe(row, R_ITEM)
                })

        return {"branch": _safe(shp_data, S_BRANCH), "reps": reps_info}

    def mark_fixed(self, rep_id: str, fixed_by: str, notes: str = "") -> Optional[dict]:
        """
        REP-ийг Repairs tab-аас устгаж Fixed tab-д нэмнэ.
        SHP дотор бүх REP дуусвал SHP → 'Дууссан'.
        """
        rep_row_num = self._find_row(TAB_REP, R_ID, rep_id)
        if rep_row_num is None:
            return None   # аль хэдийн fixed эсвэл олдсонгүй

        rep_rows   = self._get_rows(TAB_REP)
        rep_data   = rep_rows[rep_row_num - 1]
        shp_id     = _safe(rep_data, R_SHP)
        branch     = _safe(rep_data, R_BRANCH)
        item       = _safe(rep_data, R_ITEM)
        qty        = _safe(rep_data, R_QTY)
        orig_by    = _safe(rep_data, R_BY)
        orig_date  = _safe(rep_data, R_DATE)
        now        = _now()

        # 1. Fixed tab-д нэмнэ
        self._append_row(TAB_FIX, [
            rep_id, shp_id, branch, item, qty,
            orig_by, orig_date,
            fixed_by, now, notes
        ])

        # 2. Repairs tab-аас устгана
        self._delete_row(TAB_REP, rep_row_num)

        # 3. SHP дууссан эсэхийг шалгана
        remaining = self._count_active_reps(shp_id)
        shp_status = "done" if remaining == 0 else "partial"

        if remaining == 0:
            shp_row = self._find_row(TAB_SHP, S_ID, shp_id)
            if shp_row:
                self._update_cell(TAB_SHP, shp_row, "E", "Дууссан")

        return {
            "item":       item,
            "qty":        qty,
            "branch":     branch,
            "shp_id":     shp_id,
            "shp_status": shp_status,
            "remaining":  remaining
        }

    def _count_active_reps(self, shp_id: str) -> int:
        """Repairs tab-д тухайн SHP-ийн үлдсэн REP тоо."""
        rows = self._get_rows(TAB_REP)
        return sum(1 for row in rows[1:] if _safe(row, R_SHP) == shp_id)

    def get_shipment_status(self, shp_id: str) -> Optional[dict]:
        shp_row = self._find_row(TAB_SHP, S_ID, shp_id)
        if shp_row is None:
            return None

        shp_data = self._get_rows(TAB_SHP)[shp_row - 1]
        reps = []

        # Repairs tab (идэвхтэй)
        for row in self._get_rows(TAB_REP)[1:]:
            if _safe(row, R_SHP) == shp_id:
                reps.append({
                    "rep_id":   _safe(row, R_ID),
                    "item":     _safe(row, R_ITEM),
                    "qty":      _safe(row, R_QTY),
                    "status":   _safe(row, R_STATUS),
                    "location": "repair"
                })

        # Fixed tab (дууссан)
        for row in self._get_rows(TAB_FIX)[1:]:
            if _safe(row, F_SHP) == shp_id:
                returned = bool(_safe(row, F_RET_DATE))
                reps.append({
                    "rep_id":   _safe(row, F_ID),
                    "item":     _safe(row, F_ITEM),
                    "qty":      _safe(row, F_QTY),
                    "status":   "Буцаасан" if returned else "Засварласан",
                    "location": "returned" if returned else "fixed"
                })

        return {
            "shp_id":       shp_id,
            "branch":       _safe(shp_data, S_BRANCH),
            "status":       _safe(shp_data, S_STATUS),
            "created_date": _safe(shp_data, S_DATE),
            "reps":         reps
        }

    def get_repair_status(self, rep_id: str) -> Optional[dict]:
        # Эхлээд Repairs tab-аас хайна
        row_num = self._find_row(TAB_REP, R_ID, rep_id)
        if row_num is not None:
            row = self._get_rows(TAB_REP)[row_num - 1]
            return {
                "rep_id":   rep_id,
                "shp_id":   _safe(row, R_SHP),
                "branch":   _safe(row, R_BRANCH),
                "item":     _safe(row, R_ITEM),
                "qty":      _safe(row, R_QTY),
                "status":   _safe(row, R_STATUS),
                "location": "repair",
                "notes":    ""
            }

        # Fixed tab-аас хайна
        row_num = self._find_row(TAB_FIX, F_ID, rep_id)
        if row_num is not None:
            row = self._get_rows(TAB_FIX)[row_num - 1]
            returned = bool(_safe(row, F_RET_DATE))
            return {
                "rep_id":   rep_id,
                "shp_id":   _safe(row, F_SHP),
                "branch":   _safe(row, F_BRANCH),
                "item":     _safe(row, F_ITEM),
                "qty":      _safe(row, F_QTY),
                "status":   "Буцаасан" if returned else "Засварласан",
                "location": "returned" if returned else "fixed",
                "notes":    _safe(row, F_NOTES),
                "ret_by":   _safe(row, F_RET_BY),
                "ret_date": _safe(row, F_RET_DATE)
            }

        return None

    def mark_returned(self, rep_id: str, returned_by: str) -> Optional[dict]:
        """
        Зассан REP-ийг салбар руу буцаасан гэж тэмдэглэнэ.
        Fixed tab дотроос хайж "Буцаасан хүн", "Буцаасан огноо" талбар бөглөнө.
        """
        row_num = self._find_row(TAB_FIX, F_ID, rep_id)
        if row_num is None:
            return None

        row = self._get_rows(TAB_FIX)[row_num - 1]

        # Аль хэдийн буцаасан эсэхийг шалгана
        if _safe(row, F_RET_DATE):
            return {"already_returned": True,
                    "ret_by": _safe(row, F_RET_BY),
                    "ret_date": _safe(row, F_RET_DATE)}

        now = _now()
        self._update_cell(TAB_FIX, row_num, "K", returned_by)   # F_RET_BY
        self._update_cell(TAB_FIX, row_num, "L", now)           # F_RET_DATE

        return {
            "rep_id":   rep_id,
            "shp_id":   _safe(row, F_SHP),
            "branch":   _safe(row, F_BRANCH),
            "item":     _safe(row, F_ITEM),
            "qty":      _safe(row, F_QTY),
            "fix_by":   _safe(row, F_FIX_BY),
            "fix_date": _safe(row, F_FIX_DATE),
            "ret_by":   returned_by,
            "ret_date": now
        }

    # ── Агуулах ──────────────────────────────────────────────────────────────

    def get_aguulakh(self, branch: str, cat: str = "") -> list[dict]:
        """Тухайн салбарын агуулах дахь зүйлс (cat өгвөл тэр ангиллынх)."""
        tab = f"{AGU_PREFIX}{branch}"
        self._ensure_tab(tab, AGU_HEADERS, TOOLLOGO_SHEET_ID)
        rows = self._get_rows(tab, TOOLLOGO_SHEET_ID)
        result = []
        for row in rows[1:]:
            if not row or not _safe(row, A_ITEM) or (cat and _safe(row, A_CAT).strip() != cat):
                continue
            try:
                qty = int(_safe(row, A_QTY) or 0)
            except ValueError:
                qty = 0
            result.append({
                "item":    _safe(row, A_ITEM),
                "qty":     qty,
                "updated": _safe(row, A_UPDATED),
                "notes":   _safe(row, A_NOTES),
                "cat":     _safe(row, A_CAT),
            })
        return result

    def adjust_stock(self, branch: str, item: str, delta: int,
                     notes: str = "", cat: str = "") -> dict:
        """
        Агуулах дахь зүйлийн тоог нэмэх/хасах (cat өгвөл ангиллыг нь тавина).
        delta > 0 — нэмнэ, delta < 0 — хасна.
        Зүйл байхгүй бол шинээр үүсгэнэ.
        """
        tab = f"{AGU_PREFIX}{branch}"
        self._ensure_tab(tab, AGU_HEADERS, TOOLLOGO_SHEET_ID)
        rows = self._get_rows(tab, TOOLLOGO_SHEET_ID)
        now = _now()

        for i, row in enumerate(rows[1:], start=2):
            if _safe(row, A_ITEM).strip().lower() == item.strip().lower():
                try:
                    cur = int(_safe(row, A_QTY) or 0)
                except ValueError:
                    cur = 0
                new_qty = max(0, cur + delta)
                self._update_cell(tab, i, "B", str(new_qty), TOOLLOGO_SHEET_ID)
                self._update_cell(tab, i, "C", now, TOOLLOGO_SHEET_ID)
                if notes:
                    self._update_cell(tab, i, "D", notes, TOOLLOGO_SHEET_ID)
                if cat:
                    self._update_cell(tab, i, "E", cat, TOOLLOGO_SHEET_ID)
                return {"item": item, "old_qty": cur, "new_qty": new_qty, "created": False}

        # Шинэ зүйл
        new_qty = max(0, delta)
        self._append_row(tab, [item, str(new_qty), now, notes, cat], TOOLLOGO_SHEET_ID)
        return {"item": item, "old_qty": 0, "new_qty": new_qty, "created": True}

    def add_stock_new(self, branch: str, items: list, notes: str = "") -> list:
        """Олон шинэ зүйлийг нэг дор нэмнэ: items = [(нэр, тоо, ангилал)]. Аль хэдийн байгааг алгасна."""
        tab = f"{AGU_PREFIX}{branch}"
        self._ensure_tab(tab, AGU_HEADERS, TOOLLOGO_SHEET_ID)
        have = {_safe(r, A_ITEM).strip().lower() for r in self._get_rows(tab, TOOLLOGO_SHEET_ID)[1:]}
        now, rows = _now(), []
        for name, qty, cat in items:
            if name.strip() and name.strip().lower() not in have:
                have.add(name.strip().lower())
                rows.append([name.strip(), str(max(0, qty)), now, notes, cat if cat in AGU_CATS else "Бусад"])
        if rows:
            self._append_rows(tab, rows, TOOLLOGO_SHEET_ID)
        return [r[0] for r in rows]

    def record_swap(self, branch: str, item: str, qty: int,
                    reason: str, recorded_by: str) -> dict:
        """
        Зүйл солисон бүртгэл хийнэ — Солилт tab-д лог + Агуулахаас хасна.
        """
        adj = self.adjust_stock(branch, item, -qty)
        today = datetime.now().strftime("%Y-%m-%d")
        self._ensure_tab(TAB_SWAP, SWAP_HEADERS, REPORT_SHEET_ID)
        self._append_row(TAB_SWAP, [
            today, branch, item, str(qty), reason, recorded_by
        ], REPORT_SHEET_ID)
        return {
            "date":    today,
            "branch":  branch,
            "item":    item,
            "qty":     qty,
            "reason":  reason,
            "remaining": adj["new_qty"]
        }

    # ── Ирц: админ ажилчдыг нэрээр нь бүртгэнэ, цаг нь Ажилчид табын тогтмол цаг ──────

    def _month_tab(self, fmt: str, headers: list, sheet_id: str, month: str = "") -> str:
        tab = fmt.format(month or _now()[:7])
        self._ensure_tab(tab, headers, sheet_id)
        return tab

    def get_staff(self, branch: str = "", with_left: bool = False) -> list[dict]:
        """Идэвхтэй ажилчид (branch өгвөл тэр салбарынх); with_left → гарсныг ч ("left": True)."""
        self._ensure_tab(STAFF_TAB, STAFF_HEADERS, IRTS_SHEET_ID)
        out = []
        for r in self._get_rows(STAFF_TAB, IRTS_SHEET_ID)[1:]:
            r = [str(x).strip() for x in r] + [""] * 9
            if not r[0] or (r[8] == "0" and not with_left) or (branch and r[1].lower() != branch.lower()):
                continue
            num = lambda v: float(v.replace(",", "")) if re.fullmatch(r"[\d.,]+", v) else 0
            out.append({"name": r[0], "branch": r[1].lower(), "role": r[2], "day": num(r[3]), "night": num(r[4]),
                        "rate": num(r[5]), "bank": r[6], "acct": r[7], "left": r[8] == "0"})
        return out

    def add_staff(self, branch: str, name: str, role: str, day: float, night: float, rate: float = 0) -> str:
        """Ажилчид табд нэмнэ → "added" | "back" (гарсан хүнийг буцааж идэвхжүүлсэн) | "exists"."""
        branch = branch.lower()
        if not rate:   # салбарын ихэнх хүний цагийн үнэлгээ
            rates = [p["rate"] for p in self.get_staff(branch) if p["rate"]]
            rate = max(set(rates), key=rates.count) if rates else 7000
        vals = [branch, role, _fmt(day) if day else "", _fmt(night) if night else "", _fmt(rate)]
        for n, r in enumerate(self._get_rows(STAFF_TAB, IRTS_SHEET_ID)[1:], start=2):
            if _safe(r, 0).strip() == name and _safe(r, 1).strip().lower() == branch:
                if _safe(r, 8).strip() != "0":
                    return "exists"
                for col, v in zip("BCDEF", vals):
                    self._update_cell(STAFF_TAB, n, col, v, IRTS_SHEET_ID)
                self._update_cell(STAFF_TAB, n, "I", "1", IRTS_SHEET_ID)
                return "back"
        self._append_row(STAFF_TAB, [name] + vals + ["", "", "1"], IRTS_SHEET_ID)
        return "added"

    def staff_leave(self, branch: str, names: list) -> list:
        """Гарсан: Идэвхтэй = 0 (мөр, данс хадгалагдана)."""
        out = []
        for n, r in enumerate(self._get_rows(STAFF_TAB, IRTS_SHEET_ID)[1:], start=2):
            if (_safe(r, 0).strip() in names and _safe(r, 1).strip().lower() == branch.lower()
                    and _safe(r, 8).strip() != "0"):
                self._update_cell(STAFF_TAB, n, "I", "0", IRTS_SHEET_ID)
                out.append(_safe(r, 0).strip())
        return out

    def irts_extra(self, people: list, hours: float, where: str, by: str) -> list:
        """Нэмэлт цаг: хүний өөрийн салбарт "Нэмэлт" мөр (өөрийн цагийн үнэлгээгээр), хаана хийснийг Тайлбарт."""
        tab = self._month_tab(IRTS_TAB, IRTS_HEADERS, IRTS_SHEET_ID)
        for p in people:
            self._append_row(tab, [_now()[:10], p["name"], p["branch"], "Нэмэлт", _fmt(hours), _fmt(p["rate"]), by, where],
                             IRTS_SHEET_ID)
        return [p["name"] for p in people]

    def irts_add(self, branch: str, picks: list, by: str) -> dict:
        """picks = [(staff dict, "Өдөр"|"Орой")]. Өнөөдөр давхар бүртгэхгүй.
        staff dict-д "custom": (цаг, бичсэн текст) байвал тогтмол цагийн оронд; аль хэдийн бүртгэсэн бол цагийг нь засна.
        Шөнө 00-07 цагт бүртгэсэн Орой = өмнөх өдрийн орой (v3.slot-той адил → v3 бодит цаг зөв мөрийг сольно)."""
        now = datetime.strptime(_now()[:16], "%Y-%m-%d %H:%M")
        tabs, added, changed, skipped = {}, [], [], []
        for p, shift in picks:
            today = (now - timedelta(days=1) if shift == "Орой" and now.hour < 7 else now).strftime("%Y-%m-%d")
            if today[:7] not in tabs:
                t = self._month_tab(IRTS_TAB, IRTS_HEADERS, IRTS_SHEET_ID, today[:7])
                tabs[today[:7]] = (t, {(_safe(r, 0), _safe(r, 1), _safe(r, 2).lower(), _safe(r, 3)): (n, r)
                                       for n, r in enumerate(self._get_rows(t, IRTS_SHEET_ID)[1:], start=2)})
            tab, seen = tabs[today[:7]]
            b = p.get("branch") or branch   # ажилтны өөрийн салбараар (4-ps сувгаас 4-муисын үйлчлэгч)
            fixed = p["night"] if shift == "Орой" else p["day"]
            hours, raw = p.get("custom") or (fixed, "")
            note = f"өөр цаг: {raw} (тогтмол {_fmt(fixed)}ц)" if raw else ""
            n, r = seen.get((today, p["name"], b.lower(), shift), (0, []))
            if n and raw and _num(_safe(r, 4)) != hours and not _safe(r, 7).startswith("v3:"):   # v3 = бодит цаг, хөндөхгүй
                for col, val in (("E", _fmt(hours)), ("G", by), ("H", note)):
                    self._update_cell(tab, n, col, val, IRTS_SHEET_ID)
                changed.append(f"{p['name']} ({shift}, {_safe(r, 4)}ц → {_fmt(hours)}ц)"); continue
            if n:
                skipped.append(p["name"]); continue
            self._append_row(tab, [today, p["name"], b, shift, _fmt(hours), _fmt(p["rate"]), by] + ([note] if note else []),
                             IRTS_SHEET_ID)
            added.append((p.get("role", ""), f"{p['name']} ({shift}, {_fmt(hours)}ц)" + (f" 🕒 {raw}" if raw and raw != _fmt(hours) else " 🕒" if raw else "")))
        return {"added": added, "changed": changed, "skipped": skipped}

    def irts_done(self, date: str, shift: str) -> set:
        """Тэр өдөр тэр ээлжид Ирц бүртгэгдсэн салбарууд."""
        # ponytail: ажилтны салбараар (4-ps сувгаас бүртгэсэн 4-муисын үйлчлэгч → 4-муис)
        tab = self._month_tab(IRTS_TAB, IRTS_HEADERS, IRTS_SHEET_ID, date[:7])
        return {_safe(r, 2).lower() for r in self._get_rows(tab, IRTS_SHEET_ID)[1:]
                if _safe(r, 0) == date and _safe(r, 3) == shift}

    def irts_shift(self, name: str, branch: str, date: str, shift: str, hours: float, shift_id: str) -> str:
        """v3-ийн хаагдсан ээлжийн БОДИТ цаг → "added" | "exists" (энэ ээлж бичигдсэн) | "replaced" (/irts-ийн тогтмол цагийг бодитоор сольсон) | "no_staff"."""
        p = next((p for p in self.get_staff(branch) if p["name"].lower() == name.lower()), None)
        if not p:
            return "no_staff"
        tab, note = self._month_tab(IRTS_TAB, IRTS_HEADERS, IRTS_SHEET_ID, date[:7]), f"v3:{shift_id}"
        mine = {i: _safe(r, 7) for i, r in enumerate(self._get_rows(tab, IRTS_SHEET_ID)[1:], start=2)
                if (_safe(r, 0), _safe(r, 1), _safe(r, 2).lower(), _safe(r, 3)) == (date, p["name"], p["branch"], shift)}
        if note in mine.values():
            return "exists"
        hours = round_hours(hours)
        manual = next((i for i, x in mine.items() if not x.startswith("v3:")), None)
        if manual:   # /irts-ээр тогтмол цагаар бичсэн → v3-ийн бодит цагаар солино (давхар тооцохгүй)
            for col, val in (("E", _fmt(hours)), ("G", "v3"), ("H", note)):
                self._update_cell(tab, manual, col, val, IRTS_SHEET_ID)
            return "replaced"
        self._append_row(tab, [date, p["name"], p["branch"], shift, _fmt(hours), _fmt(p["rate"]), "v3", note],
                         IRTS_SHEET_ID)
        return "added"

    def tootsoo(self, month: str, d0: int, d1: int) -> dict:
        """'2026-12', d0..d1 өдөр (d1 сарын эцсээс хэтэрвэл эцэс) → салбар бүрт таб (Excel-ийн хэлбэрээр). {таб: totals}"""
        y, m = map(int, month.split("-"))
        d1 = min(d1, calendar.monthrange(y, m)[1])
        tab = self._month_tab(IRTS_TAB, IRTS_HEADERS, IRTS_SHEET_ID, month)
        rows = [r for r in self._get_rows(tab, IRTS_SHEET_ID)[1:]
                if _safe(r, 0)[:7] == month and d0 <= int(_safe(r, 0)[8:10] or 0) <= d1]
        res = {}
        # ponytail: meta-г нэг л удаа уншина (Sheets 60 уншилт/мин хязгаар)
        ids = {x["properties"]["title"]: x["properties"]["sheetId"]
               for x in self.svc.get(spreadsheetId=IRTS_SHEET_ID).execute()["sheets"]}
        for br, (grid, totals, blocks) in build_tootsoo(self.get_staff(with_left=True), rows, m, d0, d1).items():
            name = TOOTSOO_TAB.format(br, month, f"{d0}-{d1}")
            if name not in ids:
                rep = self.svc.batchUpdate(spreadsheetId=IRTS_SHEET_ID, body={"requests": [
                    {"addSheet": {"properties": {"title": name}}}]}).execute()
                ids[name] = rep["replies"][0]["addSheet"]["properties"]["sheetId"]
            self.svc.values().clear(spreadsheetId=IRTS_SHEET_ID, range=f"'{name}'!A:ZZ").execute()
            self.svc.values().update(spreadsheetId=IRTS_SHEET_ID, range=f"'{name}'!A1",
                                     valueInputOption="USER_ENTERED", body={"values": grid}).execute()
            self._style_tootsoo(ids[name], blocks, d1 - d0 + 1)
            res[name] = totals
        return res

    def _style_tootsoo(self, sid: int, blocks: list, ndays: int):
        """Зураг шиг: хүн бүр тусдаа цэнхэр хүснэгт, толгой/нийт мөр тод, үнэлгээ/цалин ₮."""
        LIGHT, DARK = (0.79, 0.85, 0.97), (0.43, 0.62, 0.92)

        def cell(r0, r1, c0, c1, fmt, fields):
            return {"repeatCell": {"range": {"sheetId": sid, "startRowIndex": r0, "endRowIndex": r1,
                                             "startColumnIndex": c0, "endColumnIndex": c1},
                                   "cell": {"userEnteredFormat": fmt}, "fields": fields}}
        bg = lambda c: {"backgroundColorStyle": {"rgbColor": dict(zip(("red", "green", "blue"), c))}}
        bold = {"textFormat": {"bold": True}}
        reqs = [cell(0, 1000, 0, 40, {}, "userEnteredFormat")]       # хуучин хэлбэрийг арилгана
        maxc = 0
        for kind, r, c in blocks:
            if kind == "role":
                reqs.append(cell(r, r + 1, 0, 1, {"textFormat": {"bold": True, "fontSize": 12}}, "userEnteredFormat"))
                continue
            maxc = max(maxc, c + 4)
            foot = r + 2 + ndays
            reqs += [
                cell(r, r + 1, c + 1, c + 3, {**bg(LIGHT), **bold, "horizontalAlignment": "CENTER"}, "userEnteredFormat"),
                cell(r + 1, r + 2, c, c + 3, {**bg(DARK), **bold}, "userEnteredFormat"),
                cell(r + 1, r + 2, c, c + 1, {**bg(DARK), "textFormat": {"bold": True, "italic": True}}, "userEnteredFormat"),
                cell(r + 2, foot, c, c + 3, bg(LIGHT), "userEnteredFormat"),
                cell(foot, foot + 1, c, c + 3, {**bg(DARK), **bold}, "userEnteredFormat"),
                cell(r + 2, foot + 1, c + 1, c + 2,
                     {"numberFormat": {"type": "CURRENCY", "pattern": "₮#,##0"}}, "userEnteredFormat.numberFormat"),
            ]
        for k in range(3, maxc, 4):   # хүснэгт хоорондын нарийн зай
            reqs.append({"updateDimensionProperties": {
                "range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": k, "endIndex": k + 1},
                "properties": {"pixelSize": 24}, "fields": "pixelSize"}})
        self.svc.batchUpdate(spreadsheetId=IRTS_SHEET_ID, body={"requests": reqs}).execute()

    def haalt_month(self, branch: str, month: str = "") -> str:
        """Тооцоо-{салбар}-аас сарын тооцооны таб (①②③, өдөр/орой тусдаа) үүсгэнэ/шинэчилнэ. Табын нэрийг буцаана."""
        month = month or _now()[:7]
        y, m = map(int, month.split("-"))
        rows = self._get_rows(f"{TOO_PREFIX}{branch}", REPORT_SHEET_ID)
        grid, blocks, s0 = build_haalt_grid(branch, parse_haalt(rows, y, m), y, m)
        name = HAALT_VIEW_TAB.format(branch, month)
        ids = {x["properties"]["title"]: x["properties"]["sheetId"]
               for x in self.svc.get(spreadsheetId=REPORT_SHEET_ID).execute()["sheets"]}
        if name not in ids:
            rep = self.svc.batchUpdate(spreadsheetId=REPORT_SHEET_ID, body={"requests": [
                {"addSheet": {"properties": {"title": name}}}]}).execute()
            ids[name] = rep["replies"][0]["addSheet"]["properties"]["sheetId"]
        self.svc.values().clear(spreadsheetId=REPORT_SHEET_ID, range=f"'{name}'!A:Z").execute()
        self.svc.values().update(spreadsheetId=REPORT_SHEET_ID, range=f"'{name}'!A1",
                                 valueInputOption="USER_ENTERED", body={"values": grid}).execute()
        self._style_haalt(ids[name], blocks, s0, y, m)
        return name

    def _style_haalt(self, sid: int, blocks: list, s0: int, y: int, m: int):
        """① ногоон, ② цэнхэр, ③ ягаан, амралтын өдөр бараан, нийт мөр саарал, ₮ формат."""
        G1, G1D, G2, G2D, G3, GR, FT = ((0.85, 0.93, 0.83), (0.76, 0.87, 0.73), (0.81, 0.89, 0.97), (0.71, 0.81, 0.92),
                                        (0.85, 0.82, 0.93), (0.93, 0.93, 0.93), (0.75, 0.75, 0.75))

        def cell(r0, r1, c0, c1, fmt):
            return {"repeatCell": {"range": {"sheetId": sid, "startRowIndex": r0, "endRowIndex": r1,
                                             "startColumnIndex": c0, "endColumnIndex": c1},
                                   "cell": {"userEnteredFormat": fmt}, "fields": "userEnteredFormat"}}

        def merge(r, c0, c1):
            return {"mergeCells": {"range": {"sheetId": sid, "startRowIndex": r, "endRowIndex": r + 1,
                                             "startColumnIndex": c0, "endColumnIndex": c1}, "mergeType": "MERGE_ALL"}}
        bg = lambda c: {"backgroundColorStyle": {"rgbColor": dict(zip(("red", "green", "blue"), c))}}
        money = {"numberFormat": {"type": "CURRENCY", "pattern": "₮#,##0"}}
        B, C, W = {"textFormat": {"bold": True}}, {"horizontalAlignment": "CENTER"}, {"wrapStrategy": "WRAP",
                                                                                    "verticalAlignment": "MIDDLE"}
        reqs = [{"unmergeCells": {"range": {"sheetId": sid}}}, cell(0, 300, 0, 26, {})]
        for r0, nd in blocks:
            f = r0 + 2 + nd
            reqs += [merge(r0, 0, 2), merge(r0, 2, 9), merge(r0, 9, 14), merge(r0, 14, 16),
                     cell(r0, r0 + 2, 0, 2, {**bg(GR), **B, **C, **W}), cell(r0, r0 + 2, 2, 9, {**bg(G1), **B, **C, **W}),
                     cell(r0, r0 + 2, 9, 14, {**bg(G2), **B, **C, **W}), cell(r0, r0 + 2, 14, 16, {**bg(G3), **B, **C, **W}),
                     cell(r0, r0 + 2, 16, 17, {**bg(GR), **B, **C, **W})]
            for d in range(1, nd + 1):
                we, r = calendar.weekday(y, m, d) >= 5, r0 + 1 + d
                reqs += [cell(r, r + 1, 0, 2, {**bg(FT if we else GR), "textFormat": {"italic": True}}),
                         cell(r, r + 1, 2, 8, {**bg(G1D if we else G1), **money}),
                         cell(r, r + 1, 8, 9, {**bg(G1D if we else G1), **B, **C}),
                         cell(r, r + 1, 9, 14, {**bg(G2D if we else G2), **money}),
                         cell(r, r + 1, 14, 15, {**bg(G3), **money, **B}),
                         cell(r, r + 1, 15, 16, {**bg(GR), **money, "textFormat": {"italic": True}}),
                         cell(r, r + 1, 16, 17, {"textFormat": {"fontSize": 8}})]
            reqs += [cell(f, f + 1, 0, 16, {**bg(FT), **money, **B}), cell(f, f + 1, 8, 9, {**bg(FT), **B, **C}),
                     {"updateDimensionProperties": {"range": {"sheetId": sid, "dimension": "ROWS", "startIndex": r0,
                                                              "endIndex": r0 + 2},
                                                    "properties": {"pixelSize": 40}, "fields": "pixelSize"}}]
        reqs += [cell(s0, s0 + 1, 0, 8, {"textFormat": {"bold": True, "fontSize": 12}}),
                 cell(s0 + 1, s0 + 2, 2, 15, {**bg(G3), **B, **C, **W}),
                 cell(s0 + 2, s0 + 3, 2, 15, {**bg(G3), **money, "textFormat": {"bold": True, "fontSize": 12}}),
                 cell(s0 + 2, s0 + 3, 8, 9, {**bg(G3), **B, **C}),
                 {"updateDimensionProperties": {"range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": 0,
                                                          "endIndex": 16},
                                                "properties": {"pixelSize": 100}, "fields": "pixelSize"}},
                 {"updateDimensionProperties": {"range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": 8,
                                                          "endIndex": 9},
                                                "properties": {"pixelSize": 140}, "fields": "pixelSize"}},
                 {"updateDimensionProperties": {"range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": 16,
                                                          "endIndex": 17},
                                                "properties": {"pixelSize": 360}, "fields": "pixelSize"}},
                 {"updateSheetProperties": {"properties": {"sheetId": sid, "gridProperties": {"frozenColumnCount": 2}},
                                            "fields": "gridProperties.frozenColumnCount"}}]
        self.svc.batchUpdate(spreadsheetId=REPORT_SHEET_ID, body={"requests": reqs}).execute()

    # ── Тооллого ──────────────────────────────────────────────────────────────

    def toollogo(self, branch: str, counts: dict, who: str) -> list[dict]:
        """counts = {зүйл: тоолсон тоо}. Агуулахыг тоолсон тоогоор тавьж, зөрүүг бүртгэнэ."""
        cur = {it["item"]: it["qty"] for it in self.get_aguulakh(branch)}
        tab = self._month_tab(COUNT_TAB, COUNT_HEADERS, TOOLLOGO_SHEET_ID)
        now, res = _now(), []
        for item, n in counts.items():
            was = cur.get(item, 0)
            if n != was:
                self.adjust_stock(branch, item, n - was, f"тооллого {now[:10]}")
            self._append_row(tab, [now, branch, item, str(was), str(n), str(n - was), who],
                             TOOLLOGO_SHEET_ID)
            res.append({"item": item, "was": was, "now": n, "diff": n - was})
        return res

    # ── Checklist ─────────────────────────────────────────────────────────────

    def get_checklist(self, branch: str) -> list[str]:
        self._ensure_tab(TAB_CHECK, CHECK_HEADERS, TOOLLOGO_SHEET_ID)
        return [_safe(r, 0).strip() for r in self._get_rows(TAB_CHECK, TOOLLOGO_SHEET_ID)[1:]
                if _safe(r, 0).strip() and _safe(r, 1).strip().lower() in ("", branch.lower())]

    def add_checklist(self, branch: str, who: str, done: list, missed: list):
        tab = self._month_tab(CHECK_LOG_TAB, CHECK_LOG_HEADERS, TOOLLOGO_SHEET_ID)
        self._append_row(tab, [_now(), branch, who, ", ".join(done), ", ".join(missed)],
                         TOOLLOGO_SHEET_ID)

    # ── Акт ──────────────────────────────────────────────────────────────────

    def next_act_id(self) -> str:
        # ponytail: хоёр акт яг зэрэг ирвэл ID давхцаж болно — ачаалал ихсэвэл lock нэм
        return self._next_id(TAB_ACT, "ACT")

    def add_act(self, act_id: str, date: str, f: dict, items: list[dict], link: str):
        rows = [[act_id, date, f["src"], f["dst"], f["giver"], f["receiver"],
                 it["item"], str(it["qty"]), it["serial"], f["notes"], link]
                for it in items]
        self.svc.values().append(
            spreadsheetId=SHEET_ID,
            range=f"{TAB_ACT}!A:A",
            valueInputOption="RAW",
            insertDataOption="INSERT_ROWS",
            body={"values": rows}
        ).execute()

    def get_acts(self, q: str = "") -> list[dict]:
        """Акт мөрүүд (шинэ нь эхэндээ). q — аль ч баганад агуулагдах текст."""
        q = q.strip().lower()
        rows = self._get_rows(TAB_ACT)[1:]
        hit = [r for r in rows if r and (not q or q in " ".join(r).lower())]
        return [dict(zip(ACT_HEADERS, r + [""] * len(ACT_HEADERS))) for r in reversed(hit)][:200]

    # ── Тайлан / Ажлууд ───────────────────────────────────────────────────────

    def add_log(self, text: str, date: str = "", tag: str = "", who: str = "", team: str = ""):
        """date='2026-11-13' → өнгөрсөн өдөрт нөхөж бичнэ (цаг хоосон). tag хоосон бол уншихдаа автомат."""
        now = datetime.now()
        row = [date, ""] if date else [now.strftime("%Y-%m-%d"), now.strftime("%H:%M")]
        self._append_row(TAB_LOG, row + [text, tag, "", who, team])

    def import_claude_log(self, date: str) -> int:
        """CLAUDE_LOG_SHEET_ID (Sheet1: Огноо, Төсөл, Хийсэн ажил, Үр дүн, Эх сурвалж)-ийн тухайн өдрийн мөрүүдийг
        Тайлан таб руу (вэбийн тайлантай адил) нэмнэ. Тайланд ижил өдөр ижил текст байвал алгасна. Нэмсэн тоог буцаана."""
        if not CLAUDE_LOG_SHEET_ID:
            return 0
        have = {(_safe(r, 0), _safe(r, 2)) for r in self._get_rows(TAB_LOG)[1:]}
        rows = []
        for r in self._get_rows("Sheet1", CLAUDE_LOG_SHEET_ID)[1:]:
            proj, work, res = _safe(r, 1), _safe(r, 2), _safe(r, 3)
            if _safe(r, 0)[:10] != date or not work:
                continue
            text = (f"{proj}: " if proj else "") + work + (f" — {res}" if res else "")
            if (date, text) in have:
                continue
            have.add((date, text))
            tag = next((t for t in TAGS if t.lower() == proj.lower()), "")   # хоосон → уншихдаа автомат
            rows.append([date, "", text, tag, "", ADMIN, ""])
        if rows:
            self._append_rows(TAB_LOG, rows)
        return len(rows)

    def get_log(self, start: str, end: str, tag: str = "") -> list[dict]:
        """start..end (YYYY-MM-DD, хоёулаа орно) хоорондох бичлэгүүд. tag өгвөл шүүнэ."""
        out = []
        for n, r in enumerate(self._get_rows(TAB_LOG)[1:], start=2):   # n = sheet-ийн мөрийн дугаар
            d, text = _safe(r, 0), _safe(r, 2)
            t = _safe(r, 3) or auto_tag(text)
            t = "" if t == "-" else t   # "-" = гараар tag-гүй болгосон
            if start <= d <= end and (not tag or t.lower() == tag.lower()):
                out.append({"row": n, "date": d, "time": _safe(r, 1), "text": text, "tag": t, "parent": _safe(r, 4),
                            "who": _safe(r, 5) or ADMIN, "team": _safe(r, 6)})
        return out

    def set_log_tag(self, row: int, text: str, tag: str, me: Optional[str] = None):
        """Бичлэгийн tag-ийг солино. text-ээр мөрийг давхар шалгана (мөр шилжсэн бол буруу мөрөнд бичихгүй).
        tag='' → автомат, '-' → tag-гүй."""
        # ponytail: мөрийн дугаараар хаяглана — Тайлан табаас мөр устгавал хуучин дугаар буруудна, text шалгалт хамгаална
        self._set_log_cell(row, text, "D", tag, me)

    def set_log_parent(self, row: int, text: str, parent: str, me: Optional[str] = None):
        """Бичлэгийг нэг өдрийн өөр бичлэгийн доор оруулна. parent = эх бичлэгийн текст ('' → салгана)."""
        self._set_log_cell(row, text, "E", parent, me)

    def _set_log_cell(self, row: int, text: str, col: str, value: str, me: Optional[str] = None):
        """me өгвөл: зөвхөн өөрийн эсвэл багийн бичлэгийг өөрчилнө."""
        rows = self._get_rows(TAB_LOG)
        r = rows[row - 1] if 2 <= row <= len(rows) else []
        if _safe(r, 2) != text or (me is not None and _safe(r, 6) != "1" and (_safe(r, 5) or ADMIN) != me):
            raise ValueError("Бичлэг олдсонгүй — хуудсаа шинэчилнэ үү")
        self._update_cell(TAB_LOG, row, col, value)

    def add_task(self, text: str, parent: str = "", tag: str = "", urgent: str = "", due: str = "",
                 owner: str = "", team: str = "") -> str:
        """parent өгвөл sub ажил — parent нь байгаа main ажил байх ёстой."""
        _check_date(due)
        if parent and not any(t["id"] == parent and not t["parent"] for t in self.get_tasks()):
            raise ValueError("Main ажил олдсонгүй")
        tid = self._next_id(TAB_TASK, "T")
        self._append_row(TAB_TASK, [tid, text, "Хийх", _now(), "", "", parent, "", tag, urgent and "1", due, owner, team])
        return tid

    def get_tasks(self) -> list[dict]:
        """tag: гараар тавьсан → текстээс автомат → main-аасаа өвлөнө ("-" = tag-гүй).
        owner/team: sub нь main-аасаа өвлөнө; эзэнгүй хуучин мөр → ADMIN."""
        keys = ["id", "text", "status", "created", "done", "note", "parent", "photos", "tag", "urgent", "due", "owner", "team"]
        tasks = [dict(zip(keys, [_safe(r, i) for i in range(13)]))
                 for r in self._get_rows(TAB_TASK)[1:] if _safe(r, 0)]
        own = {t["id"]: t["tag"] or auto_tag(t["text"]) for t in tasks}
        for t in tasks:
            tag = own[t["id"]] or own.get(t["parent"], "")
            t["tag"] = "" if tag == "-" else tag
        byid = {t["id"]: t for t in tasks}
        for t in tasks:
            src = byid.get(t["parent"], t)
            t["owner"], t["team"] = src["owner"] or ADMIN, src["team"]
        return tasks

    def task_for(self, tid: str, me: str) -> dict:
        """me харж чадах ажлыг буцаана, эс бөгөөс ValueError (бусдын хувийн ажлыг "олдсонгүй" гэнэ)."""
        t = next((t for t in self.get_tasks() if t["id"] == tid), None)
        if t is None or not can_see(t, me):
            raise ValueError("Ажил олдсонгүй")
        return t

    def set_task(self, tid: str, field: str, value: str):
        """field: tag ('' → автомат, '-' → tag-гүй) | urgent ('1'/'') | due (YYYY-MM-DD / '') | team ('1'/'')."""
        col = {"tag": "I", "urgent": "J", "due": "K", "team": "M"}[field]
        if field == "due":
            _check_date(value)
        row = self._find_row(TAB_TASK, 0, tid)
        if row is None:
            raise ValueError("Ажил олдсонгүй")
        self._update_cell(TAB_TASK, row, col, value)

    def add_task_photos(self, tid: str, names: list[str]):
        row = self._find_row(TAB_TASK, 0, tid)
        if row is None:
            raise ValueError("Ажил олдсонгүй")
        old = _safe(self._get_rows(TAB_TASK)[row - 1], 7)
        self._update_cell(TAB_TASK, row, "H", ",".join(filter(None, [old, *names])))

    def move_task(self, tid: str, parent: str):
        """Ажлыг өөр main-ийн sub болгоно (parent='' → дахин main). Ганц түвшин:
        sub-тай main-ийг зөөвөл 2 main нэгтгэгдэнэ — түүний sub-ууд шинэ main-ий доор шилжинэ."""
        tasks = {t["id"]: t for t in self.get_tasks()}
        if tid not in tasks:
            raise ValueError("Ажил олдсонгүй")
        if parent:
            if parent == tid or parent not in tasks or tasks[parent]["parent"]:
                raise ValueError("Main ажил олдсонгүй")
            for t in tasks.values():
                if t["parent"] == tid:
                    self._update_cell(TAB_TASK, self._find_row(TAB_TASK, 0, t["id"]), "G", parent)
        self._update_cell(TAB_TASK, self._find_row(TAB_TASK, 0, tid), "G", parent)

    def add_task_note(self, tid: str, text: str, who: str = ""):
        if self._find_row(TAB_TASK, 0, tid) is None:
            raise ValueError("Ажил олдсонгүй")
        now = datetime.now()
        self._append_row(TAB_NOTE, [tid, now.strftime("%Y-%m-%d"), now.strftime("%H:%M"), text, who])

    def get_task_notes(self, tid: str) -> list[dict]:
        return [{"date": _safe(r, 1), "time": _safe(r, 2), "text": _safe(r, 3), "who": _safe(r, 4) or ADMIN}
                for r in self._get_rows(TAB_NOTE)[1:] if _safe(r, 0) == tid]

    def finish_task(self, tid: str, note: str, who: str = "", cancel: bool = False) -> Optional[str]:
        """Ажлыг дуусгаж (cancel=True бол болиулж), тайланд бичнэ ("Main › Sub" хэлбэрээр). Ажлын текстийг буцаана."""
        tasks = {t["id"]: t for t in self.get_tasks()}
        row = self._find_row(TAB_TASK, 0, tid)
        if row is None or tid not in tasks:
            return None
        t = tasks[tid]
        self._update_row(TAB_TASK, row, [tid, t["text"], CLOSED[cancel], t["created"], _now(), note, t["parent"]])
        main = tasks.get(t["parent"])
        name = f"{main['text']} › {t['text']}" if main else t["text"]
        self.add_log(f"{'Болисон' if cancel else 'Дууссан'}: {name}" + (f" — {note}" if note else ""), tag=t["tag"], who=who, team=t["team"])
        return t["text"]

    # ── Тооцоо / Хаалт ─────────────────────────────────────────────────────────

    def _ensure_sheet_exists(self, tab: str, sheet_id: str = SHEET_ID):
        """Tab байхгүй бол зөвхөн үүсгэнэ (толгой бичихгүй)."""
        meta = self.svc.get(spreadsheetId=sheet_id).execute()
        existing = {s["properties"]["title"] for s in meta["sheets"]}
        if tab not in existing:
            self.svc.batchUpdate(
                spreadsheetId=sheet_id,
                body={"requests": [{"addSheet": {"properties": {"title": tab}}}]}
            ).execute()

    def _seed_month(self, tab: str, dt: datetime):
        """Ээлж бүрийн блокоор: гарчиг, толгой, тухайн сарын өдрүүд (1..30/31)."""
        ndays = calendar.monthrange(dt.year, dt.month)[1]
        values = []
        for sh in SHIFTS:
            values.append([sh])                                  # блокийн гарчиг
            values.append(TOO_HEADERS + [""] + TOO_REPORT_HEADERS)   # толгой (J = ээлжийн тэмдэг)
            values += [[f"{dt.year}.{dt.month}.{d}"] for d in range(1, ndays + 1)]
        self.svc.values().append(
            spreadsheetId=REPORT_SHEET_ID,
            range=f"{tab}!A:A",
            valueInputOption="RAW",
            insertDataOption="INSERT_ROWS",
            body={"values": values}
        ).execute()

    def _update_row(self, tab: str, row_num: int, values: list, sheet_id: str = SHEET_ID):
        end_col = chr(ord("A") + len(values) - 1)   # ponytail: <=26 багана
        self.svc.values().update(
            spreadsheetId=sheet_id,
            range=f"{tab}!A{row_num}:{end_col}{row_num}",
            valueInputOption="RAW",
            body={"values": [values]}
        ).execute()

    def set_haalt_report(self, branch: str, shift: str, date_str: str, admin: int, direct: dict | None = None) -> bool:
        """Haalt-ын мөрийн K..R-д системийн дүн: K админаар, N..R шууд дансанд (v3; qr/pos/tqr/tpos/member)."""
        tab = f"{TOO_PREFIX}{branch}"
        rows = self._get_rows(tab, REPORT_SHEET_ID)
        n = self._find_haalt_row(rows, shift, date_str)
        if not n:
            return False
        if any(_num(_safe(rows[i - 1], 10)) == admin != 0 for i in self._haalt_rows(rows, shift, date_str) if i != n):
            return True   # нэг ээлжийг 2 хүн хувааж хаасан: системийн дүн нөгөө мөрөнд нь бий, давхар нийлэхгүй
        d = direct or {}
        data = [{"range": f"'{tab}'!K{n}:R{n}", "values": [[admin, "", ""] + [d.get(k, "") for k, _ in _DIRECT]]}]
        data += [{"range": f"'{tab}'!K{i}:S{i}", "values": [TOO_REPORT_HEADERS]}   # толгой
                 for i, r in enumerate(rows, start=1) if r and r[0] == "Огноо" and _safe(r, 18) != TOO_REPORT_HEADERS[8]]
        self.svc.values().batchUpdate(spreadsheetId=REPORT_SHEET_ID,
                                      body={"valueInputOption": "RAW", "data": data}).execute()
        return True

    def set_haalt_reports(self, branch: str, items: list) -> list:
        """Олон ээлжийн системийн дүнг нэг уншилт + нэг бичилтээр. items=[(shift, date_str, admin, direct)].
        Буцаах: haalt мөр олдоогүй (shift, date_str)-ууд."""
        tab = f"{TOO_PREFIX}{branch}"
        rows, data, missing = self._get_rows(tab, REPORT_SHEET_ID), [], []
        for shift, ds, admin, d in items:
            n = self._find_haalt_row(rows, shift, ds)
            if not n:
                missing.append((shift, ds)); continue
            data.append({"range": f"'{tab}'!K{n}:R{n}", "values": [[admin, "", ""] + [d.get(k, "") for k, _ in _DIRECT]]})
            data += [{"range": f"'{tab}'!K{i}:R{i}", "values": [[""] * 8]}   # нийлбэр нь сүүлийн мөрөнд; бусдыг хоосолно
                     for i in self._haalt_rows(rows, shift, ds) if i != n]
        if data:
            self.svc.values().batchUpdate(spreadsheetId=REPORT_SHEET_ID,
                                          body={"valueInputOption": "RAW", "data": data}).execute()
        return missing

    @staticmethod
    def _find_haalt_row(rows: list, shift: str, date_str: str):
        """Тооцооны өдөр + ээлжийн сүүлийн мөрийн дугаар (1-based) эсвэл None."""
        return (SheetsClient._haalt_rows(rows, shift, date_str) or [None])[-1]

    @staticmethod
    def _haalt_rows(rows: list, shift: str, date_str: str) -> list:
        current, found = None, []
        for i, r in enumerate(rows, start=1):
            c = (r[0].strip() if r else "")
            if c in SHIFTS:
                current = c
            # J баганад ээлж бичигдсэн (доор нэмэгдсэн) мөр бол блокоос үл хамаарна
            elif (sh := _safe(r, 9).strip() or current) == shift and _haalt_row_day(r, sh) == date_str:
                found.append(i)
        return found

    def get_haalt(self, branch: str, shift: str, date_str: str):
        """/tulgalt-д: тухайн өдөр/ээлжийн бүртгэсэн haalt (add_haalt-ийн буцаадагтай ижил хэлбэр) эсвэл None."""
        tab = f"{TOO_PREFIX}{branch}"
        try:
            rows = self._get_rows(tab, REPORT_SHEET_ID)
        except Exception as e:
            print(f"get_haalt: '{tab}' уншиж чадсангүй: {e}")
            return None   # tab алга
        n = self._find_haalt_row(rows, shift, date_str)
        return self._haalt_dict(rows[n - 1], date_str) if n else None

    @staticmethod
    def _haalt_dict(r: list, date_str: str):
        if not _safe(r, 1).strip():   # мөр бий ч бөглөөгүй
            return None
        num = lambda i: int(re.sub(r"[^\d-]", "", _safe(r, i)) or 0)
        return {"date": date_str, "worker": _safe(r, 1).strip(), "cash": num(2), "zardal": num(3), "notes": _safe(r, 4).strip(),
                "qpay": num(5), "kart": num(6), "stamp": _safe(r, 18).strip()}

    def add_haalt(self, branch: str, shift: str, worker: str,
                  cash: int, zardal: int, qpay: int, kart: int,
                  notes: str, reported_by: str, mode: str = "", reason: str = "", now: datetime | None = None) -> dict:
        """
        Ээлжийн хаалт (тооцоо) бүртгэнэ. Салбарт нэг tab: 'Тооцоо-{салбар}',
        дотор нь Өглөө/Орой/Бүтэн гараа блокууд дараалж.
        Эхний бичилтэд (tab хоосон) бүх блокийг тухайн сарын өдрүүдээр мөрлөнө.
        Хаалт нь ээлж+өдрийнхөө мөрөнд бичигдэнэ.
        Нийт орлого = Бэлэн мөнгө + Карт данс (нягтлангийн sheet-тэй адил).
        Тэр өдөр, ээлжид хаалт байвал mode="" → юу ч бичихгүй, {"saved": False, "old": ...} буцаана;
        mode="fix" → хуучныг засварын түүхэнд хийгээд сольно; mode="new" → тусдаа хаалт болгож нэмнэ.
        """
        net_total = cash + kart
        now = now or datetime.now()   # анх илгээсэн цаг: шалтгаан бичиж байхад 15:00 өнгөрсөн ч өдөр нь солигдохгүй
        today = haalt_day(now, shift)

        tab = f"{TOO_PREFIX}{branch}"
        self._ensure_sheet_exists(tab, REPORT_SHEET_ID)

        rows = self._get_rows(tab, REPORT_SHEET_ID)
        if not any(rows):   # хоосон tab → бүх ээлжийн блокоор сарыг мөрлөнө
            self._seed_month(tab, datetime.strptime(today, "%Y.%m.%d"))
            rows = self._get_rows(tab, REPORT_SHEET_ID)

        values = [today, worker, str(cash), str(zardal), notes,
                  str(qpay), str(kart), str(net_total), reported_by]

        stamp = now.strftime("%Y-%m-%d %H:%M")
        result = {"date": today, "branch": branch, "shift": shift, "worker": worker, "cash": cash, "zardal": zardal,
                  "qpay": qpay, "kart": kart, "notes": notes, "net_total": net_total, "saved": True, "old": None}
        found = self._haalt_rows(rows, shift, today)
        # ижил нэртэй мөрийг эхэнд, үгүй бол сүүлийнх
        row_num = next((n for n in reversed(found) if _safe(rows[n - 1], 1).strip().lower() == worker.strip().lower()),
                       found[-1] if found else None)
        old = self._haalt_dict(rows[row_num - 1], today) if row_num else None
        same = bool(old) and all(old[k] == result[k] for k in ("worker", "cash", "zardal", "qpay", "kart", "notes"))
        if same or (old and not mode):
            return {**result, "saved": False, "old": old, "same": same}
        if old and mode == "fix":
            # түүхийг ЭХЭЛЖ бичнэ — дараагийн алхам унасан ч хуучин дүн алдагдахгүй
            self._ensure_tab(FIX_TAB, FIX_LOG_HEADERS, REPORT_SHEET_ID)
            vals = lambda h: [h[k] for k in ("worker", "cash", "zardal", "qpay", "kart", "notes")]
            self._append_row(FIX_TAB, [datetime.now().strftime("%Y-%m-%d %H:%M"), branch, today, shift] + vals(old)
                             + vals(result) + [reason, reported_by, old["stamp"]], REPORT_SHEET_ID)
            result["old"] = old
        if row_num and mode != "new":
            self._update_row(tab, row_num, values, REPORT_SHEET_ID)
            self._update_cell(tab, row_num, "S", stamp, REPORT_SHEET_ID)
        else:
            # ponytail: сар солигдоход блок үүсдэггүй → доор нэмнэ; J баганад ээлжийг тэмдэглэнэ (get_haalt хайна)
            self._append_row(tab, values + [shift] + [""] * 8 + [stamp], REPORT_SHEET_ID)

        return result
