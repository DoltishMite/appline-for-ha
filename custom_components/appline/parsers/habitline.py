"""Habitline (habits and streaks) -> devices and entities. Pure Python.

Saved data (web/habitline/habits.html): habitline_habits_v1 [{ id, name, icon, kind: daily (on its weekdays) | weekly (times a week),
weekdays [0-6, Sunday 0], perWeek, target, unit (counts up to target a day; 0 = a plain tick), remind, group, pauseFrom, pauseTo,
freezes [days a streak freeze was spent on] }], habitline_done_v1 { habit id: ['YYYY-MM-DD'] }, habitline_counts_v1 { habit id: { day: n } },
habitline_week_v1 "mon" | "sun" (halink.js: the day weeks start). halink.js sends the ticked habits' days only.
clean() ports cleanHabit; due_on() due; streak(), rate() and week_count() the functions of the same names; tick() / count() what its
buttons do (toggle on, setCount). Keep them the same. Joint habits (shared with other people) aren't sent.
Devices: "Habitline" (the app) and one per person, "<name>'s habits".
"""
from __future__ import annotations

import json
import math
import re
from datetime import date, datetime, timedelta

from .common import household, js, share_codes as _share_codes, single, who
from .model import BUTTON, COUNT, ENUM, PRESS, SENSOR, Device, Parsed, Thing

APP, NAME = "habitline", "Habitline"
LIST_KEY, DONE, COUNTS, WEEK = "habitline_habits_v1", "habitline_done_v1", "habitline_counts_v1", "habitline_week_v1"
STATES = ["todo", "done", "week_done", "not_due", "paused"]
DAY = timedelta(days=1)
_YMD = re.compile(r"^\d{4}-\d\d-\d\d$")


def _round(x: float) -> int:
    """Math.round: halves go up."""
    return math.floor(x + 0.5)


def _num(v, default: float = 0) -> float:
    try:
        n = float(v)
    except (TypeError, ValueError):
        return default
    return n if math.isfinite(n) and n else default


def clean(h: dict) -> dict | None:
    if not isinstance(h, dict) or not h.get("name") or not h.get("id"):
        return None
    every_day = [0, 1, 2, 3, 4, 5, 6]
    wd = [d for d in h["weekdays"] if isinstance(d, int) and 0 <= d <= 6] if isinstance(h.get("weekdays"), list) else every_day
    ok = lambda s: s if isinstance(s, str) and _YMD.match(s) else ""
    return {"id": h["id"], "name": str(h["name"])[:60], "icon": h.get("icon") or "✅", "kind": "weekly" if h.get("kind") == "weekly" else "daily",
            "weekdays": wd or every_day, "perWeek": max(1, min(7, _num(h.get("perWeek"), 3))), "target": max(0, min(10000, _round(_num(h.get("target"))))),
            "unit": str(h.get("unit") or "")[:20], "remind": h.get("remind") or "", "group": str(h.get("group") or "").strip()[:24],
            "pauseFrom": ok(h.get("pauseFrom")), "pauseTo": ok(h.get("pauseTo")),
            "freezes": {k for k in h["freezes"] if ok(k)} if isinstance(h.get("freezes"), list) else set()}


def paused_on(h: dict, d: date) -> bool:
    k = d.isoformat()
    return bool(h["pauseFrom"]) and k >= h["pauseFrom"] and (not h["pauseTo"] or k <= h["pauseTo"])


def due_on(h: dict, d: date) -> bool:
    return not paused_on(h, d) and d.isoformat() not in h["freezes"] and (h["kind"] == "weekly" or (d.weekday() + 1) % 7 in h["weekdays"])


def week_start(d: date, sunday: bool) -> date:
    return d - timedelta(days=(d.weekday() + 1) % 7 if sunday else d.weekday())


def week_count(days: set, ws: date) -> int:
    return sum((ws + timedelta(days=i)).isoformat() in days for i in range(7))


def streak(h: dict, days: set, today: date, sunday: bool) -> int:
    """Daily: due days in a row done (an unticked today doesn't break it). Weekly: weeks in a row that reached the target."""
    if h["kind"] == "weekly":
        ws = week_start(today, sunday)
        n = 1 if week_count(days, ws) >= h["perWeek"] else 0
        for _ in range(5000):
            ws -= 7 * DAY
            if any(paused_on(h, ws + timedelta(days=i)) for i in range(7)):
                continue
            if week_count(days, ws) < h["perWeek"]:
                break
            n += 1
            if n > 600:
                break
        return n
    n, d = 0, today if today.isoformat() in days else today - DAY
    for _ in range(3660):
        if due_on(h, d):
            if d.isoformat() not in days:
                break
            n += 1
        d -= DAY
    return n


def rate(h: dict, days: set, today: date, n: int = 30) -> int:
    due, got = 0, 0
    for i in range(n):
        d = today - timedelta(days=i)
        if h["kind"] == "daily" and not due_on(h, d):
            continue
        due += 1
        got += d.isoformat() in days
    if h["kind"] == "weekly":
        return min(100, _round(got / (h["perWeek"] * (n / 7)) * 100))
    return _round(got / due * 100) if due else 0


def _of(data: dict[str, str], key: str, hid: str, kind: type):
    m = js(data.get(key), {})
    v = m.get(hid) if isinstance(m, dict) else None
    return v if isinstance(v, kind) else kind()


def state_of(h: dict, days: set, today: date, sunday: bool) -> str:
    if today.isoformat() in days:
        return "done"
    if paused_on(h, today):
        return "paused"
    if not due_on(h, today):
        return "not_due"
    return "week_done" if h["kind"] == "weekly" and week_count(days, week_start(today, sunday)) >= h["perWeek"] else "todo"


# ---------- changes made in Home Assistant (they edit this person's saved data: { key: string }) ----------
def press(data: dict[str, str], act: dict, by: str, now_ms: int, new_id: str) -> bool:
    today = datetime.fromtimestamp(now_ms / 1000, act["tz"]).date().isoformat()
    h = next((c for c in (clean(x) for x in js(data.get(LIST_KEY), [])) if c and c["id"] == act["habit"]), None)
    if h is None:
        raise ValueError("That habit isn't in Home Assistant any more")
    done, counts = js(data.get(DONE), {}), js(data.get(COUNTS), {})
    days = done.setdefault(h["id"], [])
    if h["target"]:   # a counted habit: one more, or straight to its target; reaching it ticks the day
        mine = counts.setdefault(h["id"], {})
        n = int(_num(mine.get(today)))
        to = n + 1 if act["do"] == "plus" else max(n, h["target"])
        if to == n and today in days:
            return False
        mine[today] = to
        if to >= h["target"] and today not in days:
            days.append(today)
        data[COUNTS] = json.dumps(counts, ensure_ascii=False)
    elif today in days:
        return False
    else:
        days.append(today)
    data[DONE] = json.dumps(done, ensure_ascii=False)
    return True


def share_codes(data: dict[str, str]) -> dict[str, str]:
    return _share_codes(data, APP)


def from_shared(item: dict, item_id: str) -> dict[str, str]:
    return {LIST_KEY: json.dumps([dict(item, id=item_id)])}


def _emit(ents: list[dict], now: datetime, out: Parsed, app_name: str | None) -> None:
    out.add_device(Device(APP, app_name or NAME, NAME))
    today, left = now.date(), {}
    owners = {e["people"][0]: e["owner"] for e in ents if e["people"]}
    for e in ents:
        h = clean(e["item"])
        if h is None:
            continue
        pk, data = e["people"][0] if e["people"] else None, e["data"]
        dev = f"{APP}.{pk}" if pk else APP
        if pk and dev not in out.devices:
            same = list(owners.values()).count(e["owner"]) > 1
            out.add_device(Device(dev, f"{e['owner']}'s habits" + (f" ({pk[:4]})" if same else ""), "Habits", via=APP))
        days, sunday = set(d for d in _of(data, DONE, h["id"], list) if isinstance(d, str)), js(data.get(WEEK), "mon") == "sun"
        st, key, ph = state_of(h, days, today, sunday), e["key"], {"habit": h["name"]}
        weekly = h["kind"] == "weekly"
        attrs = {"group": h["group"] or None, "remind_at": h["remind"] or None, "last_30_days": rate(h, days, today),
                 **({"this_week": week_count(days, week_start(today, sunday)), "times_a_week": int(h["perWeek"])} if weekly else {}), **who(e)}
        out.add(Thing(f"{key}.today", dev, SENSOR, ENUM, "habit_today", st, ph, attrs, "mdi:checkbox-marked-circle-outline", STATES))
        out.add(Thing(f"{key}.streak", dev, SENSOR, COUNT, "habit_streak", streak(h, days, today, sunday), ph, {"counted_in": "weeks" if weekly else "days"}, "mdi:fire"))
        if h["target"]:
            n = int(_num(_of(data, COUNTS, h["id"], dict).get(today.isoformat())))
            out.add(Thing(f"{key}.count", dev, SENSOR, COUNT, "habit_count", n, ph, {"target": h["target"], "unit": h["unit"] or None}, "mdi:counter"))
        if e["target"]:
            act = {"target": ["link", pk, APP, None], "habit": h["id"], "tz": now.tzinfo}
            out.add(Thing(f"{key}.done", dev, BUTTON, PRESS, "habit_done", None, ph, {}, "mdi:check-circle-outline", app=APP, data=dict(act, do="done")))
            if h["target"]:
                out.add(Thing(f"{key}.plus", dev, BUTTON, PRESS, "habit_plus", None, ph, {}, "mdi:plus-circle-outline", app=APP, data=dict(act, do="plus")))
        left.setdefault(dev, []).extend([h["name"]] if st == "todo" else [])
    for dev, names in left.items():
        out.add(Thing(f"{dev}.left", dev, SENSOR, COUNT, "habits_left", len(names), {}, {"habits": names}, "mdi:format-list-checks"))


def parse(data: dict[str, str], shared: dict[str, dict], now: datetime, out: Parsed, app_name: str | None = None) -> None:
    _emit(single(APP, LIST_KEY, data, shared), now, out, app_name)


def parse_people(people, refs, shared_items, now, out, app_name=None) -> None:
    _emit(household(APP, LIST_KEY, people, refs, shared_items), now, out, app_name)
