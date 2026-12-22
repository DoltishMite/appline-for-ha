"""Medline (medicines and appointments) -> devices and entities. Pure Python.

Saved data (web/medline/meds.html "data"): medline_meds_v1 [{ id, name, icon, dose, times ['HH:MM'], days [0-6, Sunday 0; [] = every day],
every (N days from start), start, end, prn (when needed: no set times), stock, per (taken each dose), lead (days' notice for a repeat),
ordered, paused, was: [{ to, times, days, every, start, prn }] (the schedule it had until then) }], medline_log_v1 [{ id, med, day,
time ('' when needed), t (ms), st: taken | skipped }] (halink.js sends the last five weeks of the ticked medicines), medline_appts_v1
[{ id, title, icon, date, time, where, note, done }], medline_options_v1 { late (minutes) }. The "how you feel" diary is never sent.
sched_on() / on_day() / log_of() / state_of() / per_day() / supply() port the functions of the same names; take() its take, take_prn()
its takePrn. Keep them the same.
A dose is only ever recorded for a time that's due or late now: pressing Taken twice, or with nothing due, records nothing and says so.
Devices: "Medline" (the app) and one per medicine. Medline has no sharing, so everything is one person's.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, tzinfo

from .common import at, household, js, share_codes as _share_codes, single, who, ymd
from .model import BINARY, BUTTON, CALENDAR, COUNT, DAYS, ENUM, EVENTS, PRESS, PROBLEM, SENSOR, TIMESTAMP, Device, Event, Parsed, Thing

APP, NAME = "medline", "Medline"
LIST_KEY, LOG, APPTS, OPTS = "medline_meds_v1", "medline_log_v1", "medline_appts_v1", "medline_options_v1"
STATES = ["late", "due", "later", "done", "none"]
HOUR = 3600


def _num(v) -> float | None:
    """A saved number (or number as text), else None: as the app's isNaN checks."""
    if isinstance(v, bool) or v is None or v == "":
        return None
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


def _int(v, default: int) -> int:
    n = _num(v)
    return int(n) if n else default


def _tidy(n: float) -> int | float:
    return int(n) if n == int(n) else n


def late_after(data: dict[str, str]) -> int:
    o = js(data.get(OPTS), {})
    return _int(o.get("late") if isinstance(o, dict) else None, 60)


def log_list(data: dict[str, str]) -> list[dict]:
    v = js(data.get(LOG), [])
    return [x for x in v if isinstance(x, dict) and x.get("id")] if isinstance(v, list) else []


def sched_on(m: dict, day: str) -> dict:
    was = m.get("was") if isinstance(m.get("was"), list) else []
    return next((w for w in was if isinstance(w, dict) and day <= str(w.get("to") or "")), m)


def times_on(m: dict, day: str) -> list[str]:
    return sorted(t for t in sched_on(m, day).get("times") or [] if isinstance(t, str))


def on_day(m: dict, day: str) -> bool:
    s = sched_on(m, day)
    if m.get("paused") or s.get("prn"):
        return False
    if m.get("start") and day < m["start"]:
        return False
    if m.get("end") and day > m["end"]:
        return False
    d = ymd(day)
    if s.get("days") and (d.weekday() + 1) % 7 not in s["days"]:
        return False
    every = _int(s.get("every"), 1)
    return not (every > 1 and ymd(s.get("start")) and (d - ymd(s["start"])).days % every)


def log_of(m: dict, log: list[dict], day: str, time: str, today: str) -> dict | None:
    its = [x for x in log if x.get("med") == m["id"] and x.get("day") == day]
    hit = next((x for x in its if x.get("time") == time), None)
    if hit or day >= today:
        return hit
    times = times_on(m, day)
    still = [t for t in times if not any(x.get("time") == t for x in its)]
    spare = sorted((x for x in its if x.get("time") and x["time"] not in times), key=lambda x: x["time"])
    i = still.index(time) if time in still else -1
    return spare[i] if 0 <= i < len(spare) else None


def state_of(m: dict, log: list[dict], day: str, time: str, now: datetime, late: int) -> str:
    """taken | skipped | late | due (from an hour before) | later"""
    x = log_of(m, log, day, time, now.date().isoformat())
    if x:
        return x.get("st") or "taken"
    t, n = at(ymd(day), time or "09:00", now.tzinfo).timestamp(), now.timestamp()
    return "later" if n < t - HOUR else "due" if n <= t + late * 60 else "late"


def per_day(m: dict, log: list[dict], now: datetime) -> float:
    per = _num(m.get("per")) or 1
    if m.get("prn"):
        since = (now.timestamp() - 28 * 86400) * 1000
        n = sum(1 for x in log if x.get("med") == m["id"] and x.get("st") == "taken" and (_num(x.get("t")) or 0) > since)
        return n / 28 * per if n else 0
    wk = len(m["days"]) / 7 if m.get("days") else 1
    return len(m.get("times") or []) * wk / max(1, _int(m.get("every"), 1)) * per


def supply(m: dict, log: list[dict], now: datetime) -> dict | None:
    """{ left (days), run_out, order_by, stock, state: out | low | ok }, None when its stock isn't counted."""
    stock = _num(m.get("stock"))
    if stock is None:
        return None
    pd, today = per_day(m, log, now), now.date()
    if not pd:
        return {"left": None, "run_out": None, "order_by": None, "stock": stock, "state": "out" if stock <= 0 else "ok"}
    left = math.floor(stock / pd)
    if left > 36500:
        return {"left": left, "run_out": None, "order_by": None, "stock": stock, "state": "ok"}
    lead = _num(m.get("lead"))
    run_out = today + timedelta(days=left)
    order_by = run_out - timedelta(days=int(7 if lead is None else lead))
    if m.get("end") and run_out.isoformat() > m["end"]:
        return {"left": left, "run_out": run_out.isoformat(), "order_by": None, "stock": stock, "state": "ok"}
    return {"left": left, "run_out": run_out.isoformat(), "order_by": order_by.isoformat(), "stock": stock,
            "state": "out" if stock <= 0 else "low" if order_by <= today else "ok"}


def slots(m: dict, log: list[dict], day: str, now: datetime, late: int) -> list[dict]:
    return [{"time": t, "state": state_of(m, log, day, t, now, late)} for t in times_on(m, day)] if on_day(m, day) else []


def next_dose(m: dict, log: list[dict], now: datetime, late: int) -> datetime | None:
    """The first dose not yet taken or skipped, from today (a late one is in the past), looking up to a year ahead."""
    for i in range(367):
        day = (now.date() + timedelta(days=i)).isoformat()
        if m.get("end") and day > m["end"]:
            return None
        for s in slots(m, log, day, now, late):
            if s["state"] not in ("taken", "skipped"):
                return at(ymd(day), s["time"], now.tzinfo)
    return None


# ---------- changes made in Home Assistant (they edit this person's saved data: { key: string }) ----------
def _use_stock(m: dict) -> None:
    stock = _num(m.get("stock"))
    if stock is not None:
        m["stock"] = _tidy(max(0, stock - (_num(m.get("per")) or 1)))


def press(data: dict[str, str], act: dict, by: str, now_ms: int, new_id: str) -> bool:
    tz: tzinfo = act["tz"]
    now = datetime.fromtimestamp(now_ms / 1000, tz)
    today, log, meds = now.date().isoformat(), js(data.get(LOG), []), js(data.get(LIST_KEY), [])
    m = next((x for x in meds if isinstance(x, dict) and x.get("id") == act["med"]), None)
    if m is None:
        raise ValueError("That medicine isn't in Home Assistant any more")
    name, do = m.get("name") or "That medicine", act["do"]
    if do == "ordered":
        if m.get("ordered"):
            return False
        m["ordered"] = today
    elif do == "took":
        if not m.get("prn"):
            raise ValueError(f"{name} has set times: use its Taken button")
        log.append({"id": new_id, "med": m["id"], "day": today, "time": "", "t": now_ms, "st": "taken"})
        _use_stock(m)
    else:
        now_due = [s for s in slots(m, log, today, now, late_after(data)) if s["state"] in ("late", "due")]
        if not now_due:
            raise ValueError(f"No dose of {name} is due now, so nothing was recorded")
        log.append({"id": new_id, "med": m["id"], "day": today, "time": now_due[0]["time"], "t": now_ms, "st": "skipped" if do == "skip" else "taken"})
        if do == "taken":
            _use_stock(m)
    data[LOG], data[LIST_KEY] = json.dumps(log, ensure_ascii=False), json.dumps(meds, ensure_ascii=False)
    return True


def share_codes(data: dict[str, str]) -> dict[str, str]:
    return _share_codes(data, APP)


def from_shared(item: dict, item_id: str) -> dict[str, str]:
    return {LIST_KEY: json.dumps([dict(item, id=item_id)])}


def _emit(ents: list[dict], appts: list[dict], now: datetime, out: Parsed, app_name: str | None) -> None:
    out.add_device(Device(APP, app_name or NAME, NAME))
    names = [str(e["item"].get("name") or "Medicine") for e in ents]
    today, tz, due, late_, cal, logs = now.date().isoformat(), now.tzinfo, [], [], [], {}
    for e in ents:
        m, dev, data = e["item"], e["key"], e["data"]
        log, late = logs.setdefault(id(data), log_list(data)), late_after(data)
        name = str(m.get("name") or "Medicine")
        if names.count(name) > 1:
            name += f" ({e['owner']})" if e["owner"] else f" ({m['dose']})" if m.get("dose") else ""
        out.add_device(Device(dev, name, "Medicine", via=APP))
        info = {"dose": m.get("dose") or None, "paused": bool(m.get("paused")), "note": m.get("note") or None, **who(e)}
        taken = [x for x in log if x.get("med") == m["id"] and x.get("st") == "taken" and _num(x.get("t"))]
        last = max((_num(x["t"]) for x in taken), default=None)
        last_at = datetime.fromtimestamp(last / 1000, tz) if last else None
        act = {"target": ["link", e["people"][0], APP, None], "med": m["id"], "tz": tz} if e["target"] else None

        def button(key: str, tk: str, do: str, icon: str) -> None:
            if act:
                out.add(Thing(f"{dev}.{key}", dev, BUTTON, PRESS, tk, None, {}, {}, icon, app=APP, data=dict(act, do=do)))

        out.add(Thing(f"{dev}.last", dev, SENSOR, TIMESTAMP, "med_last", last_at, {}, {}, "mdi:history"))
        if m.get("prn"):
            day_ago = (now.timestamp() - 86400) * 1000
            out.add(Thing(f"{dev}.count", dev, SENSOR, COUNT, "med_count", sum(1 for x in taken if _num(x["t"]) > day_ago), {}, info, "mdi:pill"))
            button("took", "med_took", "took", "mdi:pill")
        else:
            ss = slots(m, log, today, now, late)
            left = [s for s in ss if s["state"] in ("late", "due", "later")]
            state = "none" if not ss else "done" if not left else min((s["state"] for s in left), key=STATES.index)
            out.add(Thing(f"{dev}.status", dev, SENSOR, ENUM, "med_status", state, {},
                          {"today": [f"{s['time']} {s['state']}" for s in ss], "taken_today": sum(s["state"] == "taken" for s in ss), "doses_today": len(ss), **info},
                          "mdi:pill", STATES))
            out.add(Thing(f"{dev}.next", dev, SENSOR, TIMESTAMP, "med_next", next_dose(m, log, now, late), {}, {}, "mdi:clock-outline"))
            button("taken", "med_taken", "taken", "mdi:check-circle-outline")
            button("skip", "med_skip", "skip", "mdi:debug-step-over")
            for s in ss:
                if s["state"] in ("late", "due"):
                    row = {"medicine": str(m.get("name") or "Medicine"), "time": s["time"], "dose": m.get("dose") or None, **who(e)}
                    due.append(row)
                    if s["state"] == "late":
                        late_.append(row)
        sup = supply(m, log, now)
        if sup:
            out.add(Thing(f"{dev}.left", dev, SENSOR, DAYS, "med_left", sup["left"], {},
                          {"stock": _tidy(sup["stock"]), "runs_out": sup["run_out"], "order_by": sup["order_by"], "state": sup["state"],
                           "ordered": m.get("ordered") or None}, "mdi:package-variant"))
            out.add(Thing(f"{dev}.low", dev, BINARY, PROBLEM, "med_low", sup["state"] in ("out", "low") and not m.get("ordered") and not m.get("paused"), {}, {}))
            button("ordered", "med_ordered", "ordered", "mdi:cart-check")
        cal.append({"med": m, "log": [x for x in log if x.get("med") == m["id"]], "name": name, "late": late,
                    "order_by": sup["order_by"] if sup and not m.get("ordered") and not m.get("paused") else None})
    if ents:
        out.add(Thing(f"{APP}.due", APP, SENSOR, COUNT, "meds_due", len(due), {}, {"doses": due}, "mdi:pill-multiple"))
        out.add(Thing(f"{APP}.late", APP, BINARY, PROBLEM, "meds_late", bool(late_), {}, {"doses": late_}))
    ahead = sorted((a for a in appts if ymd(a["item"].get("date")) and not a["item"].get("done") and a["item"]["date"] >= today),
                   key=lambda a: (a["item"]["date"], a["item"].get("time") or "99:99"))
    if appts:
        n = ahead[0] if ahead else None
        out.add(Thing(f"{APP}.appointment", APP, SENSOR, DAYS, "med_appointment", (ymd(n["item"]["date"]) - now.date()).days if n else None, {},
                      {"title": n["item"].get("title"), "date": n["item"]["date"], "time": n["item"].get("time") or None,
                       "where": n["item"].get("where") or None, **who(n)} if n else {}, "mdi:stethoscope"))
    out.add(Thing(f"{APP}.calendar", APP, CALENDAR, EVENTS, "med_calendar", None, icon="mdi:pill", app=APP,
                  data={"meds": cal, "appts": [dict(a["item"], _who=a.get("owner")) for a in appts]}))


def parse(data: dict[str, str], shared: dict[str, dict], now: datetime, out: Parsed, app_name: str | None = None) -> None:
    _emit(single(APP, LIST_KEY, data, shared), single(APP, APPTS, data, {}), now, out, app_name)


def parse_people(people, refs, shared_items, now, out, app_name=None) -> None:
    _emit(household(APP, LIST_KEY, people, refs, shared_items), household(APP, APPTS, people, refs, shared_items), now, out, app_name)


def events(data: dict, start: datetime, end: datetime, now: datetime, daily: bool = True) -> list[Event]:
    """Doses at their times (daily: Configure's daily routines; ✓ taken, ⏭ skipped), when-needed ones as they were taken, the day to order
    more by, and appointments. Doses go back five weeks (what's sent) and up to 60 days on."""
    tz, today, out = now.tzinfo, now.date(), []
    first, last = start.astimezone(tz).date(), end.astimezone(tz).date()
    for x in data.get("meds") or []:
        m, log = x["med"], x["log"]
        label = f"{m.get('icon') or '💊'} {x['name']}"
        if daily:
            d = max(first, today - timedelta(days=35))
            while d <= min(last, today + timedelta(days=60)):
                day = d.isoformat()
                for s in slots(m, log, day, now, x["late"]):
                    t = at(d, s["time"], tz)
                    if t and start <= t < end:
                        mark = {"taken": "✓ ", "skipped": "⏭ "}.get(s["state"], "")
                        out.append(Event(f"{m['id']}-{day}-{s['time']}", mark + label, t, t + timedelta(minutes=15), str(m.get("dose") or "")))
                d += timedelta(days=1)
            for e in log:
                t = datetime.fromtimestamp(_num(e["t"]) / 1000, tz) if not e.get("time") and _num(e.get("t")) else None
                if t and start <= t < end:
                    out.append(Event(f"{e['id']}", "✓ " + label, t, t + timedelta(minutes=15), str(m.get("dose") or "")))
        o = ymd(x.get("order_by"))
        if o and first <= max(o, today) <= last:
            o = max(o, today)
            out.append(Event(f"{m['id']}-order", f"📝 Order more {x['name']}", o, o + timedelta(days=1)))
    for a in data.get("appts") or []:
        d = ymd(a.get("date"))
        if not d or not first <= d <= last:
            continue
        title = f"{'✓ ' if a.get('done') else ''}{a.get('icon') or '🩺'} {a.get('title') or 'Appointment'}" + (f" ({a['_who']})" if a.get("_who") else "")
        t = at(d, a["time"], tz) if a.get("time") else None
        out.append(Event(str(a.get("id")), title, t or d, t + timedelta(hours=1) if t else d + timedelta(days=1),
                         "\n".join(str(v) for v in (a.get("where"), a.get("note")) if v)))
    key = lambda e: e.start if isinstance(e.start, datetime) else datetime.combine(e.start, datetime.min.time(), tzinfo=tz)
    return sorted(out, key=key)
