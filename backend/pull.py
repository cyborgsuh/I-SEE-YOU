"""Pull one creator: their latest videos from Oriane, saved in Postgres so the same creator never costs twice.

A brand pastes a handle or profile URL on /pull. Oriane's index is read first; a creator it has not indexed, or
whose newest indexed video is older than STALE_DAYS, is fetched live through an acquisition task. The raw videos
are stored per platform + handle in `pulls`; every view (profile, brands said or shown, audience love, score check)
is computed from that row, so reopening a creator or naming another brand makes no Oriane call.

    python3 backend/pull.py dump     # write the stored creators to backend/pull_snapshot.json

The snapshot is loaded on start when `pulls` is empty, so a fresh database opens with real creators.
"""
import json
import os
import re
import statistics
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib import error, request

from psycopg.types.json import Jsonb

import creator
import server
from server import ApiError, connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS pulls (
  platform text NOT NULL,
  handle text NOT NULL,
  videos jsonb NOT NULL,
  source text NOT NULL,
  credits int NOT NULL DEFAULT 0,
  pulled_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (platform, handle)
);
"""
SNAPSHOT = Path(__file__).with_name("pull_snapshot.json")
API = "https://connect.oriane.xyz/rest/"
ROW_CREDITS = 48                                               # Oriane bills each returned video at the full projection
INDEX_LIMIT = int(os.environ.get("PULL_INDEX_LIMIT", "25"))    # videos read from the index per pull
LIVE_LIMIT = int(os.environ.get("PULL_LIVE_LIMIT", "15"))      # videos fetched live per pull
STALE_DAYS = int(os.environ.get("PULL_STALE_DAYS", "14"))      # newest indexed video older than this: fetch live too
TASK_TIMEOUT = 240
TASK_DONE = ("successful", "completed_with_failures", "failed")
PLATFORM_NAMES = {"tiktok": "TikTok", "instagram": "Instagram", "youtube": "YouTube"}
URL_RE = re.compile(r"(?:https?://)?(?:www\.|m\.)?(tiktok|instagram|youtube)\.com/(?:@|c/|user/)?([A-Za-z0-9._-]+)", re.I)
HANDLE_RE = re.compile(r"[A-Za-z0-9._-]{1,60}")
NO_BRAND = "\x00"   # check() needs a brand; this one matches nothing


# ---------------------------------------------------------------- Oriane

def oriane_get(path):
    req = request.Request(API + path, headers={"Authorization": "Bearer " + os.environ.get("ORIANE_API_KEY", "")})
    try:
        with request.urlopen(req, timeout=45) as res:
            return json.load(res)
    except error.HTTPError as e:
        raise ApiError(502, "Oriane returned %s." % e.code)
    except OSError as e:
        raise ApiError(502, "Can't reach Oriane (%s)." % e)


def target(platform, handle):
    return {"profileHandle": {"exactMatch": {"values": [handle]}}, "platform": {"includes": [platform]}}


def indexed_videos(platform, handle):
    """The creator's latest videos already in Oriane's index (billed per returned video)."""
    data = server.oriane_post(API + "contents/search?projection=full&sort=publishedAt&limit=%d" % INDEX_LIMIT,
                              {"operator": "and", "filters": target(platform, handle)})
    return data["data"]["results"]


def live_events(platform, handle, after, out):
    """Fetch the creator's latest videos from the platform itself; yields progress and fills `out`.

    after: only videos published after this ISO time (the newest one already indexed), so nothing is paid twice.
    """
    filters = target(platform, handle)
    if after:
        filters["publishedAt"] = {"after": after}
    task = server.oriane_post(API + "contents/acquire/task?projection=full&limit=%d" % LIVE_LIMIT, {"filters": filters})["data"]["taskId"]
    started, state = time.time(), {}
    while time.time() - started < TASK_TIMEOUT:
        state = oriane_get("tasks/" + task)["data"]
        yield {"type": "progress", "step": "live", "done": state["successfulDataCount"], "total": state["dataCount"],
               "seconds": round(time.time() - started),
               "text": "Oriane is fetching @%s from %s" % (handle, PLATFORM_NAMES[platform])}
        if state["status"] in TASK_DONE and state["billingStatus"] not in ("pending", "processing"):
            break
        time.sleep(3)
    else:
        raise ApiError(504, "Oriane is still fetching @%s. Try again in a minute; nothing is lost." % handle)
    if state["status"] == "failed" and state.get("lastRunMessage"):   # e.g. "Instagram has no such profile."
        raise ApiError(404, "Oriane could not fetch @%s: %s" % (handle, state["lastRunMessage"]))
    if state["successfulDataCount"]:
        out.extend(oriane_get("contents/acquire/task/%s?limit=100" % task)["data"]["results"])


def slim(raw):
    """A video as stored: Oriane's row, flattened, without frame geometry (two thirds of its size)."""
    raw = server.flatten(raw)
    raw["frames"] = [{"timestampSeconds": f.get("timestampSeconds"), "url": f.get("url"),
                      "onScreenTextRegions": [{"text": r.get("text")} for r in f.get("onScreenTextRegions") or []]}
                     for f in raw.get("frames") or []]
    return raw


# ---------------------------------------------------------------- storage

def stored(platform, handle):
    with connect() as db:
        return db.execute("SELECT * FROM pulls WHERE platform = %s AND handle = %s", (platform, handle)).fetchone()


def save(platform, handle, videos, source, credits):
    with connect() as db:
        return db.execute(
            "INSERT INTO pulls (platform, handle, videos, source, credits) VALUES (%s, %s, %s, %s, %s)"
            " ON CONFLICT (platform, handle) DO UPDATE SET videos = EXCLUDED.videos, source = EXCLUDED.source,"
            " credits = pulls.credits + EXCLUDED.credits, pulled_at = now() RETURNING *",
            (platform, handle, Jsonb(videos), source, credits)).fetchone()


def load_snapshot(db):
    """Seed an empty `pulls` table from the committed snapshot (called from server.init_db)."""
    if not SNAPSHOT.exists() or db.execute("SELECT 1 FROM pulls LIMIT 1").fetchone():
        return
    for row in json.loads(SNAPSHOT.read_text()):
        db.execute("INSERT INTO pulls (platform, handle, videos, source, credits, pulled_at) VALUES (%s, %s, %s, %s, %s, %s)",
                   (row["platform"], row["handle"], Jsonb(row["videos"]), row["source"], row["credits"], row["pulledAt"]))


def dump_snapshot():
    with connect() as db:
        rows = db.execute('SELECT platform, handle, videos, source, credits, pulled_at AS "pulledAt" FROM pulls'
                          " ORDER BY pulled_at").fetchall()
    SNAPSHOT.write_bytes(server.dumps(rows))
    return len(rows)


# ---------------------------------------------------------------- pulling

def parse_target(body):
    """(platform, handle) from "@name", "name" or a profile URL; a URL decides the platform."""
    raw, platform = str(body.get("handle") or "").strip(), body.get("platform")
    m = URL_RE.search(raw)
    if m:
        platform, raw = m.group(1).lower(), m.group(2)
    handle = raw.split("?")[0].strip().strip("/").lstrip("@").lower()
    if platform not in server.PLATFORMS or not HANDLE_RE.fullmatch(handle):
        raise ApiError(400, "Paste a TikTok, Instagram or YouTube handle or profile link.")
    return platform, handle


def age_days(iso):
    return (datetime.now(timezone.utc) - datetime.fromisoformat(iso.replace("Z", "+00:00"))).days


def pull_events(body):
    """NDJSON events for one pull: progress lines, then {"type": "done", "pull": view}.

    A stored creator is answered from Postgres with no Oriane call unless body["refresh"] is set.
    """
    platform, handle = parse_target(body)
    row = stored(platform, handle)
    if row and not body.get("refresh"):
        yield {"type": "done", "pull": view(row, body.get("brand")), "stored": True}
        return
    if not os.environ.get("ORIANE_API_KEY"):
        raise ApiError(503, "Live pulls are off on this server (no Oriane key). The stored creators below still open.")
    name = PLATFORM_NAMES[platform]
    yield {"type": "progress", "step": "index", "text": "Looking for @%s in Oriane's %s index" % (handle, name)}
    videos = indexed_videos(platform, handle)
    credits, source = len(videos) * ROW_CREDITS, "index"
    newest = max((v.get("publishedAt") or "" for v in videos), default="")
    if not videos or age_days(newest) > STALE_DAYS:
        why = "Not in the index yet" if not videos else "Newest indexed video is %d days old" % age_days(newest)
        yield {"type": "progress", "step": "live", "text": "%s: asking Oriane to fetch @%s live" % (why, handle)}
        fresh = []
        yield from live_events(platform, handle, newest, fresh)
        known = {v["id"] for v in videos}
        fresh = [v for v in fresh if v["id"] not in known]
        credits += len(fresh) * ROW_CREDITS
        source = "index+live" if videos and fresh else "live" if fresh else source
        videos += fresh
    if not videos:
        raise ApiError(404, "Oriane found no public videos for @%s on %s. Check the handle and the platform." % (handle, name))
    print("pull %s/%s: %d videos, %s, %d credits" % (platform, handle, len(videos), source, credits), file=sys.stderr)
    yield {"type": "progress", "step": "save", "text": "Saving %d videos" % len(videos)}
    videos = sorted((slim(v) for v in videos), key=lambda v: v.get("publishedAt") or "", reverse=True)
    yield {"type": "done", "pull": view(save(platform, handle, videos, source, credits), body.get("brand")), "stored": False}


# ---------------------------------------------------------------- the view

def profile(row):
    videos = row["videos"]
    latest = videos[0]
    places = Counter(p for p in map(server.place_of, videos) if p)
    views = [v["viewsCount"] for v in videos if v.get("viewsCount") is not None]   # Instagram hides views on some posts
    return {**creator.profile(row["platform"], row["handle"], videos),
            "medianViews": int(statistics.median(views)) if views else None,
            "bio": latest.get("profileBio"), "emails": latest.get("profileEmails") or [],
            "location": latest.get("profileLocationCompleteAddress"),
            "filmedIn": [p for p, _ in places.most_common(3)],
            "following": latest.get("profileFollowingCount"), "posts": latest.get("profilePostsCount")}


def video_card(raw):
    return {"id": raw["id"], "url": server.post_url(raw), "thumb": raw.get("thumbnailMediaUrl"),
            "title": raw.get("title") or (raw.get("caption") or "").strip()[:140], "publishedAt": raw.get("publishedAt"),
            "views": raw.get("viewsCount"), "likes": raw.get("likesCount"), "comments": raw.get("commentsCount"),
            "er": raw.get("engagementRatePerViews"), "love": server.love_of(raw), "duration": raw.get("duration")}


def shown_brands(videos, rows):
    """Add to the brand rows what creator.aggregate can't see: a brand written in the frame, never said or tagged.

    Names that are also ordinary words (the catalog's context brands) are skipped: a frame gives no context.
    """
    by_name = {r["brand"]: r for r in rows}
    for raw in videos:
        for b in creator.CATALOG:
            row = by_name.get(b["name"])
            if b["context"] or (row and any(r["videoId"] == raw["id"] for r in row["receipts"])):
                continue
            q = server.on_screen_quote(raw, b["rx"])
            if not q:
                continue
            if not row:
                row = by_name[b["name"]] = {"brand": b["name"], "category": b["category"], "spoken": 0, "tagged": 0, "sponsored": 0,
                                            "organicViews": 0, "receipts": [], "organic": 0, "lastMention": None}
                rows.append(row)
            row["receipts"].append({"videoId": raw["id"], "kind": "onscreen", "views": raw.get("viewsCount") or 0,
                                    "publishedAt": raw.get("publishedAt"), "url": server.post_url(raw), "quote": q,
                                    "caption": raw.get("caption") or ""})
    for row in rows:
        row["shown"] = sum(r["kind"] == "onscreen" for r in row["receipts"])
        row["videos"] = len({r["videoId"] for r in row["receipts"]})
        row["lastMention"] = max((r["publishedAt"] or "" for r in row["receipts"]), default=None)
    rows.sort(key=lambda r: (-(r["spoken"] + r["tagged"] + r["sponsored"]), -r["shown"], -r["organicViews"]))
    return rows


def audience_love(videos):
    """Comment sentiment across the pulled videos, with the most liked comments as evidence."""
    scores = [s for s in map(server.love_of, videos) if s is not None]
    comments = [{"text": c.get("content"), "likes": c.get("likesCount") or 0, "handle": c.get("profileHandle"),
                 "sentiment": c.get("sentimentPolarity"), "url": server.post_url(v)}
                for v in videos for c in v.get("popularComments") or [] if c.get("content")]
    comments.sort(key=lambda c: -c["likes"])
    return {"score": round(statistics.mean(scores), 2) if scores else None, "videos": len(scores), "of": len(videos),
            "positive": sum(s > 0.2 for s in scores), "negative": sum(s < -0.2 for s in scores), "comments": comments[:6]}


def brand_receipts(videos, brand, variants):
    """Where the named brand turns up in the pulled videos: said, tagged, sponsored or written in the frame."""
    out = []
    for raw in videos:
        kind, _, q, _ = server.classify_channels(raw, brand, variants)
        if kind != "unverified" and q:
            out.append({"videoId": raw["id"], "kind": kind, "views": raw.get("viewsCount") or 0,
                        "publishedAt": raw.get("publishedAt"), "url": server.post_url(raw), "quote": q})
    return out


def view(row, brand=None):
    """Everything the page shows for one stored creator; `brand` adds the brand's own receipts and affinity score."""
    videos = row["videos"]
    brand, variants, _, _ = server.parse({"brand": brand, "variants": ""}) if str(brand or "").strip() else (None, [], None, None)
    check = server.check(videos, brand or NO_BRAND, variants)
    if not brand:   # no brand named: safety and performance stand alone, there is no affinity or total to show
        check = {k: check[k] for k in ("videos", "window", "safety", "performance", "moodboard")}
    return {"platform": row["platform"], "handle": row["handle"], "pulledAt": row["pulled_at"], "source": row["source"],
            "profile": profile(row), "videos": [video_card(v) for v in videos],
            "brands": shown_brands(videos, creator.aggregate(videos)), "love": audience_love(videos), "check": check,
            "brand": brand and {"name": brand, "receipts": brand_receipts(videos, brand, variants)}}


def summary(row):
    p = profile(row)
    return {k: p[k] for k in ("platform", "handle", "name", "pfp", "followers", "verified", "videos", "medianViews")} | {
        "pulledAt": row["pulled_at"], "location": p["location"] or (p["filmedIn"] or [None])[0]}


def list_pulls():
    with connect() as db:
        rows = db.execute("SELECT * FROM pulls ORDER BY pulled_at DESC").fetchall()
    return {"pulls": [summary(r) for r in rows], "live": bool(os.environ.get("ORIANE_API_KEY")),
            "rowCredits": ROW_CREDITS, "indexLimit": INDEX_LIMIT}


# ---------------------------------------------------------------- routes

def dispatch(handler):
    """GET /api/pulls: stored creators. POST /api/pulls/stream {handle, platform, brand, refresh}: pull, as NDJSON."""
    server.require_brand_user(handler.headers)
    path = handler.path.split("?")[0]
    if handler.command == "GET" and path == "/api/pulls":
        return list_pulls()
    if handler.command == "POST" and path == "/api/pulls/stream":
        return server.Stream(pull_events(server.digest.read_json(handler)))
    raise ApiError(404, "Not found.")


if __name__ == "__main__":
    if sys.argv[1:] == ["dump"]:
        print("%d creators written to %s" % (dump_snapshot(), SNAPSHOT))
    else:
        sys.exit(__doc__)
