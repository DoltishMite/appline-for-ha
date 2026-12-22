"""Medline, Rotaline and Habitline: ports agree with the apps' own code (parity), and their entities and changes."""
import json
import random
from datetime import datetime, timedelta

import pytest

from conftest import SITE
from fixtures import NOW, TZ, ms
from parsers import habitline, medline, parse_household, rotaline, worldline
from test_apps import moments, needs_site, run_js


def _day(rnd, at, back, fwd=0):
    return (at.date() + timedelta(days=rnd.randrange(-back, fwd + 1))).isoformat()


def link(name, app, **data):
    return {"format": 1, "link": 1, "name": name, "apps": {app: {"t": 0, "data": {k: json.dumps(v) for k, v in data.items()}}}}


# ---------- Medline ----------
def med_sets(at, rnd):
    T = ["06:30", "08:00", "12:00", "18:00", "20:00", "22:30"]
    meds, log = [], []
    for i in range(12):
        m = {"id": f"m{i}", "name": f"M{i}", "times": sorted(rnd.sample(T, rnd.randrange(1, 4))), "days": rnd.choice([[], [], [1, 3, 5], [0, 6]]),
             "every": rnd.choice([1, 1, 2, 3]), "start": rnd.choice(["", _day(rnd, at, 40)]), "end": rnd.choice(["", "", _day(rnd, at, 5, 30)]),
             "stock": rnd.choice([None, "", 0, 3, 14, 56, 100]), "per": rnd.choice([1, 2, 0.5]), "lead": rnd.choice([None, 0, 7, 10])}
        if rnd.random() < 0.2:
            m.update(prn=True, times=[])
        if rnd.random() < 0.1:
            m["paused"] = True
        if rnd.random() < 0.3:
            m["was"] = [{"to": _day(rnd, at, 10), "times": rnd.sample(T, 2), "days": [], "every": 1, "start": "", "prn": False}]
        for k in range(rnd.randrange(0, 25)):
            d = _day(rnd, at, 6)
            log.append({"id": f"l{i}-{k}", "med": m["id"], "day": d, "time": "" if m.get("prn") else rnd.choice(T), "t": ms(at) - rnd.randrange(0, 40 * 86400000), "st": rnd.choice(["taken", "taken", "skipped"])})
        meds.append(m)
    return meds, log


@needs_site
def test_medline_parity(tmp_path):
    rnd, calls, want = random.Random(51), [], []
    for at in moments(40, seed=52):
        meds, log = med_sets(at, rnd)
        late = rnd.choice([30, 60, 180])
        ds = [(at.date() + timedelta(days=k)).isoformat() for k in range(-6, 3)]
        calls.append({"at": ms(at), "expr": f"(() => {{ meds = {json.dumps(meds)}; log = {json.dumps(log)}; opts.late = {late}; return [{json.dumps(ds)}.map(d => slotsOn(d).map(x => [x.m.id, x.time, stateOf(x)])), "
                      "meds.map(m => { const s = supply(m); return s && [s.left, s.runOut || null, s.orderBy || null, s.state]; })]; })()"})
        sup = [medline.supply(m, log, at) for m in meds]
        want.append([[[[m["id"], s["time"], s["state"]] for m in meds for s in medline.slots(m, log, d, at, late)] for d in ds],
                     [s and [s["left"], s["run_out"], s["order_by"], s["state"]] for s in sup]])
    got = run_js("medline/meds.html", ["pad", "ymd", "today", "parseD", "addDays", "daysBetween", "atOf", "medOf", "schedOn", "timesOn", "onDay", "slotsOn", "logOf", "stateOf", "perDay", "supply"],
                 calls, prelude="let meds = [], log = []; const opts = {};", tmp=tmp_path)
    for i, (g, w) in enumerate(zip(got, want)):
        assert g[0] == w[0], (i, [(a, b) for a, b in zip(g[0], w[0]) if a != b][:1])
        assert g[1] == w[1], (i, [(a, b) for a, b in zip(g[1], w[1]) if a != b][:2])


def test_medline_entities_and_buttons():
    today = NOW.date().isoformat()   # 12:00
    meds = [{"id": "a", "name": "Aspirin", "dose": "1 tablet", "times": ["08:00", "11:30", "20:00"], "stock": 6, "per": 1, "lead": 7},
            {"id": "p", "name": "Inhaler", "prn": True, "times": []}]
    log = [{"id": "l1", "med": "a", "day": today, "time": "08:00", "t": ms(NOW.replace(hour=8)), "st": "taken"}]
    appts = [{"id": "x", "title": "Dentist", "date": "2026-10-20", "time": "09:30", "where": "High St"}, {"id": "y", "title": "Old", "date": "2026-10-01"}]
    doc = link("Sam", "medline", medline_meds_v1=meds, medline_log_v1=log, medline_appts_v1=appts)
    t = parse_household([("sam", doc)], {}, {}, NOW).things
    assert t["medline.sam.a.status"].state == "due" and t["medline.sam.a.status"].attrs["today"] == ["08:00 taken", "11:30 due", "20:00 later"]
    assert t["medline.sam.a.next"].state == NOW.replace(hour=11, minute=30) and t["medline.sam.a.last"].state == NOW.replace(hour=8)
    assert t["medline.sam.a.left"].state == 2 and t["medline.sam.a.low"].state is True
    assert t["medline.due"].state == 1 and t["medline.due"].attrs["doses"][0]["owner"] == "Sam" and t["medline.late"].state is False
    assert t["medline.appointment"].state == 6 and t["medline.appointment"].attrs["title"] == "Dentist"
    assert "medline.sam.p.status" not in t and "medline.sam.a.took" not in t
    data = doc["apps"]["medline"]["data"]
    press = lambda key, at=NOW: medline.press(data, t[key].data, "Sam", ms(at), "n1")
    assert t["medline.sam.a.taken"].data["target"] == ["link", "sam", "medline", None]
    assert press("medline.sam.a.taken")
    assert json.loads(data["medline_log_v1"])[-1] == {"id": "n1", "med": "a", "day": today, "time": "11:30", "t": ms(NOW), "st": "taken"}
    assert json.loads(data["medline_meds_v1"])[0]["stock"] == 5
    with pytest.raises(ValueError, match="nothing was recorded"):   # pressed twice: the 20:00 one isn't due yet
        press("medline.sam.a.taken")
    assert len(json.loads(data["medline_log_v1"])) == 2 and json.loads(data["medline_meds_v1"])[0]["stock"] == 5
    assert press("medline.sam.a.skip", NOW.replace(hour=20)) and json.loads(data["medline_meds_v1"])[0]["stock"] == 5
    assert press("medline.sam.p.took") and json.loads(data["medline_log_v1"])[-1]["time"] == ""
    assert press("medline.sam.a.ordered") and not press("medline.sam.a.ordered")
    ev = medline.events(t["medline.calendar"].data, NOW.replace(hour=0), NOW + timedelta(days=7), NOW)
    assert [e.summary for e in ev][:4] == ["📝 Order more Aspirin", "✓ 💊 Aspirin", "💊 Aspirin", "💊 Aspirin"] and any("Dentist (Sam)" in e.summary for e in ev)


# ---------- Rotaline ----------
def rotas(at, rnd):
    P = [{"id": p, "name": p.upper()} for p in "abcd"]
    for p in P:
        if rnd.random() < 0.4:
            f = at.date() + timedelta(days=rnd.randrange(-5, 10))
            p["away"] = [{"from": f.isoformat(), "to": (f + timedelta(days=rnd.randrange(0, 9))).isoformat()}]
    C = []
    for i in range(10):
        c = {"id": f"c{i}", "name": f"C{i}", "every": rnd.choice([1, 2, 3, 7, 14, 30]), "rota": rnd.sample(["a", "b", "c", "d", "gone"], rnd.randrange(0, 5)), "start": _day(rnd, at, 10, 10), "last": None, "turn": None}
        if rnd.random() < 0.6:
            c["last"] = {"date": _day(rnd, at, 20), "by": rnd.choice(["a", "b", "c", "gone", None])}
        if rnd.random() < 0.3:
            c["turn"] = rnd.choice(["a", "b", "gone"])
        if rnd.random() < 0.2:
            c["swapFor"] = rnd.choice(["a", "b"])
        if rnd.random() < 0.3:
            c["points"] = rnd.choice([2, 5])
        if rnd.random() < 0.2:
            c["bins"] = True
        C.append(c)
    return {"id": "r", "name": "Home", "people": P, "chores": C, "log": []}


@needs_site
def test_rotaline_parity(tmp_path):
    rnd, calls, want = random.Random(61), [], []
    for at in moments(60, seed=62):
        r, t = rotas(at, rnd), at.date().isoformat()
        bins = [{"day": (at.date() + timedelta(days=k)).isoformat(), "bins": ["B"]} for k in (rnd.randrange(0, 6), 9, 16)]
        by = rnd.choice(["a", "b", None])
        calls.append({"at": ms(at), "expr": f"(() => {{ data = {json.dumps(r)}; BINS = {json.dumps(bins)}; const a = data.chores.map(c => [due(c), turn(c)]), w = weekPlan(today()).flatMap(o => o.items.map(x => [o.d, x.chore, x.who])); "
                      f"data.chores.forEach(c => finishChore(c, {json.dumps(by)}, today())); return [a, w, data.log, data.chores.map(c => [due(c), turn(c), c.last, c.turn])]; }})()"})
        a = [[rotaline.due(c, t, bins), rotaline.turn(r, c, t, bins)] for c in r["chores"]]
        w = [[p["day"], p["chore"]["name"], (rotaline.person(r, p["who"]) or {"name": "Anyone"})["name"]] for p in rotaline.week_plan(r, t, t, bins)]
        for c in r["chores"]:
            rotaline.finish(r, c, by, t)
        want.append([a, w, r["log"], [[rotaline.due(c, t, bins), rotaline.turn(r, c, t, bins), c["last"], c["turn"]] for c in r["chores"]]])
    got = run_js("rotaline/chores.html", ["pad", "dstr", "today", "dnum", "addDays", "person", "pname", "due", "binDue", "awayOn", "hereFrom", "turn", "weekPlan", "finishChore"], calls,
                 prelude="let data = null, BINS = []; const APP = 'rotaline', HPLink = { linked: () => true, digest: () => ({ items: BINS }) };", tmp=tmp_path)
    for i, (g, w) in enumerate(zip(got, want)):
        for part, (x, y) in enumerate(zip(g, w)):
            assert x == y, (i, part, [(p, q) for p, q in zip(x, y) if p != q][:2])


def test_rotaline_entities_and_buttons():
    r = {"id": "r1", "name": "Home", "people": [{"id": "a", "name": "Alex", "reward": {"per": 50}}, {"id": "b", "name": "Steve"}],
         "chores": [{"id": "h", "name": "Hoover", "every": 7, "rota": ["a", "b"], "last": {"date": "2026-10-06", "by": "b"}, "points": 3},
                    {"id": "bn", "name": "Bins out", "every": 14, "rota": ["a", "b"], "start": "2026-10-01", "bins": True}],
         "log": [{"chore": "h", "by": "a", "date": "2026-10-12", "pts": 3}, {"chore": "h", "by": "a", "date": "2026-09-30", "pts": 3}, {"chore": "h", "by": "b", "date": "2026-10-13", "skip": True}]}
    doc = link("Sam", "rotaline", rotaline_rotas_v1=[r], rotaline_week_v1="mon")
    t = parse_household([("sam", doc)], {}, {}, NOW).things
    assert t["rotaline.sam.r1.h.days"].state == -1 and t["rotaline.sam.r1.h.turn"].state == "Alex" and t["rotaline.sam.r1.late"].state is True
    assert t["rotaline.sam.r1.bn.days"].attrs["date"] == "2026-10-01"   # no Binline sent: every N days, from its start
    a = t["rotaline.sam.r1.person.a"]
    assert a.state == 3 and a.attrs["points_this_week"] == 3 and a.attrs["earned_this_week"] == 1.5 and a.attrs["due_now"] == ["Hoover", "Bins out"]
    doc["apps"]["binline"] = {"t": 0, "data": {"binline_bins_v1": json.dumps([{"id": "g", "name": "General", "first": "2026-10-16", "every": 2}])}}
    t = parse_household([("sam", doc)], {}, {}, NOW).things
    assert t["rotaline.sam.r1.bn.days"].attrs["date"] == "2026-10-15" and t["rotaline.sam.r1.bn.days"].attrs["bins"] == ["General"]
    act = dict(t["rotaline.sam.r1.h.done"].data, names=["Dad", "steve"])   # a second name linked in Who's who
    x = json.loads(json.dumps(r))
    assert rotaline.press(x, act, "Dad", ms(NOW), "n") and x["log"][-1] == {"chore": "h", "by": "b", "date": "2026-10-14", "pts": 3}
    assert not rotaline.press(x, act, "Dad", ms(NOW), "n") and rotaline.turn(x, x["chores"][0], "2026-10-14", []) == "a"
    y = json.loads(json.dumps(r))
    assert rotaline.press(y, dict(act, names=["Home Assistant"]), "Home Assistant", ms(NOW), "n") and y["log"][-1]["by"] == "a"   # an automation: whose turn it was
    with pytest.raises(ValueError, match="isn't due yet"):
        rotaline.press(json.loads(json.dumps(r)), t["rotaline.sam.r1.bn.skip"].data, "x", ms(NOW), "n")
    ev = rotaline.events(t["rotaline.calendar"].data, NOW - timedelta(days=3), NOW + timedelta(days=8), NOW)
    assert [(e.start.isoformat(), e.summary) for e in ev] == [("2026-10-12", "✓ Hoover (Alex)"), ("2026-10-14", "🧹 Hoover (Alex)"), ("2026-10-15", "🧹 Bins out (Alex)"), ("2026-10-20", "🧹 Hoover (Steve)")]


# ---------- Habitline ----------
def habits(at, rnd):
    hs, done = [], {}
    for i in range(14):
        h = {"id": f"h{i}", "name": f"H{i}", "icon": "✅", "kind": rnd.choice(["daily", "daily", "weekly"]), "weekdays": rnd.choice([[0, 1, 2, 3, 4, 5, 6], [1, 2, 3, 4, 5], [0, 6]]), "perWeek": rnd.choice([1, 3, 5])}
        if rnd.random() < 0.3:
            h["pauseFrom"], h["pauseTo"] = _day(rnd, at, 30, 3), rnd.choice(["", _day(rnd, at, 10, 5)])
        if rnd.random() < 0.3:
            h["freezes"] = [_day(rnd, at, 12) for _ in range(2)]
        p = rnd.choice([0.5, 0.9, 1])
        done[h["id"]] = [(at.date() - timedelta(days=k)).isoformat() for k in range(80) if rnd.random() < p]
        hs.append(h)
    return hs, done


@needs_site
def test_habitline_parity(tmp_path):
    rnd, calls, want = random.Random(71), [], []
    for at in moments(40, seed=72):
        hs, done = habits(at, rnd)
        sun, t = rnd.random() < 0.4, at.date()
        calls.append({"at": ms(at), "expr": f"(() => {{ SUN = {json.dumps(sun)}; done = {json.dumps(done)}; return {json.dumps(hs)}.map(cleanHabit).map(h => [due(h, today()), wantsReminder(Object.assign(h, {{ remind: '08:00' }}), today()), streak(h), rate(h, 30)]); }})()"})
        row = []
        for h in map(habitline.clean, hs):
            ds = set(done[h["id"]])
            row.append([habitline.due_on(h, t), habitline.state_of(h, ds, t, sun) == "todo", habitline.streak(h, ds, t, sun), habitline.rate(h, ds, t)])
        want.append(row)
    got = run_js("habitline/habits.html", ["pad", "ICONS", "ymd", "today", "addDays", "weekStartOf", "isDone", "pausedOn", "frozenOn", "due", "pausedWeek", "cleanHabit", "weekCount", "streak", "rate", "wantsReminder"], calls,
                 prelude="let done = {}, SUN = false; const HPDates = { weekOffset: d => SUN ? d.getDay() : (d.getDay() + 6) % 7 }, newId = () => 'n';", tmp=tmp_path)
    for i, (g, w) in enumerate(zip(got, want)):
        assert g == w, (i, [(k, a, b) for k, (a, b) in enumerate(zip(g, w)) if a != b][:3])


def test_habitline_entities_and_buttons():
    hs = [{"id": "r", "name": "Read", "weekdays": [0, 1, 2, 3, 4, 5, 6]}, {"id": "w", "name": "Water", "target": 3, "unit": "glasses"}, {"id": "g", "name": "Gym", "kind": "weekly", "perWeek": 2}]
    done = {"r": ["2026-10-13", "2026-10-12"], "g": ["2026-10-12", "2026-10-13"]}
    sam = link("Sam", "habitline", habitline_habits_v1=hs, habitline_done_v1=done, habitline_counts_v1={"w": {"2026-10-14": 2}}, habitline_week_v1="mon")
    p = parse_household([("s1", sam), ("k1", link("Kim", "habitline", habitline_habits_v1=[hs[0]]))], {}, {}, NOW)
    t = p.things
    assert p.devices["habitline.s1"].name == "Sam's habits" and p.devices["habitline.k1"].name == "Kim's habits"
    assert [t[f"habitline.s1.{k}.today"].state for k in "rwg"] == ["todo", "todo", "week_done"]
    assert t["habitline.s1.r.streak"].state == 2 and t["habitline.s1.w.count"].state == 2 and t["habitline.s1.g.streak"].state == 1
    assert t["habitline.s1.left"].state == 2 and t["habitline.s1.left"].attrs["habits"] == ["Read", "Water"] and t["habitline.k1.left"].state == 1
    data = sam["apps"]["habitline"]["data"]
    press = lambda key: habitline.press(data, t[key].data, "Sam", ms(NOW), "n")
    assert press("habitline.s1.r.done") and not press("habitline.s1.r.done")
    assert press("habitline.s1.w.plus") and json.loads(data["habitline_counts_v1"])["w"]["2026-10-14"] == 3
    d = json.loads(data["habitline_done_v1"])
    assert d["r"].count("2026-10-14") == 1 and d["w"] == ["2026-10-14"] and not press("habitline.s1.w.done")
    t = parse_household([("s1", sam)], {}, {}, NOW).things
    assert t["habitline.s1.left"].state == 0 and t["habitline.s1.r.streak"].state == 3


# ---------- Clockline ----------
@needs_site
def test_clockline_parity(tmp_path):
    src = (SITE / "web" / "kit" / "tools" / "clock.js").read_text(encoding="utf-8").replace("\r\n", "\n")
    code = src[src.index("  const zfmt = {};"):src.index("  const nextOccurrence")]
    rnd, calls, want = random.Random(81), [], []
    ats = moments(60, seed=82) + [datetime(2026, 10, 24, 12, tzinfo=TZ), datetime(2027, 3, 27, 12, tzinfo=TZ)]   # the clocks change that night
    for at in ats:
        for tz in ("local", "Asia/Tokyo", "America/New_York", "Asia/Kolkata", "Nowhere/Else"):
            a = {"id": "a", "time": rnd.choice(["01:30", "02:15", "07:00", "23:45"]), "days": rnd.choice([[0, 6], [1, 2, 3, 4, 5], [0, 1, 2, 3, 4, 5, 6]]), "tz": tz}
            calls.append({"at": ms(at), "expr": f"occurrences({json.dumps(a)}, Date.now(), 14)"})
            want.append(worldline.occurrences(a, ms(at), 14, TZ))
    got = run_js("worldline/timezones.html", [], calls, prelude=code, tmp=tmp_path)
    bad = [(c["expr"], [p for p in zip(g, w) if p[0] != p[1]][:2]) for c, g, w in zip(calls, got, want) if g != w]
    assert not bad, bad[:3]


def test_clockline_entities():
    alarms = {"list": [{"id": "w", "time": "07:00", "label": "Work", "days": [1, 2, 3, 4, 5], "tz": "local", "on": True}, {"id": "o", "time": "06:00", "days": [1, 2, 3, 4, 5], "on": False},
                       {"id": "n", "time": "11:50", "label": "Nap", "days": [], "once": ms(NOW) - 600000, "on": False}], "snooze": {"n": ms(NOW) + 300000}}
    doc = link("Sam", "worldline", worldline_alarms_v1=alarms, worldline_timer_v1={"endAt": ms(NOW) + 60000, "label": "Tea"})
    t = parse_household([("sam", doc)], {}, {}, NOW).things
    assert t["worldline.sam.w.next"].state == NOW.replace(day=15, hour=7) and t["worldline.sam.w.next"].attrs["days"] == ["Mon", "Tue", "Wed", "Thu", "Fri"]
    assert t["worldline.sam.o.next"].state is None and t["worldline.sam.o.next"].placeholders == {"alarm": "Alarm 06:00"}
    assert t["worldline.sam.next_alarm"].state == NOW + timedelta(minutes=5) and t["worldline.sam.next_alarm"].attrs == {"alarm": "Nap", "snoozed": True}
    assert t["worldline.sam.timer"].state == NOW + timedelta(minutes=1) and t["worldline.sam.timer"].attrs["timer"] == "Tea"
