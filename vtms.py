"""
vtms.py — /haalt-ыг VTMS-ийн ээлжийн тайлантай (subservice `reports` collection) тулгана.

env:
  MONGODB_URI       — LOF-ийн Mongo (зөвхөн унших эрхтэй хэрэглэгч)
  HAALT_BRANCH_MAP  — "4-муис=<branchId>,түмэн=<branchId>,..."  (Discord суваг = VTMS салбар)

Тохируулаагүй / DB алдаа / тайлан олдоогүй → None. /haalt хэзээ ч эвдрэхгүй.
"""

import os
from datetime import datetime, timedelta

from bson import ObjectId
from pymongo import MongoClient

WINDOW_HOURS = 4   # ponytail: haalt-аас өмнөх 4 цагт хаагдсан VTMS ээлж; ээлж солихоо мартвал олдохгүй
BRANCH_MAP = {
    k.strip().lower(): v.strip()
    for k, _, v in (p.partition("=") for p in os.environ.get("HAALT_BRANCH_MAP", "").split(","))
    if k.strip() and v.strip()
}
_client = None


def _db():
    global _client
    if _client is None:
        _client = MongoClient(os.environ["MONGODB_URI"], serverSelectionTimeoutMS=5000)
    return _client.get_default_database()


def find_report(channel_name: str, now: datetime = None, hours: int = WINDOW_HOURS):
    """Тухайн салбарын сүүлийн `hours` цагт хаагдсан VTMS ээлжийн тайлан (dict) эсвэл None."""
    branch_id = BRANCH_MAP.get((channel_name or "").lower())
    if not branch_id or not os.environ.get("MONGODB_URI"):
        return None
    now = now or datetime.now()   # sheets.py TZ-ийг ULAT-8 болгосон — createdAt мөн UB цагаар
    since = (now - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")
    until = now.strftime("%Y-%m-%d %H:%M:%S")
    try:
        r = _db().reports.find_one(
            {"branchId": ObjectId(branch_id), "createdAt": {"$gte": since, "$lte": until}},
            sort=[("_id", -1)],
        )
    except Exception as e:
        print("vtms.find_report error:", e)
        return None
    if not r:
        return None
    a = r.get("adminReport") or {}
    # startedAt = өмнөх тайлангийн _id (string) → түүний createdAt-аас хойших цэнэглэлтийг төрлөөр нь
    start, deposits = r.get("startedAt", ""), {}
    try:
        prev = _db().reports.find_one({"_id": ObjectId(start)}) if ObjectId.is_valid(start) else None
        start = prev["createdAt"] if prev else start
        for m in _db().memberbalances.find({"branchId": ObjectId(branch_id),
                                            "createdAt": {"$gt": start, "$lte": r.get("createdAt", "")}}):
            pm = m.get("paymentMethod")
            t = (pm[0] if isinstance(pm, list) and pm else pm) or {}
            t = t.get("type") if isinstance(t, dict) else t
            deposits[t or "?"] = deposits.get(t or "?", 0) + int(m.get("amount") or 0)
    except Exception as e:
        print("vtms deposits error:", e)
    return {
        "deposits":  deposits,
        "createdAt": r.get("createdAt", ""),
        "startedAt": start,
        "total":     int(r.get("totalMoney") or 0),
        "expense":   int(r.get("totalExpense") or 0),
        "admin_cash": int(a.get("cash") or 0),
        "admin_qpay": int(a.get("qPay") or 0),
        "admin_card": int(a.get("card") or 0),
    }


def daily_totals(since: str, until: str):
    """Өглөөний тайлан: салбар бүрийн [since, until) хооронд хаагдсан ээлжүүдийн нийлбэр. Алдаа → None."""
    if not BRANCH_MAP or not os.environ.get("MONGODB_URI"):
        return None
    out = []
    try:
        for name, bid in BRANCH_MAP.items():
            t = {"name": name, "shifts": 0, "total": 0, "expense": 0, "cash": 0, "qpay": 0, "card": 0}
            for r in _db().reports.find({"branchId": ObjectId(bid), "createdAt": {"$gte": since, "$lt": until}}):
                a = r.get("adminReport") or {}
                t["shifts"] += 1
                t["total"] += int(r.get("totalMoney") or 0)
                t["expense"] += int(r.get("totalExpense") or 0)
                t["cash"] += int(a.get("cash") or 0)
                t["qpay"] += int(a.get("qPay") or 0)
                t["card"] += int(a.get("card") or 0)
            out.append(t)
    except Exception as e:
        print("vtms.daily_totals error:", e)
        return None
    return out
