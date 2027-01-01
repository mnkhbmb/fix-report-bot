"""
v3.py — v3 (lof_web/kiosk) системийн хаагдсан ээлж: админ, цаг, орлого. Зөвхөн УНШИНА.
Дүн нь v3 admin-ы /reports/revenue?shift=<id>-тай ижил дүрмээр бодогдоно ([startedAt, endedAt)).

env:
  V3_MONGODB_URI  — v3-ийн Mongo, баазын нэртэйгээ (зөвхөн унших эрхтэй хэрэглэгч). Хоосон → унтраалттай.
  V3_BRANCH_MAP   — "3-peace=<branchId>,9-суис=<branchId>"
  V3_STAFF_MAP    — "munkhbold=Мөнхболд,..."  (v3 нэвтрэх нэр = Ажилчид табын нэр)
"""

import os
from datetime import datetime, timedelta, timezone

from bson import ObjectId
from pymongo import MongoClient
from pymongo.errors import OperationFailure

MAX_HOURS = 17        # шөнийн ээлж 14–16ц гардаг; үүнээс урт бол ээлжээ хаагаагүй гэж үзнэ
LOOKBACK_HOURS = 24   # bot унтарсан байсан ч энэ хугацааны ээлжийг нөхөж мэдээлнэ


def _map(v: str) -> dict:
    return {k.strip().lower(): x.strip() for k, _, x in (p.partition("=") for p in v.split(","))
            if k.strip() and x.strip()}


BRANCH_MAP = _map(os.environ.get(
    "V3_BRANCH_MAP", "3-peace=6aab46655508e105ac13cdd6,9-суис=6a40f0eaffc3d2be5184b5b3"))
STAFF_MAP = _map(os.environ.get("V3_STAFF_MAP", ""))
_client = None


def enabled() -> bool:
    return bool(os.environ.get("V3_MONGODB_URI") and BRANCH_MAP)


def _db():
    global _client
    if _client is None:
        _client = MongoClient(os.environ["V3_MONGODB_URI"], serverSelectionTimeoutMS=5000)
    return _client.get_default_database()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)   # pymongo UTC-г tz-гүй буцаадаг


def slot(start_ub: datetime) -> tuple[str, str]:
    """(огноо, Өдөр|Орой) — эхэлсэн өдрөөр нь; шөнө дундаас хойш эхэлсэн бол өмнөх өдрийн Орой."""
    if 7 <= start_ub.hour < 15:
        return start_ub.strftime("%Y-%m-%d"), "Өдөр"
    d = start_ub - timedelta(days=1) if start_ub.hour < 7 else start_ub
    return d.strftime("%Y-%m-%d"), "Орой"


def _sum(col, match: dict, field: str) -> int:
    r = list(col.aggregate([{"$match": match}, {"$group": {"_id": None, "s": {"$sum": f"${field}"}}}]))
    return int(r[0]["s"] or 0) if r else 0


STOP_MIN = 5       # админ нээгээд ≤5 минутад зогсоосон = андуурч нээсэн → "админ өгсөн цаг"-т тооцохгүй
MOVE_SEC = 10      # зогссоноос хойш ≤10с-д "transfer" бичигдсэн = цагийг өөр PC рүү зөөсөн, андуурсан биш (v3 reportController-той адил)
DUP_SEC = 60       # админы сунгалт ба ижил минутын төлөгдсөн QR/POS сунгалт ≤60с зөрүүтэй → давхар байж магадгүй


def flag_logs(logs: list, stopped: set, ext: list) -> list:
    """log бүрт "flag": "stopped" (дүнд орохгүй) | "dup" (зөвхөн анхааруулга) | None.
    stopped — admin_stopped, ≤STOP_MIN минут session-ийн _id; ext — төлөгдсөн extension order-ууд."""
    def near(o, l):
        return any(o.get(k) and abs((o[k] - l["createdAt"]).total_seconds()) <= DUP_SEC for k in ("createdAt", "updatedAt"))
    for l in logs:
        sid = l.get("session")
        l["flag"] = ("stopped" if sid in stopped else
                     "dup" if l["kind"] == "extend" and any(o.get("sessionId") == sid and o.get("durationMinutes") == l["durationMinutes"]
                                                            and near(o, l) for o in ext) else None)
    return logs


def grant_logs(db, branch_oid, start, end) -> list:
    """[start, end) хооронд админ өгсөн цаг (create/extend, applied), flag-тай. Зөвхөн уншина."""
    logs = list(db.adminsessionlogs.find({"branch": branch_oid, "status": "applied", "kind": {"$in": ["create", "extend"]},
                                          "createdAt": {"$gte": start, "$lt": end}}).sort("createdAt", 1))
    ids = list({l["session"] for l in logs if l.get("session")})
    if not ids:
        return flag_logs(logs, set(), [])
    short = list(db.sessions.find({"_id": {"$in": ids}, "endReason": "admin_stopped", "durationMinutes": {"$lte": STOP_MIN},
                                   "paymentRef": {"$ne": "ADMIN_TRANSFER"}}, {"endsAt": 1}))
    moves = [m["createdAt"] for m in db.adminsessionlogs.find(
        {"branch": branch_oid, "status": "applied", "kind": "transfer", "createdAt": {"$gte": min(x["endsAt"] for x in short)}},
        {"createdAt": 1})] if short else []
    stopped = {x["_id"] for x in short if not any(0 <= (m - x["endsAt"]).total_seconds() <= MOVE_SEC for m in moves)}
    ext = list(db.orders.find({"sessionId": {"$in": ids}, "type": "extension", "status": "paid"},
                              {"sessionId": 1, "durationMinutes": 1, "createdAt": 1, "updatedAt": 1}))
    return flag_logs(logs, stopped, ext)


def summarize(db, s: dict, branch: str) -> dict:
    end = s.get("endedAt") or _utcnow()
    base = {"branch": s["branch"], "createdAt": {"$gte": s["startedAt"], "$lt": end}}
    guest = list(db.sessions.find({**base, "sessionType": "guest"}, {"totalAmount": 1, "paymentRef": 1}))
    refs = {r for g in guest for r in g.get("paymentRef") or []
            if isinstance(r, str) and not r.startswith("ADMIN")}
    pos = _sum(db.orders, {"orderId": {"$in": list(refs)}, "paymentMethod": "pos", "status": "paid"}, "amount") if refs else 0
    # 4+1-ийг админд бэлнээр төлсөн нь (дансанд биш, админы гараар орсон)
    cash = _sum(db.orders, {"orderId": {"$in": list(refs)}, "paymentMethod": "cash", "status": "paid"}, "amount") if refs else 0
    # 4+1: төлсөн 4 PC + 0₮-ийн бонус PC; дүн нь авсан мөнгөтэйгөө яг тэнцүү
    g41 = list(db.orders.find({"orderId": {"$in": list(refs)}, "groupOrderId": {"$ne": None}, "status": "paid"},
                              {"amount": 1, "groupOrderId": 1})) if refs else []
    # Цэнэглэлтэд paidAt байхгүй → updatedAt (v3-ийн тайлантай адил)
    top = {"type": "topup_member", "status": "paid", "branch": s["branch"], "updatedAt": base["createdAt"]}
    admin = db.admins.find_one({"_id": s["admin"]}, {"username": 1}) or {}
    start_ub, end_ub = s["startedAt"] + timedelta(hours=8), end + timedelta(hours=8)
    date, shift = slot(start_ub)
    r = {
        "id": str(s["_id"]), "branch": branch, "admin": admin.get("username", "?"), "active": not s.get("endedAt"),
        "start": start_ub, "end": end_ub, "date": date, "shift": shift,
        "hours": (end - s["startedAt"]).total_seconds() / 3600,
        "qr": sum(int(g.get("totalAmount") or 0) for g in guest) - pos - cash, "pos": pos,
        "top_qr": _sum(db.orders, {**top, "paymentMethod": {"$ne": "pos"}}, "amount"),
        "top_pos": _sum(db.orders, {**top, "paymentMethod": "pos"}, "amount"),
        "buffet": _sum(db.buffetorders, {**base, "status": "paid"}, "totalAmount"),
        "buffet_qpay": _sum(db.buffetorders, {**base, "status": "paid", "paymentMethod": "qpay"}, "totalAmount"),
        "member": _sum(db.sessions, {**base, "sessionType": "member"}, "totalAmount"),
        # v3-д "үнэгүй" гэж бүртгэгддэг ч бодит байдлаар админ бэлэн/картаар мөнгөө аваад өгсөн цаг
        "manual": sum(int(l.get("calculatedAmount") or 0) for l in grant_logs(db, s["branch"], s["startedAt"], end)
                      if l["flag"] != "stopped"),
        "cash": cash, "g41": len({o["groupOrderId"] for o in g41}), "g41_sum": sum(int(o["amount"]) for o in g41),
    }
    r["money"] = r["qr"] + r["pos"] + r["top_qr"] + r["top_pos"] + r["buffet"] + r["manual"] + r["cash"]   # member нь цэнэглэлтээр аль хэдийн орсон
    # Админы гараар дамжсан мөнгө (админ өгсөн цаг + 4+1 бэлэн + буфет бэлэн): haalt-ын бэлэн + карт + qpay + зардалтай тулгана.
    # Kiosk QR, POS, цэнэглэлт нь админгүй — шууд дансанд (/haalt-ын картад ордоггүй нь 12/25-нд батлагдсан)
    r["till"] = r["manual"] + r["cash"] + r["buffet"] - r["buffet_qpay"]
    r["direct"] = {"qr": r["qr"] + r["buffet_qpay"], "pos": r["pos"], "tqr": r["top_qr"], "tpos": r["top_pos"],
                   "member": r["member"]}
    return r


def ended_shifts(skip: set) -> list[dict]:
    """Сүүлийн LOOKBACK_HOURS-д хаагдсан, skip-д байхгүй ээлжүүд, хуучнаас нь."""
    db, names = _db(), {ObjectId(v): k for k, v in BRANCH_MAP.items()}
    q = {"branch": {"$in": list(names)}, "status": "ended",
         "endedAt": {"$gte": _utcnow() - timedelta(hours=LOOKBACK_HOURS)}}
    return [summarize(db, s, names[s["branch"]]) for s in db.shifts.find(q).sort("endedAt", 1)
            if str(s["_id"]) not in skip]


def shift_for_haalt(branch: str, hours: int):
    """/haalt-д: сүүлийн `hours` цагт хаагдсан ээлж, үгүй бол одоо идэвхтэй ээлж. Алдаа/тохиргоогүй → None."""
    bid = BRANCH_MAP.get((branch or "").lower())
    if not enabled() or not bid:
        return None
    try:
        db, b = _db(), ObjectId(bid)
        s = (db.shifts.find_one({"branch": b, "status": "ended",
                                 "endedAt": {"$gte": _utcnow() - timedelta(hours=hours)}}, sort=[("endedAt", -1)])
             or db.shifts.find_one({"branch": b, "status": "active"}))
        return summarize(db, s, branch.lower()) if s else None
    except Exception as e:
        print("v3.shift_for_haalt error:", e)
        return None


def grants(branch: str, date: str, shift: str) -> list[dict] | None:
    """Ээлж эхэлсэн өдөр ('YYYY-MM-DD') + Өдөр|Орой → тэр ээлж(үүд)-ийн "админ өгсөн цаг" нэг бүрчлэн.
    [{"admin", "start", "end", "logs": [{"at", "pc", "min", "amount", "kind"}]}]; тохиргоогүй → None."""
    bid = BRANCH_MAP.get((branch or "").lower())
    if not enabled() or not bid:
        return None
    db, b = _db(), ObjectId(bid)
    d0 = datetime.strptime(date, "%Y-%m-%d") - timedelta(hours=1)   # UB 07:00 = UTC өмнөх өдрийн 23:00
    out = []
    for s in db.shifts.find({"branch": b, "startedAt": {"$gte": d0, "$lt": d0 + timedelta(days=1)}}).sort("startedAt", 1):
        if slot(s["startedAt"] + timedelta(hours=8)) != (date, shift):
            continue
        end = s.get("endedAt") or _utcnow()
        logs = grant_logs(db, b, s["startedAt"], end)
        try:
            pcs = {p["_id"]: p.get("name", "?") for p in db.pcs.find({"_id": {"$in": [l["pc"] for l in logs]}}, {"name": 1})}
        except OperationFailure:   # ponytail: унших эрхтэй хэрэглэгчид pcs эрх алга → id-ийн сүүлийн 4 тэмдэгт
            pcs = {}
        admin = db.admins.find_one({"_id": s["admin"]}, {"username": 1}) or {}
        out.append({"admin": admin.get("username", "?"), "start": s["startedAt"] + timedelta(hours=8),
                    "end": end + timedelta(hours=8),
                    "logs": [{"at": l["createdAt"] + timedelta(hours=8), "pc": pcs.get(l["pc"]) or f"…{str(l['pc'])[-4:]}",
                              "min": int(l["durationMinutes"]), "amount": int(l.get("calculatedAmount") or 0),
                              "kind": l["kind"], "flag": l["flag"]} for l in logs]})
    return out


def ended_since(branch: str, since: datetime) -> list[dict]:
    """since (UB) өдрөөс хойш хаагдсан бүх ээлжийн summarize. Тохиргоогүй → []."""
    bid = BRANCH_MAP.get((branch or "").lower())
    if not enabled() or not bid:
        return []
    db = _db()
    q = {"branch": ObjectId(bid), "status": "ended", "startedAt": {"$gte": since - timedelta(hours=8)}}
    return [summarize(db, s, branch.lower()) for s in db.shifts.find(q).sort("startedAt", 1)]


def is_real(s: dict) -> bool:
    """Санамсаргүй давхар дарсан хоосон ээлж биш."""
    return bool(s["hours"] * 60 >= 5 or s["money"] or s["member"])


def daily_totals(since: datetime, until: datetime):
    """Өглөөний тайлан: [since, until) (UB) хооронд хаагдсан ээлжүүд, vtms.daily_totals-тай ижил хэлбэр. Тохиргоогүй → [], алдаа → None."""
    if not enabled():
        return []
    try:
        db, out = _db(), []
        for name, bid in BRANCH_MAP.items():
            q = {"branch": ObjectId(bid), "status": "ended",
                 "endedAt": {"$gte": since - timedelta(hours=8), "$lt": until - timedelta(hours=8)}}
            real = [x for x in (summarize(db, s, name) for s in db.shifts.find(q)) if is_real(x)]
            out.append({"name": name, "shifts": len(real), "total": sum(x["money"] for x in real), "expense": 0})   # v3-д зарлага бүртгэдэггүй
        return out
    except Exception as e:
        print("v3.daily_totals error:", e)
        return None


def haalt_key(date: str, shift: str) -> tuple[str, str]:
    """v3 ээлж (эхэлсэн өдөр, Өдөр|Орой) → haalt мөр (Өглөө|Орой, 'Y.M.D'): хоёул эхэлсэн өдрөөрөө (sheets.haalt_day)."""
    d = datetime.strptime(date, "%Y-%m-%d")
    return ("Өглөө" if shift == "Өдөр" else "Орой"), f"{d.year}.{d.month}.{d.day}"
