"""The MCP endpoint over real HTTP: initialize, tools/list, and tools/call on a saved search, with Oriane unreachable."""
import json
import os
import secrets
import threading
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

os.environ.setdefault("DATABASE_URL", "postgresql:///unprompted_test")

import creator  # noqa: E402
import mcp_server  # noqa: E402
import server  # noqa: E402


def video(vid, handle, text, views, **kw):
    return {"id": vid, "platform": "tiktok", "platformId": vid, "profileHandle": handle, "profileDisplayName": handle.title(),
            "profileFollowersCount": 12000, "caption": "", "hashtags": [], "mentions": [], "coAuthors": [],
            "transcript": text, "transcriptChunks": [{"startSeconds": 4.0, "endSeconds": 7.0, "text": text}], "frames": [],
            "thumbnailMediaUrl": "https://example.test/%s.webp" % vid, "viewsCount": views, "engagementRatePerViews": 6.5,
            "publishedAt": "2026-11-02T10:00:00.000Z", "commentsGlobalSentimentPolarity": 0.8,
            "commentsGlobalSentimentPolarityConfidence": 0.9, **kw}


@pytest.fixture(scope="module")
def mcp(monkeypatch_module):
    monkeypatch_module.setenv("DEMO_NO_AUTH", "1")
    monkeypatch_module.delenv("WAITLIST_ONLY", raising=False)

    def no_oriane(*a, **k):
        raise AssertionError("this test must not call Oriane")
    monkeypatch_module.setattr(server, "oriane_post", no_oriane)
    server.init_db()
    with server.connect() as db:
        user = db.execute("SELECT * FROM users WHERE email = %s", (creator.DEMO_EMAIL,)).fetchone()
    brand, tag = "Zorvex" + secrets.token_hex(3), secrets.token_hex(4)
    results = [video("mcp%sa" % tag, "fan_" + tag, "honestly my %s bottle goes everywhere with me" % brand, 90000,
                     profileEmails=["fan_%s@example.test" % tag], locationCity="Dubai", locationCountry="United Arab Emirates"),
               video("mcp%sb" % tag, "other_" + tag, "I bought a %s last week" % brand, 500)]
    page = {"data": {"results": results, "aggregations": {"totalViewsCount": 90500}}, "metadata": {}}
    sid = server.new_search(brand, {"variants": [], "platform": "all", "lang": "any", "days": 365, "match": 2}, page, user["id"])
    server.store_results(sid, results, brand, [])
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def call(method, params=None, **extra):
        body = {"jsonrpc": "2.0", "method": method, **({"params": params} if params is not None else {}), **extra}
        req = urllib.request.Request("http://127.0.0.1:%d/mcp" % httpd.server_port, json.dumps(body).encode(),
                                     {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
        with urllib.request.urlopen(req) as res:
            raw = res.read()
            return res.status, json.loads(raw) if raw else None
    call.sid, call.brand, call.tag, call.port = sid, brand, tag, httpd.server_port
    yield call
    httpd.shutdown()
    with server.connect() as db:
        db.execute("DELETE FROM searches WHERE id = %s", (sid,))
        db.execute("DELETE FROM videos WHERE id = ANY(%s)", ([r["id"] for r in results],))


@pytest.fixture(scope="module")
def monkeypatch_module():
    mp = pytest.MonkeyPatch()
    yield mp
    mp.undo()


def tool(mcp, name, **args):
    status, res = mcp("tools/call", {"name": name, "arguments": args}, id=7)
    assert status == 200 and res["id"] == 7
    return res["result"]


def test_initialize_and_list(mcp):
    status, res = mcp("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}, id=1)
    assert status == 200 and res["result"]["protocolVersion"] == "2025-03-26"
    assert res["result"]["serverInfo"]["name"] == "unprompted" and "tools" in res["result"]["capabilities"]
    assert mcp("notifications/initialized") == (202, None)
    tools = {t["name"]: t for t in mcp("tools/list", id=2)[1]["result"]["tools"]}
    assert set(tools) == set(mcp_server.HANDLERS)
    assert {"look", "country", "city", "platform", "outreach_ready_only"} <= set(tools["find_advocates"]["inputSchema"]["properties"])
    for name in ("find_advocates", "score_check_creator"):
        assert "COSTS ORIANE CREDITS" in tools[name]["description"]
    for name in ("list_saved_searches", "open_saved_search", "get_creator_receipts"):
        assert tools[name]["description"].startswith("FREE")
    assert mcp("nope", id=3)[1]["error"]["code"] == -32601


def test_saved_search_tools_spend_nothing(mcp):
    listed = tool(mcp, "list_saved_searches")["structuredContent"]["searches"]
    assert any(s["searchId"] == mcp.sid and s["brand"] == mcp.brand and s["videosAnalyzed"] == 2 for s in listed)

    opened = tool(mcp, "open_saved_search", search_id=mcp.sid)
    assert opened["isError"] is False and json.loads(opened["content"][0]["text"]) == opened["structuredContent"]
    data = opened["structuredContent"]
    assert data["brand"] == mcp.brand and data["advocatesFound"] == 2
    top = data["advocates"][0]
    assert top["handle"] == "fan_" + mcp.tag and top["contactEmails"] == ["fan_%s@example.test" % mcp.tag]
    assert top["topReceipt"]["timestampSeconds"] == 4.0 and mcp.brand in top["topReceipt"]["quote"]
    ready = tool(mcp, "open_saved_search", search_id=mcp.sid, outreach_ready_only=True)["structuredContent"]
    assert [c["handle"] for c in ready["advocates"]] == ["fan_" + mcp.tag]

    got = tool(mcp, "get_creator_receipts", search_id=mcp.sid, handle="@fan_" + mcp.tag)["structuredContent"]["creators"][0]
    r = got["receipts"][0]
    assert got["contactEmail"] == "fan_%s@example.test" % mcp.tag and got["location"] == "Dubai, United Arab Emirates"
    assert (r["kind"], r["views"], r["timestampSeconds"], r["audienceSentiment"]) == ("spoken", 90000, 4.0, 0.8)
    assert r["videoUrl"].startswith("https://") and r["publishedAt"].startswith("2026-11-02")


def test_errors_are_tool_results(mcp):
    missing = tool(mcp, "get_creator_receipts", search_id=mcp.sid, handle="nobody")
    assert missing["isError"] and "not an advocate" in missing["content"][0]["text"]
    assert tool(mcp, "open_saved_search", search_id=0)["isError"]
    assert mcp("tools/call", {"name": "nope", "arguments": {}}, id=9)[1]["error"]["code"] == -32602


def test_page(mcp):
    with urllib.request.urlopen("http://127.0.0.1:%d/mcp" % mcp.port) as res:
        page = res.read().decode()
    assert "http://127.0.0.1:%d/mcp" % mcp.port in page and all(name in page for name in mcp_server.HANDLERS)


def test_skills_ship_as_prompts(mcp):
    assert "prompts" in mcp("initialize", {"protocolVersion": "2025-06-18"}, id=1)[1]["result"]["capabilities"]
    prompts = {p["name"]: p for p in mcp("prompts/list", id=2)[1]["result"]["prompts"]}
    assert set(prompts) == {"unprompted-shortlist", "unprompted-outreach"}
    got = mcp("prompts/get", {"name": "unprompted-shortlist", "arguments": {"brand": mcp.brand, "brief": "Dubai, email-ready"}}, id=3)[1]
    text = got["result"]["messages"][0]["content"]["text"]
    assert "list_saved_searches" in text and "wait for a\n  yes" in text and text.endswith("Brand: %s\nBrief: Dubai, email-ready" % mcp.brand)
    assert not text.startswith("---")
    outreach = mcp("prompts/get", {"name": "unprompted-outreach"}, id=4)[1]["result"]["messages"][0]["content"]["text"]
    assert "get_creator_receipts" in outreach and "verbatim" in outreach
    assert mcp("prompts/get", {"name": "nope"}, id=5)[1]["error"]["code"] == -32602
    with urllib.request.urlopen("http://127.0.0.1:%d/mcp" % mcp.port) as res:
        assert "unprompted-outreach" in res.read().decode()


def test_stored_results_are_reused_for_free(mcp):
    """Oriane is unreachable in this module: a repeat of a stored search or check must come from Postgres, at any age."""
    with server.connect() as db:
        db.execute("UPDATE searches SET created_at = now() - interval '9 days' WHERE id = %s", (mcp.sid,))
        db.execute("INSERT INTO checks (platform, handle, brand, result, created_at) VALUES ('tiktok', %s, %s, %s, now() - interval '9 days')",
                   ("fan_" + mcp.tag, mcp.brand,
                    server.Jsonb({"total": 81, "verdict": "Ready to pitch", "moodboard": {"frames": [], "hashtags": []}})))
    again = tool(mcp, "find_advocates", brand=mcp.brand.upper())
    assert again["isError"] is False and again["structuredContent"]["searchId"] == mcp.sid
    assert again["structuredContent"]["source"].startswith("stored search (free)")
    assert again["structuredContent"]["advocates"][0]["scoreCheck"] == {"total": 81, "verdict": "Ready to pitch"}
    in_dubai = tool(mcp, "open_saved_search", search_id=mcp.sid, location="dubai")["structuredContent"]
    assert [c["handle"] for c in in_dubai["advocates"]] == ["fan_" + mcp.tag]
    check = tool(mcp, "score_check_creator", brand=mcp.brand, platform="tiktok", handle="@fan_" + mcp.tag)["structuredContent"]
    assert check["total"] == 81 and check["source"].startswith("stored check (free)")
    with server.connect() as db:
        db.execute("DELETE FROM checks WHERE brand = %s", (mcp.brand,))
