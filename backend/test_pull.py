"""Pull a creator: handle parsing, the committed snapshot, and the stored path that must not call Oriane."""
import pytest

import pull
import server


@pytest.mark.parametrize("body, expected", [
    ({"handle": "https://www.tiktok.com/@khalidalameri?lang=en"}, ("tiktok", "khalidalameri")),
    ({"handle": "https://www.instagram.com/noorstars/"}, ("instagram", "noorstars")),
    ({"handle": "https://www.youtube.com/@movlogs"}, ("youtube", "movlogs")),
    ({"handle": "@NoorStars", "platform": "instagram"}, ("instagram", "noorstars")),
])
def test_parse_target(body, expected):
    assert pull.parse_target(body) == expected


def test_snapshot_serves_stored_creators_without_oriane(monkeypatch):
    def no_oriane(*args, **kwargs):
        raise AssertionError("a stored creator must not call Oriane")
    monkeypatch.setattr(server, "oriane_post", no_oriane)
    monkeypatch.setattr(pull, "oriane_get", no_oriane)
    monkeypatch.delenv("ORIANE_API_KEY", raising=False)
    with server.connect() as db:
        db.execute(pull.SCHEMA)
        db.execute("DELETE FROM pulls")
        pull.load_snapshot(db)
    creators = pull.list_pulls()["pulls"]
    assert len(creators) >= 3
    first = creators[0]
    events = list(pull.pull_events({"handle": first["handle"], "platform": first["platform"], "brand": "BMW"}))
    assert [e["type"] for e in events] == ["done"] and events[0]["stored"]
    view = events[0]["pull"]
    assert view["videos"] and view["profile"]["followers"] and view["check"]["safety"]["score"] is not None
    assert all(v["url"] and v["publishedAt"] for v in view["videos"])
