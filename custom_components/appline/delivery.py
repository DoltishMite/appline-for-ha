"""HedgepigEats: what to do with a delivery (pure Python: no Home Assistant imports, so it is tested on its own).

The app keeps three sealed documents (web/hedgepigeats/core.js):
  eatsrun  under the courier code (the only one given to Home Assistant): the on/off switch, where to, and the tracking code (view)
  eats     under the tracking code (the customer's link): the stage, the order, the messages
  eatspos  under the tracking code: the latest position only
A trip is known by the time it was switched on (ms). A position document marked off for a trip is never written over for that trip,
so switching off always wins.
"""
from __future__ import annotations

import math
from typing import Any

RUN, VIEW, POS = "eatsrun", "eats", "eatspos"
NEAR = {"car": 1200, "moped": 1200, "bike": 600}   # metres; anything on foot: 300
MOVED = 200        # metres from where the trip began: under way
MAX_ACC = 200      # metres: a vaguer fix than this never says "arrived" or "nearly there"


def number(x: Any) -> float:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else 0.0


def metres(a: dict, b: dict) -> float:
    la1, la2 = math.radians(a["lat"]), math.radians(b["lat"])
    x = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin(math.radians(b["lon"] - a["lon"]) / 2) ** 2
    return 2 * 6371000 * math.asin(min(1.0, math.sqrt(x)))


def active(run: Any, now_ms: int) -> bool:
    """Switched on, and not past its longest time."""
    return isinstance(run, dict) and run.get("on") is True and not expired(run, now_ms)


def expired(run: dict, now_ms: int) -> bool:
    return now_ms > number(run.get("trip")) + (number(run.get("hours")) or 2) * 3600000


def fix(trip: Any, lat: Any, lon: Any, acc: Any, at_ms: int) -> dict | None:
    """The position to send, or None if there isn't one."""
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in (lat, lon)):
        return None
    return {"format": 1, "trip": trip, "lat": round(lat, 5), "lon": round(lon, 5), "acc": round(number(acc)), "at": at_ms}


def put_pos(doc: dict, pos: dict) -> dict | None:
    """The new position document, or None when this trip has been switched off (or another has begun)."""
    return pos if doc.get("trip") == pos["trip"] and not doc.get("off") else None


def limits(run: dict) -> dict:
    """How close counts, in metres, as chosen in the app. The same rules as limits() in its core.js."""
    def span(key: str, usual: int) -> int:
        n = math.floor(number(run.get(key)) + 0.5)
        return max(20, min(5000, n)) if n else usual
    shop_in = span("shopIn", 75)
    old = number(run.get("radius")) == 150 and not run.get("shopOut")   # 150 was only the old default
    return {"home": 100 if old else span("radius", 100), "shop_in": shop_in,
            "shop_out": max(shop_in, span("shopOut", 100)), "near": span("nearAt", NEAR.get(run.get("vehicle"), 300))}


def next_stage(stage: str, run: dict, begun: dict | None, pos: dict, shop: Any = None) -> str | None:
    """prep (or toshop -> shop, with a restaurant) -> onway -> near -> here, or None to stay."""
    lim = limits(run)
    if stage in ("toshop", "shop"):
        if not isinstance(shop, dict) or not number(shop.get("lat")) or "lon" not in shop or pos["acc"] > MAX_ACC:
            return None   # no place for it: the courier sets the status in the app
        away = metres(pos, {"lat": number(shop["lat"]), "lon": number(shop["lon"])})
        if stage == "toshop":
            return "shop" if away <= lim["shop_in"] else None
        return "onway" if away > max(lim["shop_out"], pos["acc"]) else None
    if stage == "prep":
        return "onway" if begun and metres(begun, pos) > MOVED else None
    if stage not in ("onway", "near") or pos["acc"] > MAX_ACC or not isinstance(run.get("dest"), dict):
        return None
    away = metres(pos, run["dest"])
    if away <= lim["home"]:
        return "here"
    return "near" if stage == "onway" and away <= lim["near"] else None


def set_stage(doc: dict, stage: str, now_ms: int) -> None:
    doc["stage"] = stage
    doc["at"] = {**(doc.get("at") if isinstance(doc.get("at"), dict) else {}), stage: now_ms}


def begin(doc: dict, run: dict, trip: int) -> None:
    """A new trip in the customer's document, as the app's own switch does it."""
    doc.update(trip=trip, at={}, stars=0, msgs=[], dest=run.get("dest"), vehicle=run.get("vehicle"),
               driver=run.get("driver") or doc.get("driver"),
               order=[o for o in doc.get("order") or [] if isinstance(o, dict) and not o.get("got")])
    set_stage(doc, "toshop" if doc.get("from") else "prep", trip)
