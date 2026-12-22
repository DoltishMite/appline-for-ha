"""Pantryline (what's in the kitchen) -> devices and entities. Pure Python.

Saved data (web/pantryline/pantry.html "data"): pantryline_pantry_v1 { id, name, items: [{ id, name, where (fridge | freezer | cupboard),
date ('' or 'YYYY-MM-DD'), kind (use = use by | best = best before), added, code }], waste: [{ id, name, date, where }],
used: [{ id, name, date }] }, one kitchen; halink.js sends it as a list of one (a sync copy has it as it is).
pantryline_options_v1 { freezerDays }. state_of() ports stateOf; used() / binned() its used and binned (the last 500 of each are kept);
place_order() the order of a place's tab. Keep them the same.
Devices: "Pantryline" (the app) and one per kitchen. Each place is a to-do list: adding puts something in it, ticking is the app's ✓
(used), removing its 🗑 (thrown away), and the due date is the item's date. What's in them changes daily, so items have no entities.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta

from .common import household, js, share_codes as _share_codes, single, who, ymd
from .model import BINARY, CALENDAR, COUNT, EVENTS, LIST, PROBLEM, SENSOR, TEXT, TODO, Device, Event, Parsed, Thing

APP, NAME = "pantryline", "Pantryline"
LIST_KEY, OPTS = "pantryline_pantry_v1", "pantryline_options_v1"
PLACES = {"fridge": ("Fridge", "mdi:fridge-outline"), "freezer": ("Freezer", "mdi:snowflake"), "cupboard": ("Cupboard", "mdi:cupboard-outline")}
FAR = 9999


def _rows(kitchen: dict, key: str) -> list[dict]:
    v = kitchen.get(key)
    return [x for x in v if isinstance(x, dict) and isinstance(x.get("id"), str)] if isinstance(v, list) else []


def _where(it: dict) -> str:
    return it["where"] if it.get("where") in PLACES else "cupboard"


def _name(it: dict) -> str:
    return str(it.get("name") or "Item")


def state_of(it: dict, today: date, freezer_days: int = 90) -> tuple[str, int]:
    """(off | past | soon | ok | none, days left): off = past its use-by, past = past its best before; no date: 9999 left."""
    d = ymd(it.get("date")) if it.get("date") else None
    if d is None:
        if it.get("where") != "freezer":
            return "none", FAR
        return ("soon" if (today - (ymd(it.get("added")) or today)).days >= (freezer_days or 90) else "ok"), FAR
    left = (d - today).days
    if left < 0:
        return ("past" if it.get("kind") == "best" else "off"), left
    return ("soon" if left <= 2 else "ok"), left


def place_order(items: list[dict], where: str, today: date) -> list[dict]:
    """The freezer oldest first, the others soonest first."""
    if where == "freezer":
        return sorted(items, key=lambda i: i.get("added") or "")
    return sorted(items, key=lambda i: (state_of(i, today)[1], _name(i).lower()))


# ---------- changes from Home Assistant (each edits one kitchen in place; False: nothing to do) ----------
def _take(kitchen: dict, ids: list[str], into: str, today: date) -> bool:
    gone = [i for i in _rows(kitchen, "items") if i["id"] in ids]
    if not gone:
        return False
    kitchen["items"] = [i for i in kitchen["items"] if not (isinstance(i, dict) and i.get("id") in ids)]
    kitchen[into] = (_rows(kitchen, into) + [{"id": i["id"], "name": _name(i), "date": today.isoformat(), **({"where": _where(i)} if into == "waste" else {})}
                                             for i in gone])[-500:]
    return True


def new_item(kitchen: dict, item_id: str, text: str, due: date | None, now_ms: int, today: date, data: dict) -> bool:
    text = str(text or "").strip()[:60]
    if not text:
        return False
    kitchen["items"] = list(kitchen.get("items") or []) + [{"id": item_id, "name": text, "where": data["place"], "date": due.isoformat() if due else "",
                                                            "kind": "use", "added": today.isoformat(), "code": ""}]
    return True


def update_item(kitchen: dict, item_id: str, text: str | None, done: bool | None, due: date | None | str, now_ms: int, today: date) -> bool:
    it = next((i for i in _rows(kitchen, "items") if i["id"] == item_id), None)
    if it is None:
        return False
    changed = False
    if text is not None and text.strip() and text.strip()[:60] != it.get("name"):
        it["name"], changed = text.strip()[:60], True
    if due != "keep":
        d = due.isoformat() if isinstance(due, date) else ""
        if d != (it.get("date") or ""):
            it["date"], changed = d, True
    return _take(kitchen, [item_id], "used", today) or changed if done else changed


def delete_items(kitchen: dict, ids: list[str], today: date) -> bool:
    return _take(kitchen, ids, "waste", today)


def due_of(it: dict) -> date | None:
    return ymd(it.get("due")) if it.get("due") else None


def share_codes(data: dict[str, str]) -> dict[str, str]:
    return _share_codes(data, APP)


def from_shared(item: dict, item_id: str) -> dict[str, str]:
    return {LIST_KEY: json.dumps([dict(item, id=item_id)])}


def _emit(ents: list[dict], now: datetime, out: Parsed, app_name: str | None) -> None:
    out.add_device(Device(APP, app_name or NAME, NAME))
    names = [str(e["item"].get("name") or "Kitchen") for e in ents]
    today, month, cal = now.date(), (now.date() - timedelta(days=30)).isoformat(), []
    for e in ents:
        k, dev = e["item"], e["key"]
        kname = str(k.get("name") or "Kitchen")
        if names.count(kname) > 1:
            kname += f" ({e['owner']})" if e["owner"] else " (shared)"
        out.add_device(Device(dev, kname, "Kitchen", via=APP))
        opts = js(e["data"].get(OPTS), {})
        try:
            frz = int((opts.get("freezerDays") if isinstance(opts, dict) else None) or 90)
        except (TypeError, ValueError):
            frz = 90
        items = _rows(k, "items")
        rows = sorted(((*state_of(i, today, frz), i) for i in items), key=lambda r: (r[1], _name(r[2]).lower()))
        show = lambda r: {"name": _name(r[2]), "where": _where(r[2]), "date": r[2].get("date") or None, "state": r[0]}
        off, soon = [r for r in rows if r[0] == "off"], [r for r in rows if r[0] == "soon" and r[1] < FAR]
        first = next((r for r in rows if r[0] in ("off", "soon", "ok") and r[1] < FAR), None)
        out.add(Thing(f"{dev}.soon", dev, SENSOR, COUNT, "pantry_soon", len(off) + len(soon), {}, {"items": [show(r) for r in off + soon][:50], **who(e)}, "mdi:food-apple-outline"))
        out.add(Thing(f"{dev}.first", dev, SENSOR, TEXT, "pantry_first", _name(first[2]) if first else None, {},
                      {"where": _where(first[2]), "date": first[2]["date"], "days_left": first[1]} if first else {}, "mdi:silverware-fork-knife"))
        out.add(Thing(f"{dev}.off", dev, BINARY, PROBLEM, "pantry_off", bool(off), {}, {"items": [_name(r[2]) for r in off][:50]}))
        out.add(Thing(f"{dev}.stock", dev, SENSOR, COUNT, "pantry_stock", len(items), {}, {
            **{p: sum(_where(i) == p for i in items) for p in PLACES}, "in_the_freezer_a_while": [_name(r[2]) for r in rows if r[0] == "soon" and r[1] == FAR][:50]}, "mdi:fridge-outline"))
        binned, used = (sum(str(x.get("date") or "") >= month for x in _rows(k, w)) for w in ("waste", "used"))
        out.add(Thing(f"{dev}.binned", dev, SENSOR, COUNT, "pantry_binned", binned, {}, {"used_in_30_days": used}, "mdi:trash-can-outline"))
        for p, (label, icon) in PLACES.items():
            mine = place_order([i for i in items if _where(i) == p], p, today)
            out.add(Thing(f"{dev}.{p}", dev, TODO, LIST, "pantry_place", len(mine), {"place": label}, who(e), icon, app=APP, data={
                "target": e["target"], "place": p, "due": True, "items": [{"id": i["id"], "text": _name(i), "due": i.get("date") or ""} for i in mine]}))
        cal += [{"kitchen": kname, "id": i["id"], "name": _name(i), "date": i["date"], "where": PLACES[_where(i)][0]} for i in items if i.get("date") and i.get("kind") != "best"]
    out.add(Thing(f"{APP}.calendar", APP, CALENDAR, EVENTS, "pantry_calendar", None, icon="mdi:calendar-clock", app=APP, data={"items": cal}))


def parse(data: dict[str, str], shared: dict[str, dict], now: datetime, out: Parsed, app_name: str | None = None) -> None:
    whole = js(data.get(LIST_KEY), None)
    if isinstance(whole, dict):
        data = {**data, LIST_KEY: json.dumps([whole])}
    _emit(single(APP, LIST_KEY, data, shared), now, out, app_name)


def parse_people(people, refs, shared_items, now, out, app_name=None) -> None:
    _emit(household(APP, LIST_KEY, people, refs, shared_items), now, out, app_name)


def events(data: dict, start: datetime, end: datetime, now: datetime, daily: bool = True) -> list[Event]:
    """Each use-by date, as an all-day event (best-before dates aren't in it)."""
    tz, out = now.tzinfo, []
    a, b = start.astimezone(tz).date(), end.astimezone(tz).date()
    for x in data.get("items") or []:
        d = ymd(x["date"])
        if d and a <= d <= b:
            out.append(Event(f"{x['id']}-{x['date']}", f"🥫 Use by: {x['name']}", d, d + timedelta(days=1), f"{x['kitchen']}: {x['where']}"))
    return sorted(out, key=lambda e: (e.start, e.summary))
