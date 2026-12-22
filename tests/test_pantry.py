"""Pantryline: freshness agrees with the app's own code (parity), and its entities and to-do lists."""
import json
import random
from datetime import date, timedelta

from fixtures import NOW, ms
from parsers import pantryline, parse_household, parse_sync
from test_apps import moments, needs_site, run_js


@needs_site
def test_pantryline_parity(tmp_path):
    rnd, calls, want = random.Random(71), [], []
    for at in moments(40, seed=72):
        d = lambda a, b: (at.date() + timedelta(days=rnd.randrange(-a, b))).isoformat()
        items = [{"id": f"i{n}", "name": f"I{n}", "where": rnd.choice(["fridge", "freezer", "cupboard"]), "kind": rnd.choice(["use", "best"]),
                  "date": rnd.choice(["", d(6, 10), d(3, 4)]), "added": rnd.choice(["", d(120, 1)])} for n in range(25)]
        frz = rnd.choice([30, 90, 180])
        calls.append({"at": ms(at), "expr": f"(() => {{ opts.freezerDays = {frz}; return {json.dumps(items)}.map(i => {{ const s = stateOf(i); return [s.state, s.left]; }}); }})()"})
        want.append([list(pantryline.state_of(i, at.date(), frz)) for i in items])
    got = run_js("pantryline/pantry.html", ["pad", "ymd", "today", "parseD", "daysBetween", "fmtDay", "stateOf"], calls, prelude="const opts = {};", tmp=tmp_path)
    assert got == want


def test_pantryline_entities_and_changes():
    day = lambda n: (NOW.date() + timedelta(days=n)).isoformat()
    it = lambda i, name, where, date="", kind="use", added=0: {"id": i, "name": name, "where": where, "date": date, "kind": kind, "added": day(added), "code": ""}
    k = {"id": "k", "name": "Kitchen", "items": [it("a", "Yoghurt", "fridge", day(5)), it("b", "Ham", "fridge", day(-1)), it("c", "Milk", "fridge", day(1)), it("d", "Peas", "freezer", added=-100),
                                                 it("e", "Beans", "cupboard", day(-9), "best")], "waste": [{"id": "w", "name": "Kale", "date": day(-31), "where": "fridge"}], "used": []}
    doc = {"format": 1, "link": 1, "name": "Sam", "apps": {"pantryline": {"t": 0, "data": {"pantryline_pantry_v1": json.dumps([k]), "pantryline_options_v1": "{\"freezerDays\":90}"}}}}
    out = parse_household([("s", doc)], {}, {}, NOW)
    t = {key.removeprefix("pantryline.s.k."): v for key, v in out.things.items()}
    assert t["soon"].state == 2 and [i["name"] for i in t["soon"].attrs["items"]] == ["Ham", "Milk"] and t["off"].state is True
    assert t["first"].state == "Ham" and t["stock"].state == 5 and t["stock"].attrs["in_the_freezer_a_while"] == ["Peas"] and t["binned"].state == 0
    assert [i["text"] for i in t["fridge"].data["items"]] == ["Ham", "Milk", "Yoghurt"] and t["fridge"].data["target"] == ["link", "s", "pantryline", "k"]
    ev = pantryline.events(out.things["pantryline.calendar"].data, NOW - timedelta(days=30), NOW + timedelta(days=30), NOW)
    assert [e.summary for e in ev] == ["🥫 Use by: Ham", "🥫 Use by: Milk", "🥫 Use by: Yoghurt"]
    # a sync copy has the kitchen as it is, not in a list: the same entities, read-only
    solo = parse_sync({"apps": {"pantryline": {"data": {"pantryline_pantry_v1": json.dumps(k)}}}}, {}, NOW).things
    assert solo["pantryline.k.soon"].state == 2 and solo["pantryline.k.fridge"].data["target"] is None

    td = NOW.date()
    assert pantryline.new_item(k, "n", " Eggs ", date(2026, 12, 1), 1, td, t["fridge"].data) and k["items"][-1] == {**it("n", "Eggs", "fridge", "2026-12-01"), "added": td.isoformat()}
    assert pantryline.update_item(k, "c", "Milk", True, None, 1, td) and k["used"] == [{"id": "c", "name": "Milk", "date": td.isoformat()}]
    assert not pantryline.update_item(k, "c", "Milk", True, None, 1, td)   # already used: nothing to save
    assert pantryline.update_item(k, "a", "Yogurt", False, None, 1, td) and k["items"][0]["name"] == "Yogurt" and k["items"][0]["date"] == ""
    assert pantryline.delete_items(k, ["b"], td) and k["waste"][-1] == {"id": "b", "name": "Ham", "date": td.isoformat(), "where": "fridge"} and [i["id"] for i in k["items"]] == ["a", "d", "e", "n"]
