"""Leaveline (annual leave) -> devices and entities. Pure Python, read-only.

Saved data (web/leaveline/leave.html): leaveline_entries_v1 [{ id, from, to, halfStart, halfEnd, type (holiday | toil | sick | other),
status (approved | requested | planned) }], leaveline_toil_v1 [{ id, days }] (time off in lieu earned), leaveline_options_v1 { yearStart
'MM-DD', allowance, carry, bought, bankIncluded, division, workdays [0-6, Sunday 0], countRequested, countPlanned, carryAuto, carryMax },
leaveline_bank_holidays_v1 { at, d: gov.uk's bank-holidays.json }. halink.js never sends sick days, notes, or other people's time off.
days_of(), year_range(), carry_for() and totals() port daysOf, yearRange, carryFor and totals. Keep them the same.
Devices: "Leaveline" (the app) and one per person, "<name>'s leave".
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any

from .common import js, ymd
from .model import BINARY, CALENDAR, DAYS, EVENTS, SENSOR, Device, Event, Parsed, Thing

APP, NAME = "leaveline", "Leaveline"
LIST_KEY, TOIL, OPTS, HOLS = "leaveline_entries_v1", "leaveline_toil_v1", "leaveline_options_v1", "leaveline_bank_holidays_v1"
DEFAULTS = {"yearStart": "01-01", "allowance": 25, "carry": 0, "bought": 0, "bankIncluded": False, "division": "england-and-wales",
            "workdays": [1, 2, 3, 4, 5], "countRequested": True, "countPlanned": False, "carryAuto": False, "carryMax": 5}
TYPES = {"holiday": "Holiday", "toil": "Time off in lieu", "other": "Time off"}
DAY = timedelta(days=1)


def _num(v: Any) -> float:
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


def _tidy(n: float) -> float | int:
    """As nice(): two decimals at most, whole numbers without any."""
    n = round(n, 2)
    return int(n) if n == int(n) else n


class Leave:
    """One person's saved values, with the page's sums."""

    def __init__(self, data: dict[str, str], today: date) -> None:
        o = js(data.get(OPTS), {})
        num = (int, float)
        self.o = {k: o[k] if isinstance(o, dict) and isinstance(o.get(k), num if isinstance(v, num) else type(v)) else v for k, v in DEFAULTS.items()}
        if not re.match(r"^(0[1-9]|1[0-2])-\d\d$", self.o["yearStart"]):
            self.o["yearStart"] = DEFAULTS["yearStart"]
        rows = js(data.get(LIST_KEY), [])
        self.entries = [e for e in rows if isinstance(e, dict) and isinstance(e.get("id"), str) and ymd(e.get("from")) and ymd(e.get("to"))] if isinstance(rows, list) else []
        toil = js(data.get(TOIL), [])
        self.toil = [x for x in toil if isinstance(x, dict)] if isinstance(toil, list) else []
        hols = js(data.get(HOLS), {})
        try:
            self.bank = {e["date"]: e.get("title") or "Bank holiday" for e in hols["d"][self.o["division"]]["events"]}
        except (KeyError, TypeError):
            self.bank = {}
        self.today = today

    def workday(self, d: date) -> bool:
        return (d.weekday() + 1) % 7 in self.o["workdays"]

    def counts(self, d: date) -> bool:
        return self.workday(d) and d.isoformat() not in self.bank

    def year_range(self, offset: int = 0) -> tuple[date, date]:
        m, d = (int(x) for x in self.o["yearStart"].split("-"))
        on = lambda y: date(y, m, 1) + timedelta(days=d - 1)   # (as new Date(y, m - 1, d): 29 Feb rolls on to 1 March)
        y = self.today.year - (on(self.today.year) > self.today) + offset
        return on(y), on(y + 1)

    def days_of(self, e: dict, a: date | None = None, b: date | None = None) -> float:
        n, start, end = 0, ymd(e["from"]), ymd(e["to"])
        d, last = max(start, a) if a else start, min(end, b - DAY) if b else end
        while d <= last:
            if self.counts(d):
                n += 0.5 if (e.get("halfStart") and d == start) or (e.get("halfEnd") and d == end) else 1
            d += DAY
        return n

    def carry_for(self, offset: int, depth: int = 0) -> float:
        if not self.o["carryAuto"]:
            return self.o["carry"] if offset == 0 else 0
        return 0 if depth > 2 else max(0, min(self.o["carryMax"], self.totals(offset - 1, depth + 1)["remaining"]))

    def totals(self, offset: int = 0, depth: int = 0) -> dict:
        s, e, t = *self.year_range(offset), self.today
        carry = self.carry_for(offset, depth)
        bank = sum(self.workday(s + timedelta(days=i)) and (s + timedelta(days=i)).isoformat() in self.bank for i in range((e - s).days))
        allowance = self.o["allowance"] + carry + self.o["bought"] - (bank if self.o["bankIncluded"] else 0)
        of = lambda status, a, b: sum(self.days_of(x, a, b) for x in self.entries if x.get("type") == "holiday" and x.get("status") == status)
        taken, booked, requested, planned = of("approved", s, min(t, e)), of("approved", max(t, s), e), of("requested", s, e), of("planned", s, e)
        used = taken + booked + (requested if self.o["countRequested"] else 0) + (planned if self.o["countPlanned"] else 0)
        toil = sum(_num(x.get("days")) for x in self.toil) - sum(self.days_of(x) for x in self.entries if x.get("type") == "toil" and x.get("status") != "planned")
        return {"from": s, "to": e - DAY, "allowance": allowance, "carry": carry, "taken": taken, "booked": booked, "requested": requested,
                "planned": planned, "remaining": allowance - used, "toil": toil}


def share_codes(data: dict[str, str]) -> dict[str, str]:
    return {}   # nothing in it is shared


def from_shared(item: dict, item_id: str) -> dict[str, str]:
    return {}


def _emit(people: list[tuple[str | None, str | None, dict[str, str]]], now: datetime, out: Parsed, app_name: str | None) -> None:
    out.add_device(Device(APP, app_name or NAME, NAME))
    today, cal = now.date(), []
    names = [n for _, n, _ in people]
    for pk, name, data in people:
        lv = Leave(data, today)
        dev = f"{APP}.{pk}" if pk else APP
        if pk:
            out.add_device(Device(dev, f"{name}'s leave" + (f" ({pk[:4]})" if names.count(name) > 1 else ""), "Leave", via=APP))
        t = lv.totals()
        out.add(Thing(f"{dev}.left", dev, SENSOR, DAYS, "leave_left", _tidy(t["remaining"]), {}, {
            **{k: _tidy(t[k]) for k in ("allowance", "taken", "booked", "requested", "planned")}, "carried_over": _tidy(t["carry"]),
            "time_off_in_lieu_left": _tidy(t["toil"]), "year_from": t["from"].isoformat(), "year_to": t["to"].isoformat()}, "mdi:beach"))
        sure = [e for e in lv.entries if e.get("status") == "approved" and e.get("type") in TYPES]
        show = lambda e: {"from": e["from"], "to": e["to"], "type": TYPES[e["type"]], "working_days": _tidy(lv.days_of(e))}
        on = next((e for e in sure if e["from"] <= today.isoformat() <= e["to"]), None)
        half = bool(on and ((on.get("halfStart") and on["from"] == today.isoformat()) or (on.get("halfEnd") and on["to"] == today.isoformat())))
        bank = lv.bank.get(today.isoformat())
        out.add(Thing(f"{dev}.on_leave", dev, BINARY, "on_leave", "leave_on", bool(on), {}, {**(show(on) if on else {}), "half_day": half}, "mdi:palm-tree"))
        out.add(Thing(f"{dev}.working", dev, BINARY, "working", "leave_working", lv.counts(today) and (not on or half), {}, {"bank_holiday": bank, "half_day": half}, "mdi:briefcase-outline"))
        nxt = min((e for e in sure if e["from"] > today.isoformat()), key=lambda e: e["from"], default=None)
        out.add(Thing(f"{dev}.next", dev, SENSOR, DAYS, "leave_next", (ymd(nxt["from"]) - today).days if nxt else None, {}, show(nxt) if nxt else {}, "mdi:airplane-takeoff"))
        cal += [{"who": name, "id": e["id"], "from": e["from"], "to": e["to"], "type": TYPES[e["type"]], "status": e.get("status")} for e in lv.entries if e.get("type") in TYPES]
    out.add(Thing(f"{APP}.calendar", APP, CALENDAR, EVENTS, "leave_calendar", None, icon="mdi:calendar-account", app=APP, data={"items": cal}))


def parse(data: dict[str, str], shared: dict[str, dict], now: datetime, out: Parsed, app_name: str | None = None) -> None:
    _emit([(None, None, data)], now, out, app_name)


def parse_people(people, refs, shared_items, now, out, app_name=None) -> None:
    _emit(people, now, out, app_name)


def events(data: dict, start: datetime, end: datetime, now: datetime, daily: bool = True) -> list[Event]:
    tz, out = now.tzinfo, []
    a, b = start.astimezone(tz).date(), end.astimezone(tz).date()
    for x in data.get("items") or []:
        s, e = ymd(x["from"]), ymd(x["to"])
        if s <= b and e >= a and e >= s:
            note = {"requested": " (requested)", "planned": " (just planning)"}.get(x["status"], "")
            out.append(Event(f"{x['id']}-{x['from']}", f"🏖️ {x['who'] + ': ' if x['who'] else ''}{x['type']}{note}", s, e + DAY))
    return sorted(out, key=lambda v: (v.start, v.summary))
