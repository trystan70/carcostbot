"""
Car cost bot DB — v7 (email version)
JSON file store — no external dependencies.
"""
import json
import os
import threading
from datetime import date
from pathlib import Path

DATA_FILE = os.environ.get("DATA_FILE", "/data/carbot.json")

# University of Warwick staff parking (pay-per-use tariff)
WEEKDAY_RATE    = 3.50   # Mon–Fri daytime, covers that evening too
EVENING_RATE    = 2.50   # evenings (5pm–8am) & weekends
WEEKLY_CAP      = 10.50  # max charged per week
PETROL_EACH_WAY = 1.82

_lock = threading.Lock()


def _load() -> dict:
    try:
        return json.loads(Path(DATA_FILE).read_text())
    except Exception:
        return {}


def _save(data: dict):
    p = Path(DATA_FILE)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2))


def _default_parking(day: str) -> str:
    return "evening" if date.fromisoformat(day).weekday() >= 5 else "day"


def get_day(day: str) -> dict:
    d = _load().get("days", {}).get(day, {})
    return {
        "there":   bool(d.get("there", 0)),
        "back":    bool(d.get("back", 0)),
        "alone":   bool(d.get("alone", 0)),
        "parking": d.get("parking", _default_parking(day)),
    }


def save_days(entries: dict):
    """entries = {day: {"there", "back", "alone", "parking"}}"""
    with _lock:
        data = _load()
        days = data.setdefault("days", {})
        for day, e in entries.items():
            days[day] = {
                "there":   1 if e["there"] else 0,
                "back":    1 if e["back"] else 0,
                "alone":   1 if e["alone"] else 0,
                "parking": e["parking"],
            }
        _save(data)


def last_sent() -> str:
    return _load().get("last_sent", "")


def set_last_sent(monday: str):
    with _lock:
        data = _load()
        data["last_sent"] = monday
        _save(data)


def parking_rate(ptype: str) -> float:
    if ptype == "day":     return WEEKDAY_RATE
    if ptype == "evening": return EVENING_RATE
    return 0.0


def week_breakdown(days: list) -> dict:
    """
    Petrol: £1.82 each way, so £3.64 for any day you drove.
    Parking: weekly total capped at £10.50; if over, every parked day is scaled
    down by the same factor (= split evenly), so Fran's share doesn't depend on
    which days of the week she rode.
    Fran pays half of each leg she's on: half that leg's petrol + half that
    leg's parking (a leg = half the day's parking). Both ways = half the day.
    """
    rows = []
    for day in days:
        e      = get_day(day)
        trips  = int(e["there"]) + int(e["back"])
        drove  = trips > 0 or e["alone"]
        rows.append({
            "date": day, "there": e["there"], "back": e["back"], "drove": drove,
            "trips": trips,
            "petrol": 2 * PETROL_EACH_WAY if drove else 0.0,
            "parking_type": e["parking"] if drove else "none",
            "parking_raw": parking_rate(e["parking"]) if drove else 0.0,
        })

    park_raw    = sum(r["parking_raw"] for r in rows)
    park_capped = min(park_raw, WEEKLY_CAP)
    factor      = park_capped / park_raw if park_raw else 0.0

    fran_total = fran_pet = fran_park = 0.0
    for r in rows:
        r["parking"] = r["parking_raw"] * factor
        r["fran_pet"]  = round(r["trips"] * PETROL_EACH_WAY / 2, 2)
        r["fran_park"] = round(r["trips"] * r["parking"] / 4, 2)
        r["fran_owes"] = round(r["fran_pet"] + r["fran_park"], 2)
        fran_pet   += r["fran_pet"]
        fran_park  += r["fran_park"]
        fran_total += r["fran_owes"]

    return {
        "rows": rows,
        "days_driven": sum(1 for r in rows if r["drove"]),
        "days_parked": sum(1 for r in rows if r["parking_raw"]),
        "petrol_total": round(sum(r["petrol"] for r in rows), 2),
        "park_raw": round(park_raw, 2),
        "park_capped": round(park_capped, 2),
        "fran": round(fran_total, 2),
        "fran_pet": round(fran_pet, 2),
        "fran_park": round(fran_park, 2),
    }
