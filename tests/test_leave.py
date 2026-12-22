"""Leaveline: the leave sums agree with the app's own code (parity), and its entities."""
import json
import random
from datetime import timedelta

import pytest

from fixtures import NOW, ms
from parsers import leaveline, parse_household
from test_apps import moments, needs_site, run_js


@needs_site
def test_leaveline_parity(tmp_path):
    rnd, calls, want = random.Random(81), [], []
    for at in moments(40, seed=82):
        entries = []
        for n in range(14):
            a = at.date() + timedelta(days=rnd.randrange(-700, 300))
            entries.append({"id": f"e{n}", "from": a.isoformat(), "to": (a + timedelta(days=rnd.choice([0, 1, 4, 9, 13]))).isoformat(), "halfStart": rnd.random() < .2, "halfEnd": rnd.random() < .2,
                            "type": rnd.choice(["holiday", "holiday", "holiday", "toil", "other"]), "status": rnd.choice(["approved", "approved", "requested", "planned"])})
        o = {"yearStart": rnd.choice(["01-01", "04-01", "04-06", "09-15", "02-29"]), "allowance": rnd.choice([20, 25, 28.5]), "carry": rnd.choice([0, 3]), "bought": rnd.choice([0, -2, 5]), "bankIncluded": rnd.random() < .4,
             "division": "x", "workdays": rnd.choice([[1, 2, 3, 4, 5], [1, 2, 3], [0, 5, 6]]), "countRequested": rnd.random() < .5, "countPlanned": rnd.random() < .5, "carryAuto": rnd.random() < .5, "carryMax": rnd.choice([3, 5, 10])}
        hols = {"at": 0, "d": {"x": {"events": [{"date": (at.date() + timedelta(days=rnd.randrange(-700, 400))).isoformat(), "title": "B"} for _ in range(20)]}}}
        toil = [{"id": "t", "days": rnd.choice([.4, 1, 2.5])}]
        calls.append({"at": ms(at), "expr": f"(() => {{ opts = {json.dumps(o)}; entries = {json.dumps(entries)}; HOLS = {json.dumps(hols)}; toil = {json.dumps(toil)}; "
                      "const T = totals(0); return [ymd(T.s), ymd(addDays(T.e, -1)), T.allowance, T.carry, T.taken, T.booked, T.requested, T.planned, T.remaining, T.toilLeft]; })()"})
        t = leaveline.Leave({"leaveline_entries_v1": json.dumps(entries), "leaveline_options_v1": json.dumps(o), "leaveline_bank_holidays_v1": json.dumps(hols), "leaveline_toil_v1": json.dumps(toil)}, at.date()).totals()
        want.append([t["from"].isoformat(), t["to"].isoformat(), *(t[k] for k in ("allowance", "carry", "taken", "booked", "requested", "planned", "remaining", "toil"))])
    got = run_js("leaveline/leave.html", ["pad", "ymd", "parse", "today", "addDays", "yearRange", "bankHoliday", "workday", "daysOf", "carryFor", "totals"], calls, prelude="let opts, entries, HOLS, toil;", tmp=tmp_path)
    for g, w in zip(got, want):
        assert g[:2] == w[:2] and g[2:] == pytest.approx(w[2:]), (g, w)


def test_leaveline_entities():
    day = lambda n: (NOW.date() + timedelta(days=n)).isoformat()
    rows = [{"id": "a", "from": day(-1), "to": day(1), "type": "holiday", "status": "approved"}, {"id": "b", "from": day(20), "to": day(24), "type": "other", "status": "approved"},
            {"id": "c", "from": day(5), "to": day(6), "type": "holiday", "status": "requested"}]
    doc = lambda r, **o: {"format": 1, "link": 1, "name": "Sam", "apps": {"leaveline": {"t": 0, "data": {"leaveline_entries_v1": json.dumps(r), "leaveline_options_v1": json.dumps({"workdays": [0, 1, 2, 3, 4, 5, 6], **o})}}}}
    out = parse_household([("s", doc(rows))], {}, {}, NOW)
    t = {k.removeprefix("leaveline.s."): v for k, v in out.things.items()}
    assert t["left"].state == 20 and t["left"].attrs["taken"] == 1 and t["left"].attrs["booked"] == 2 and t["left"].attrs["requested"] == 2
    assert t["on_leave"].state is True and t["working"].state is False and t["next"].state == 20 and t["next"].attrs["type"] == "Time off"
    ev = leaveline.events(out.things["leaveline.calendar"].data, NOW, NOW + timedelta(days=10), NOW)
    assert [(e.summary, e.end.isoformat()) for e in ev] == [("🏖️ Sam: Holiday", day(2)), ("🏖️ Sam: Holiday (requested)", day(7))]
    half = parse_household([("s", doc([dict(rows[0], to=day(0), halfEnd=True)]))], {}, {}, NOW).things
    assert half["leaveline.s.working"].state is True and half["leaveline.s.on_leave"].attrs["half_day"] is True
    assert parse_household([("s", doc([]))], {}, {}, NOW).things["leaveline.s.next"].state is None
