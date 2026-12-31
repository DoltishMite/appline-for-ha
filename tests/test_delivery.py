"""HedgepigEats: when a delivery moves on, and that switching off always wins."""
import delivery as d

HOME = {"lat": 51.5309, "lon": -0.1233}
RUN = {"on": True, "trip": 1000, "hours": 2, "radius": 150, "dest": HOME, "vehicle": "moped"}


def at(lat, lon, acc=10):
    return d.fix(1000, lat, lon, acc, 5000)


def test_only_while_on_and_in_time():
    assert d.active(RUN, 2000)
    assert not d.active({**RUN, "on": False}, 2000)
    assert not d.active(RUN, 1000 + 2 * 3600000 + 1)
    assert not d.active(None, 0)


def test_off_is_never_written_over():
    pos = at(51.5, -0.1)
    assert d.put_pos({"trip": 1000, "off": False}, pos) == pos
    assert d.put_pos({"trip": 1000, "off": True}, pos) is None
    assert d.put_pos({"trip": 2000}, pos) is None


def test_no_position():
    assert d.fix(1, None, None, 5, 0) is None
    assert d.fix(1, True, 2.0, 5, 0) is None


def test_stages():
    begun = at(51.5080, -0.1281)
    assert d.next_stage("prep", RUN, begun, begun) is None
    assert d.next_stage("prep", RUN, begun, at(51.5150, -0.1270)) == "onway"
    assert d.next_stage("onway", RUN, begun, at(51.5150, -0.1270)) is None
    assert d.next_stage("onway", RUN, begun, at(51.5240, -0.1240)) == "near"
    assert d.next_stage("near", RUN, begun, at(51.5240, -0.1240)) is None
    assert d.next_stage("near", RUN, begun, at(51.5309, -0.1234)) == "here"
    assert d.next_stage("near", RUN, begun, at(51.5309, -0.1234, 900)) is None   # too vague to say so
    assert d.next_stage("prep", RUN, at(*HOME.values()), at(*HOME.values())) is None   # switched on at home: not "arrived"


def test_begin_keeps_what_is_still_wanted():
    doc = {"driver": "Sam", "stars": 5, "msgs": [1], "order": [{"id": "a", "got": True}, {"id": "b", "got": False}]}
    d.begin(doc, RUN, 7)
    assert (doc["stage"], doc["at"], doc["stars"], doc["msgs"], [o["id"] for o in doc["order"]], doc["driver"]) == ("prep", {"prep": 7}, 0, [], ["b"], "Sam")


def test_restaurant():
    shop = {"name": "Chippy", "lat": 51.5080, "lon": -0.1281}
    assert d.next_stage("toshop", RUN, None, at(51.5150, -0.1270), shop) is None
    assert d.next_stage("toshop", RUN, None, at(51.5081, -0.1281), shop) == "shop"
    assert d.next_stage("shop", RUN, None, at(51.5085, -0.1281), shop) is None
    assert d.next_stage("shop", RUN, None, at(51.5091, -0.1281), shop) == "onway"
    assert d.next_stage("toshop", RUN, None, at(51.5081, -0.1281), {"name": "Typed in"}) is None
    doc = {"from": shop}
    d.begin(doc, RUN, 7)
    assert doc["stage"] == "toshop"


def test_home_within_100():
    near = {**HOME, "lat": HOME["lat"] + 0.00117}   # about 130 m
    assert d.next_stage("near", RUN, None, at(near["lat"], near["lon"])) is None
    assert d.next_stage("near", RUN, None, at(HOME["lat"] + 0.0008, HOME["lon"])) == "here"


def test_chosen_distances():
    assert d.limits(RUN) == {"home": 100, "shop_in": 75, "shop_out": 100, "near": 1200}
    assert d.limits({"vehicle": "foot", "radius": 150, "shopIn": 200, "shopOut": 120, "nearAt": 5}) == {
        "home": 150, "shop_in": 200, "shop_out": 200, "near": 20}
    run = {**RUN, "radius": 40, "shopOut": 100, "nearAt": 500}
    assert d.next_stage("onway", run, None, at(HOME["lat"] + 0.0063, HOME["lon"])) is None   # about 700 m
    assert d.next_stage("onway", run, None, at(HOME["lat"] + 0.0040, HOME["lon"])) == "near"
    assert d.next_stage("near", run, None, at(HOME["lat"] + 0.0006, HOME["lon"])) is None    # about 67 m
    assert d.next_stage("near", run, None, at(HOME["lat"] + 0.0003, HOME["lon"])) == "here"
