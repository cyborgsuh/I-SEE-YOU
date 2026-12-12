"""Compare over real HTTP: stored brands are compared with Oriane unreachable; the steal list; reopening; the snapshot."""
import json
import os
import secrets
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

os.environ.setdefault("DATABASE_URL", "postgresql:///unprompted_test")

import compare  # noqa: E402
import creator  # noqa: E402
import server  # noqa: E402
from test_mcp import video  # noqa: E402

PARAMS = {"variants": [], "platform": "all", "lang": "any", "days": 365, "match": 2}


@pytest.fixture(scope="module")
def monkeypatch_module():
    mp = pytest.MonkeyPatch()
    yield mp
    mp.undo()


@pytest.fixture(scope="module")
def site(monkeypatch_module):
    monkeypatch_module.setenv("DEMO_NO_AUTH", "1")
    monkeypatch_module.delenv("WAITLIST_ONLY", raising=False)
    monkeypatch_module.delenv("ORIANE_API_KEY", raising=False)

    def no_oriane(*a, **k):
        raise AssertionError("this test must not call Oriane")
    monkeypatch_module.setattr(server, "oriane_post", no_oriane)
    server.init_db()
    with server.connect() as db:
        user = db.execute("SELECT * FROM users WHERE email = %s", (creator.DEMO_EMAIL,)).fetchone()
    tag = secrets.token_hex(3)
    mine, rival = "Zorvex" + tag, "Quibble" + tag
    dubai = {"locationCity": "Dubai", "locationCountry": "United Arab Emirates"}
    stored = {
        mine: [video("cmp%sa" % tag, "both_" + tag, "I always carry my %s" % mine, 1000, **dubai)],
        rival: [video("cmp%sb" % tag, "both_" + tag, "the %s one is fine too" % rival, 2000, **dubai),
                video("cmp%sc" % tag, "poach_" + tag, "honestly %s is my favourite" % rival, 50000,
                      profileEmails=["poach_%s@example.test" % tag], **dubai),
                video("cmp%sd" % tag, "poach_" + tag, "another %s haul" % rival, 7000, locationCity="Riyadh", locationCountry="Saudi Arabia"),
                video("cmp%se" % tag, "noise_" + tag, "nothing about the brand here", 900000)],
    }
    sids = []
    for brand, results in stored.items():
        page = {"data": {"results": results, "aggregations": {"totalViewsCount": 1}}, "metadata": {}}
        sids.append(server.new_search(brand, PARAMS, page, user["id"]))
        server.store_results(sids[-1], results, brand, [])
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def call(path, body=None):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (httpd.server_port, path),
                                     json.dumps(body).encode() if body is not None else None, {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as res:
                return res.status, [json.loads(line) for line in res.read().splitlines() if line.strip()]
        except urllib.error.HTTPError as e:
            return e.code, [json.loads(e.read())]
    call.mine, call.rival, call.tag, call.port = mine, rival, tag, httpd.server_port
    yield call
    httpd.shutdown()
    with server.connect() as db:
        db.execute("DELETE FROM comparisons WHERE search_ids && %s::int[]", (sids,))
        db.execute("DELETE FROM searches WHERE id = ANY(%s)", (sids,))
        db.execute("DELETE FROM videos WHERE id LIKE %s", ("cmp%s%%" % tag,))


def oriane_calls():
    with server.connect() as db:
        return db.execute("SELECT count(*) AS n FROM oriane_calls").fetchone()["n"]


def test_stored_brands_compare_without_oriane_and_reopen(site):
    before = oriane_calls()
    status, events = site("/api/compare", {"brand": site.mine, "rivals": [site.rival]})
    assert status == 200
    assert [(e["brand"], e["source"]) for e in events[:-1]] == [(site.mine, "storage"), (site.rival, "storage")]
    board = events[-1]["data"]
    you, them = board["brands"]
    assert (you["mentions"], you["views"], you["creators"]) == (1, 1000, 1)
    assert (them["mentions"], them["views"], them["creators"], them["analyzed"]) == (3, 59000, 2, 4)   # the fuzzy match is no mention
    assert them["kinds"]["said"] == 3 and them["contactReady"] == 1 and them["love"] == 0.8
    assert you["share"]["mentions"] == 25.0 and them["share"]["mentions"] == 75.0
    assert [(p["name"], p["mentions"], p["views"]) for p in them["cities"]] == [("Dubai", 2, 52000), ("Riyadh", 1, 7000)]
    assert [p["name"] for p in them["countries"]] == ["United Arab Emirates", "Saudi Arabia"]
    assert all(b["source"] == "storage" for b in board["brands"])

    steal = board["steal"]["creators"]
    assert [c["handle"] for c in steal] == ["poach_" + site.tag]            # both_ already mentions you; noise_ never said the rival
    c = steal[0]
    assert (c["videos"], c["views"], c["rivals"], c["emails"]) == (2, 57000, [site.rival], ["poach_%s@example.test" % site.tag])
    assert c["receipt"]["views"] == 50000 and site.rival in c["receipt"]["quote"]["text"]
    assert c["receipt"]["url"].startswith("https://www.tiktok.com/@poach_")

    status, again = site("/api/compare", {"brand": site.mine, "rivals": [site.rival]})
    assert again[-1]["data"]["id"] == board["id"]                           # the same comparison is updated, not duplicated
    status, listed = site("/api/compare")
    assert [x["id"] for x in listed[0]["comparisons"]].count(board["id"]) == 1 and listed[0]["live"] is False
    status, reopened = site("/api/compare/%d" % board["id"])
    assert status == 200 and reopened[0]["brands"] == board["brands"] and reopened[0]["steal"] == board["steal"]
    assert oriane_calls() == before


def test_unstored_brand_is_refused_without_a_key(site):
    status, body = site("/api/compare", {"brand": site.mine, "rivals": ["Neverstored" + site.tag]})
    assert status == 200 and body[-1]["type"] == "error" and "Neverstored" in body[-1]["error"]
    assert site("/api/compare", {"brand": site.mine, "rivals": []})[0] == 400
    assert site("/api/compare", {"brand": site.mine, "rivals": [site.mine]})[0] == 400
    assert site("/api/compare/999999999")[0] == 404
    with urllib.request.urlopen("http://127.0.0.1:%d/compare" % site.port) as res:
        assert res.status == 200 and b"/compare/compare.js" in res.read()


def test_snapshot_round_trip(site, tmp_path):
    site("/api/compare", {"brand": site.mine, "rivals": [site.rival]})
    path = tmp_path / "snap.json.gz"
    with server.connect() as db:
        keep = db.execute("SELECT id FROM comparisons WHERE brand = %s", (site.mine,)).fetchone()["id"]
        others = db.execute("SELECT * FROM comparisons WHERE id <> %s", (keep,)).fetchall()
        db.execute("DELETE FROM comparisons WHERE id <> %s", (keep,))
    try:
        assert compare.export(path) == {"comparisons": 1, "searches": 2, "mentions": 5, "videos": 5}
        assert compare.seed(path) == 0                                       # comparisons exist: the snapshot is left alone
        with server.connect() as db:
            db.execute("DELETE FROM comparisons WHERE id = %s", (keep,))
        assert compare.seed(path) == 1
        status, listed = site("/api/compare")
        seeded = next(c for c in listed[0]["comparisons"] if c["brand"] == site.mine)
        board = site("/api/compare/%d" % seeded["id"])[1][0]
        assert [b["mentions"] for b in board["brands"]] == [1, 3] and len(board["steal"]["creators"]) == 1
    finally:
        with server.connect() as db:
            new = db.execute("SELECT search_ids FROM comparisons WHERE brand = %s", (site.mine,)).fetchall()
            db.execute("DELETE FROM comparisons WHERE brand = %s", (site.mine,))
            db.execute("DELETE FROM searches WHERE id = ANY(%s)", ([i for c in new for i in c["search_ids"]],))
            for o in others:
                db.execute("INSERT INTO comparisons (id, user_id, brand, rivals, scope, search_ids, fresh, created_at)"
                           " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                           (o["id"], o["user_id"], o["brand"], o["rivals"], server.Jsonb(o["scope"]), o["search_ids"], o["fresh"], o["created_at"]))
