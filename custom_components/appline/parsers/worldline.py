"""Clockline (alarms and the timer) -> devices and entities. Pure Python, read-only.

Saved data (web/kit/tools/clock.js, as web/worldline uses it): worldline_alarms_v1 { list: [{ id, time 'HH:MM', label, days [0-6, Sunday 0; [] =
once], tz ('local' or a zone), snooze (minutes), on, once (ms: when a one-off rings), handled }], snooze: { alarm id: ms } },
worldline_timer_v1 { endAt (ms while it runs), label, mode ('iv' = intervals) }. halink.js sends the ticked alarms and their snoozes.
zone_offset() / wall_to_epoch() / occurrences() port the functions of those names, next_ring() alarmAlerts' next time. Keep them the same.
'local' (My time) is Home Assistant's own time zone here.
Devices: "Clockline" (the app) and one per person, "<name>'s alarms".
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .common import js
from .model import SENSOR, TIMESTAMP, Device, Parsed, Thing

APP, NAME = "worldline", "Clockline"
LIST_KEY, TIMER = "worldline_alarms_v1", "worldline_timer_v1"
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _zone(tz, local):
    if not tz or tz == "local":
        return local
    try:
        return ZoneInfo(tz)
    except Exception:  # noqa: BLE001 — an unknown zone counts as My time, as in the app
        return local


def _ms(v) -> int | None:
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else None


def zone_offset(zone, t: int) -> int:
    return int(datetime.fromtimestamp(t / 1000, zone).utcoffset().total_seconds() * 1000)


def wall_to_epoch(zone, day: date, h: int, mi: int) -> int:
    g = int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp() * 1000) + (h * 60 + mi) * 60000
    return g - zone_offset(zone, g - zone_offset(zone, g))


def occurrences(a: dict, frm: int, span: int, local) -> list[int]:
    """Every time it rings from two days before frm (ms) to span days after (a repeating one by weekday in its own zone)."""
    if not a.get("days"):
        return [a["once"]] if _ms(a.get("once")) else []
    try:
        h, mi = (int(x) for x in str(a.get("time") or "07:00").split(":")[:2])
    except ValueError:
        return []
    zone = _zone(a.get("tz"), local)
    base = datetime.fromtimestamp(frm / 1000, zone).date()
    days = (base + timedelta(days=i) for i in range(-2, span + 1))
    return sorted(wall_to_epoch(zone, d, h, mi) for d in days if (d.weekday() + 1) % 7 in a["days"])


def next_ring(a: dict, snooze: dict, now_ms: int, local) -> int | None:
    s = _ms(snooze.get(a["id"]))
    if s and s > now_ms:
        return s
    return next((t for t in occurrences(a, now_ms, 14, local) if t > now_ms + 1000), None) if a.get("on") else None


def share_codes(data: dict[str, str]) -> dict[str, str]:
    return {}   # alarms aren't shared (a shared Timezones board is another thing)


def from_shared(item: dict, item_id: str) -> dict[str, str]:
    return {}


def _emit(rows: list[tuple[str | None, str | None, dict[str, str]]], now: datetime, out: Parsed, app_name: str | None) -> None:
    out.add_device(Device(APP, app_name or NAME, NAME))
    now_ms, tz = int(now.timestamp() * 1000), now.tzinfo
    stamp = lambda t: datetime.fromtimestamp(t / 1000, tz) if t else None
    owners = [o for _, o, _ in rows]
    for pk, owner, data in rows:
        dev = f"{APP}.{pk}" if pk else APP
        if pk:
            out.add_device(Device(dev, f"{owner}'s alarms" + (f" ({pk[:4]})" if owners.count(owner) > 1 else ""), "Alarms", via=APP))
        saved = js(data.get(LIST_KEY), {})
        saved = saved if isinstance(saved, dict) else {}
        snooze = saved.get("snooze") if isinstance(saved.get("snooze"), dict) else {}
        alarms = [a for a in saved.get("list") or [] if isinstance(a, dict) and isinstance(a.get("id"), str)]
        first = None
        for a in alarms:
            t, label = next_ring(a, snooze, now_ms, tz), str(a.get("label") or f"Alarm {a.get('time') or ''}".strip())
            snoozed = bool(t and t == _ms(snooze.get(a["id"])))
            on = [DAYS[(d - 1) % 7] for d in sorted(a.get("days") or [], key=lambda d: (d - 1) % 7)]
            out.add(Thing(f"{dev}.{a['id']}.next", dev, SENSOR, TIMESTAMP, "alarm_next", stamp(t), {"alarm": label},
                          {"time": a.get("time"), "days": on or "once", "on": bool(a.get("on")), "snoozed": snoozed,
                           "time_zone": None if a.get("tz") in (None, "", "local") else a["tz"]}, "mdi:alarm"))
            if t and (first is None or t < first[0]):
                first = (t, label, snoozed)
        if alarms:
            out.add(Thing(f"{dev}.next_alarm", dev, SENSOR, TIMESTAMP, "next_alarm", stamp(first[0]) if first else None, {},
                          {"alarm": first[1], "snoozed": first[2]} if first else {}, "mdi:alarm-check"))
        st = js(data.get(TIMER), {})
        end = _ms(st.get("endAt")) if isinstance(st, dict) else None
        out.add(Thing(f"{dev}.timer", dev, SENSOR, TIMESTAMP, "timer_ends", stamp(end) if end and end > now_ms else None, {},
                      {"timer": st.get("label") or None, "intervals": st.get("mode") == "iv"} if end and end > now_ms else {}, "mdi:timer-outline"))


def parse(data: dict[str, str], shared: dict[str, dict], now: datetime, out: Parsed, app_name: str | None = None) -> None:
    if data.get(LIST_KEY) or data.get(TIMER):
        _emit([(None, None, data)], now, out, app_name)


def parse_people(people, refs, shared_items, now, out, app_name=None) -> None:
    _emit(people, now, out, app_name)
