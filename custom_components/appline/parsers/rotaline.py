"""Rotaline (chore rotas) -> devices and entities. Pure Python.

Saved data (web/rotaline/chores.html): rotaline_rotas_v1 [{ id, name, people: [{ id, name, away: [{ from, to }], reward: { per (pence a
point), treat, at } }], chores: [{ id, name, every (days), rota: [person id], start, last: { date, by } | null, turn, points (1-5),
swapFor, bins }], log: [{ chore, by, date, skip, pts, cover }] }]; rotaline_week_v1 "mon" | "sun" (halink.js: the day weeks start).
due() / turn() / week_plan() port due, turn and weekPlan; finish() its finishChore, skip() its Skip button. Keep them the same.
A chore that follows Binline's bin days (bins) is due the evening before the next collection, as in the app: the days come from the
Binline data the same person sends (WITH, parsers/__init__.py); if they don't send any, it's every N days.
Done says who did it: the person in the rota with the Home Assistant user's name (or a name linked in Who's who), else whose turn it was.
Devices: "Rotaline" (the app) and one per rota.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from . import binline
from .common import household, items_of, js, share_codes as _share_codes, single, who, ymd
from .model import BINARY, BUTTON, CALENDAR, COUNT, DAYS, EVENTS, PRESS, PROBLEM, SENSOR, TEXT, Device, Event, Parsed, Thing

APP, NAME = "rotaline", "Rotaline"
LIST_KEY, WEEK = "rotaline_rotas_v1", "rotaline_week_v1"
WITH = ("binline",)


def _plus(s: str, n: int) -> str:
    return (ymd(s) + timedelta(days=n)).isoformat()


def _between(a: str, b: str) -> int:
    return (ymd(b) - ymd(a)).days


def _list(o: dict, k: str) -> list[dict]:
    v = o.get(k)
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def every(c: dict) -> int:
    try:
        return max(1, int(c.get("every") or 7))
    except (TypeError, ValueError):
        return 7


def points(x: dict, k: str = "points") -> int | float:
    v = x.get(k)
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and v else 1


def last(c: dict) -> dict | None:
    l = c.get("last")
    return l if isinstance(l, dict) and ymd(l.get("date")) else None


def person(r: dict, pid) -> dict | None:
    return next((p for p in _list(r, "people") if p.get("id") == pid), None) if pid else None


def rota_of(r: dict, c: dict) -> list[str]:
    return [p for p in c.get("rota") or [] if person(r, p)]


def bin_day(c: dict, bins: list[dict]) -> dict | None:
    """The collection a "follows the bins" chore is for: the first whose evening before is after it was last done."""
    after = last(c)["date"] if last(c) else ""
    return next((b for b in bins if _plus(b["day"], -1) > after), None) if c.get("bins") else None


def due(c: dict, today: str, bins: list[dict]) -> str:
    b = bin_day(c, bins)
    if b:
        return _plus(b["day"], -1)
    if last(c):
        return _plus(last(c)["date"], every(c))
    return c["start"] if ymd(c.get("start")) else today


def away_on(r: dict, pid: str, day: str) -> bool:
    return any(str(a.get("from")) <= day <= str(a.get("to")) for a in _list(person(r, pid) or {}, "away"))


def here_from(r: dict, rota: list[str], i: int, day: str) -> str:
    return next((p for p in (rota[(i + k) % len(rota)] for k in range(len(rota))) if not away_on(r, p, day)), rota[i % len(rota)])


def turn(r: dict, c: dict, today: str, bins: list[dict]) -> str | None:
    rota = rota_of(r, c)
    if not rota:
        return None
    d = max(due(c, today, bins), today)
    if c.get("turn") in rota:
        return here_from(r, rota, rota.index(c["turn"]) + 1, d) if away_on(r, c["turn"], d) else c["turn"]
    if last(c) and last(c).get("by") in rota:
        return here_from(r, rota, rota.index(last(c)["by"]) + 1, d)
    return here_from(r, rota, 0, d)


def week_plan(r: dict, frm: str, today: str, bins: list[dict], days: int = 7, cap: int = 60) -> list[dict]:
    """[{ day, chore (its saved object), who (person id or None) }] from frm for `days`, each chore's turns going round."""
    end, out = _plus(frm, days - 1), []
    for c in _list(r, "chores"):
        rota, w = rota_of(r, c), turn(r, c, today, bins)
        x, i = due(c, today, bins), rota.index(w) if w in rota else -1
        for k in range(cap):
            if x > end:
                break
            day = (frm if k == 0 and frm == today else None) if x < frm else x
            if day:
                p = here_from(r, rota, i, day) if i >= 0 else None
                out.append({"day": day, "chore": c, "who": p})
                if p:
                    i = rota.index(p) + 1
            x = _plus(x, every(c))
    return sorted(out, key=lambda o: o["day"])   # (stable: the chores' order within a day)


# ---------- changes made in Home Assistant ----------
def finish(r: dict, c: dict, by: str | None, today: str) -> None:
    swap = c.get("swapFor") if c.get("swapFor") in (c.get("rota") or []) else None
    e = {"chore": c["id"], "by": by, "date": today}
    if points(c) != 1:
        e["pts"] = points(c)
    if swap and swap != by:
        e["cover"] = swap
    r.setdefault("log", []).append(e)
    c["last"], c["turn"] = {"date": today, "by": swap or by}, None
    c.pop("swapFor", None)


def skip(r: dict, c: dict, today: str, bins: list[dict]) -> None:
    r.setdefault("log", []).append({"chore": c["id"], "by": turn(r, c, today, bins), "date": today, "skip": True})
    c["last"] = {"date": today, "by": c["last"].get("by") if last(c) else None}
    c["turn"] = turn(r, c, today, bins) or c.get("turn")


def press(r: dict, act: dict, by: str, now_ms: int, new_id: str) -> bool:
    today = datetime.fromtimestamp(now_ms / 1000, act["tz"]).date().isoformat()
    c = next((x for x in _list(r, "chores") if x.get("id") == act["chore"]), None)
    if c is None:
        raise ValueError("That chore isn't in the rota any more")
    if last(c) and last(c)["date"] >= today:
        return False   # already done or skipped today (a second press)
    if act["do"] == "skip":
        if due(c, today, act["bins"]) > today:
            raise ValueError(f"{c.get('name') or 'That chore'} isn't due yet, so there's nothing to skip")
        skip(r, c, today, act["bins"])
        return True
    names = [n.strip().lower() for n in act.get("names") or [by] if isinstance(n, str)]
    did = next((p["id"] for n in names for p in _list(r, "people") if str(p.get("name") or "").strip().lower() == n), None)
    finish(r, c, did or turn(r, c, today, act["bins"]), today)
    return True


def share_codes(data: dict[str, str]) -> dict[str, str]:
    return _share_codes(data, APP)


def from_shared(item: dict, item_id: str) -> dict[str, str]:
    return {LIST_KEY: json.dumps([dict(item, id=item_id)])}


def bin_days(data: dict[str, str], now: datetime) -> list[dict]:
    """The next six weeks' collections from this person's Binline, [{ day, bins }] (what Binline shares with Rotaline in the app)."""
    bins = [b for b in (binline.clean(x, now.date()) for x in items_of(data, binline.LIST_KEY)) if b]
    changes, hols = js(data.get(binline.CHANGES), []), js(data.get(binline.HOLS), None)
    if not bins:
        return []
    cs = binline.collections(bins, changes if isinstance(changes, list) else [], binline.options(data), hols if isinstance(hols, dict) else None, now.date(), 42, now.tzinfo)
    return [{"day": c["date"].isoformat(), "bins": [str(b.get("name")) for b in c["bins"]]} for c in cs]


def _emit(ents: list[dict], now: datetime, out: Parsed, app_name: str | None) -> None:
    out.add_device(Device(APP, app_name or NAME, NAME))
    names, today, cal, binsets = [str(e["item"].get("name") or "Rota") for e in ents], now.date().isoformat(), [], {}
    for e in ents:
        r, dev = e["item"], e["key"]
        bins = binsets.setdefault(id(e["data"]), None) or bin_days(e["data"], now)
        binsets[id(e["data"])] = bins
        rname = str(r.get("name") or "Rota")
        if names.count(rname) > 1:
            rname += f" ({e['owner']})" if e["owner"] else " (shared)"
        out.add_device(Device(dev, rname, "Rota", via=APP))
        chores, people = [c for c in _list(r, "chores") if isinstance(c.get("id"), str)], [p for p in _list(r, "people") if isinstance(p.get("id"), str)]
        pname = lambda pid: str((person(r, pid) or {}).get("name") or "Anyone")
        now_due, late, theirs = [], [], {}
        for c in chores:
            d, w = due(c, today, bins), turn(r, c, today, bins)
            n, cname, l = _between(today, d), str(c.get("name") or "Chore"), last(c)
            b = bin_day(c, bins)
            if n <= 0:
                now_due.append(f"{cname} ({pname(w)})")
                theirs.setdefault(w, []).append(cname)
            if n < 0:
                late.append(cname)
            attrs = {"rota": r.get("name"), "date": d, "state": "late" if n < 0 else "today" if n == 0 else "later", "turn": pname(w), "every_days": every(c),
                     "points": points(c), "last_done": l["date"] if l else None, "done_by": pname(l["by"]) if l and person(r, l.get("by")) else None,
                     **({"bins": b["bins"]} if b else {}), **who(e)}
            ph = {"chore": cname}
            out.add(Thing(f"{dev}.{c['id']}.days", dev, SENSOR, DAYS, "chore_days", n, ph, attrs, "mdi:broom"))
            out.add(Thing(f"{dev}.{c['id']}.turn", dev, SENSOR, TEXT, "chore_turn", pname(w), ph, {}, "mdi:account-arrow-right"))
            if e["target"]:
                act = {"target": e["target"], "chore": c["id"], "tz": now.tzinfo, "bins": bins}
                out.add(Thing(f"{dev}.{c['id']}.done", dev, BUTTON, PRESS, "chore_done", None, ph, {}, "mdi:check-circle-outline", app=APP, data=dict(act, do="done")))
                out.add(Thing(f"{dev}.{c['id']}.skip", dev, BUTTON, PRESS, "chore_skip", None, ph, {}, "mdi:debug-step-over", app=APP, data=dict(act, do="skip"), enabled=False))
        out.add(Thing(f"{dev}.due", dev, SENSOR, COUNT, "chores_due", len(now_due), {}, {"chores": now_due}, "mdi:broom"))
        out.add(Thing(f"{dev}.late", dev, BINARY, PROBLEM, "chores_late", bool(late), {}, {"chores": late}))
        # each person: what they've done this month (points once any chore is worth more than one), and this week's reward
        log = [x for x in _list(r, "log") if not x.get("skip") and ymd(x.get("date"))]
        with_pts = any(points(c) != 1 for c in chores)
        wd = now.date().weekday()
        first = _plus(today, -((wd + 1) % 7 if js(e["data"].get(WEEK), "mon") == "sun" else wd))
        for p in people:
            mine = [x for x in log if x.get("by") == p["id"]]
            month = [x for x in mine if x["date"][:7] == today[:7]]
            week = sum(points(x, "pts") for x in mine if first <= x["date"] <= _plus(first, 6))
            pts = sum(points(x, "pts") for x in month)
            rw = p.get("reward") if isinstance(p.get("reward"), dict) else {}
            attrs = {"person": p.get("name"), "chores_done": len(month), "points": pts, "points_this_week": week, "due_now": theirs.get(p["id"], []), "away": away_on(r, p["id"], today)}
            if rw.get("per"):
                attrs["earned_this_week"] = round(week * points(rw, "per") / 100, 2)
            if rw.get("treat") and rw.get("at"):
                attrs |= {"treat": rw["treat"], "treat_at": rw["at"], "treat_earned": week >= points(rw, "at")}
            out.add(Thing(f"{dev}.person.{p['id']}", dev, SENSOR, COUNT, "chore_person", pts if with_pts else len(month), {"name": str(p.get("name") or "Someone")}, attrs, "mdi:account-star"))
        cal.append({"rota": r, "name": rname if len(ents) > 1 else "", "bins": bins})
    out.add(Thing(f"{APP}.calendar", APP, CALENDAR, EVENTS, "chore_calendar", None, icon="mdi:broom", app=APP, data={"rotas": cal}))


def parse(data: dict[str, str], shared: dict[str, dict], now: datetime, out: Parsed, app_name: str | None = None) -> None:
    _emit(single(APP, LIST_KEY, data, shared), now, out, app_name)


def parse_people(people, refs, shared_items, now, out, app_name=None) -> None:
    _emit(household(APP, LIST_KEY, people, refs, shared_items), now, out, app_name)


def events(data: dict, start: datetime, end: datetime, now: datetime, daily: bool = True) -> list[Event]:
    """What's coming and whose turn (up to 120 days on), and what was done, by whom. daily=False leaves out everyday chores."""
    tz, today, out = now.tzinfo, now.date().isoformat(), []
    a, b = start.astimezone(tz).date().isoformat(), end.astimezone(tz).date().isoformat()
    for x in data.get("rotas") or []:
        r = x["rota"]
        tail = f" · {x['name']}" if x["name"] else ""
        by_id = {c.get("id"): c for c in _list(r, "chores")}
        for p in week_plan(r, today, today, x["bins"], min(120, max(0, _between(today, b) + 1)), 130) if b >= today else []:
            c = p["chore"]
            if a <= p["day"] <= b and (daily or every(c) > 1):
                w, d = person(r, p["who"]), ymd(p["day"])
                out.append(Event(f"{c.get('id')}-{p['day']}", f"🧹 {c.get('name') or 'Chore'}" + (f" ({w.get('name')})" if w else "") + tail, d, d + timedelta(days=1)))
        for i, l in enumerate(_list(r, "log")):
            c = by_id.get(l.get("chore"))
            if c and not l.get("skip") and ymd(l.get("date")) and a <= l["date"] <= b and (daily or every(c) > 1):
                w, d = person(r, l.get("by")), ymd(l["date"])
                out.append(Event(f"done-{c.get('id')}-{l['date']}-{i}", f"✓ {c.get('name') or 'Chore'}" + (f" ({w.get('name')})" if w else "") + tail, d, d + timedelta(days=1)))
    return sorted(out, key=lambda e: e.start)
