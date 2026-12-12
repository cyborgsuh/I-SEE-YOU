"""Top-creators leaderboard: a one-time Oriane pull for a handful of brands, committed as a snapshot and shown at /leaderboard.

    ORIANE_API_KEY=... python3 backend/leaderboard.py pull [rows per brand]   # pays Oriane, rewrites the snapshot

The pull runs the dashboard's own search (parse, channel_query, store_results), so a leaderboard row and the brand's
full search show the same mentions and the same advocate score. The snapshot keeps Oriane's raw results; on start,
when the `leaderboard` table is empty, seed() stores them as ordinary searches, so the page needs no Oriane call.
"""
import gzip
import json
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from psycopg.types.json import Jsonb

import server
from server import ApiError, connect

SNAPSHOT = Path(__file__).parent / "fixtures" / "leaderboard.json.gz"
TOP = 12            # creators shown per brand
PULL_LIMIT = 30     # rows per brand; Oriane bills per row
# What the one-time pull asks for: the search form's own fields, plus a line saying why it is on the board.
BRANDS = [
    {"slug": "gta-6", "brand": "GTA 6", "variants": "GTA VI, Grand Theft Auto 6, Grand Theft Auto VI", "days": 30,
     "note": "Launched 19 Nov 2026"},
    {"slug": "huda-beauty", "brand": "Huda Beauty", "variants": "هدى بيوتي", "days": 365, "note": "Founded in Dubai"},
    {"slug": "talabat", "brand": "Talabat", "variants": "طلبات", "days": 365, "note": "Food delivery across the GCC"},
    {"slug": "careem", "brand": "Careem", "variants": "", "days": 365, "note": "Dubai's everything app"},
    {"slug": "al-baik", "brand": "Al Baik", "variants": "Albaik, البيك", "days": 365, "note": "Saudi fried chicken"},
    {"slug": "emirates", "brand": "Emirates", "variants": "Emirates Airline, Fly Emirates", "days": 365, "note": "Dubai's airline"},
    {"slug": "dyson", "brand": "Dyson", "variants": "Airwrap, دايسون", "days": 365, "note": "Sold across GCC malls"},
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS leaderboard (       -- one row per brand on /leaderboard, pointing at its stored search
  slug      text PRIMARY KEY,
  position  int  NOT NULL,
  note      text,
  search_id int  NOT NULL REFERENCES searches ON DELETE CASCADE,
  pulled_at timestamptz NOT NULL
);
"""

CACHE = {}
LOCK = threading.Lock()


def read_snapshot():
    if not SNAPSHOT.exists():
        return None
    with gzip.open(SNAPSHOT, "rt", encoding="utf-8") as f:
        return json.load(f)


def store(snapshot):
    """Replace the board with the snapshot's brands: each becomes a search (owned by nobody) with its classified mentions."""
    with connect() as db:
        db.execute("DELETE FROM searches WHERE id IN (SELECT search_id FROM leaderboard)")
    for i, b in enumerate(snapshot["brands"]):
        with connect() as db:
            sid = db.execute(
                "INSERT INTO searches (brand, params, total_count, total_views, created_at) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                (b["brand"], Jsonb(b["params"]), b["totalCount"], b["totalViews"], snapshot["pulledAt"])).fetchone()["id"]
            db.execute("INSERT INTO leaderboard (slug, position, note, search_id, pulled_at) VALUES (%s, %s, %s, %s, %s)",
                       (b["slug"], i, b.get("note"), sid, snapshot["pulledAt"]))
        server.store_results(sid, b["results"], b["brand"], b["params"]["variants"], b["params"].get("about", ()))
    CACHE.clear()


def seed():
    """On start: load the committed snapshot when the board is empty. Never calls Oriane."""
    with connect() as db:
        if db.execute("SELECT 1 FROM leaderboard LIMIT 1").fetchone():
            return
    snapshot = read_snapshot()
    if snapshot:
        store(snapshot)
        print("Leaderboard: loaded %d brands from the snapshot pulled %s" % (len(snapshot["brands"]), snapshot["pulledAt"][:10]), flush=True)


def kinds_of(c):
    """How this creator's mentions show the brand, as counts."""
    tagged = c["organic"] - c["spoken"] - c["seen"] - c["onscreen"]
    return {"spoken": c["spoken"], "tagged": tagged, "onscreen": c["onscreen"], "seen": c["seen"], "sponsored": c["sponsored"]}


def top_receipt(videos):
    """The creator's best evidence: an unpaid mention with a quote, said on camera first, then by views."""
    organic = [v for v in videos if v["kind"] in server.ORGANIC]
    if not organic:
        return None
    v = min(organic, key=lambda v: (not v["quote"], v["kind"] != "spoken", -(v["views"] or 0)))
    q = v["quote"] or {}
    return {"id": v["id"], "url": v["url"], "kind": v["kind"], "views": v["views"], "publishedAt": v["publishedAt"],
            "frame": q.get("frame") or v["thumb"], "caption": v["caption"],
            "quote": {k: q.get(k) for k in ("text", "hit", "start", "onScreen")} if q.get("text") else None}


def brand_board(row):
    data = server.load(row["search_id"])
    by_creator = {}
    for v in data["videos"]:
        by_creator.setdefault((v["platform"], v["handle"]), []).append(v)
    creators = []
    for c in data["creators"][:TOP]:
        creators.append({
            "brand": data["search"]["brand"], "slug": row["slug"], "searchId": row["search_id"],
            "platform": c["platform"], "handle": c["handle"], "name": c["name"], "pfp": c["pfp"], "verified": c["verified"],
            "profileUrl": c["profileUrl"], "followers": c["followers"], "views": c["views"], "mentions": c["organic"] + c["sponsored"],
            "kinds": kinds_of(c), "love": c["love"], "hasEmail": bool(c["emails"]), "location": c["location"],
            "score": c["score"], "receipt": top_receipt(by_creator.get((c["platform"], c["handle"]), []))})
    return {"slug": row["slug"], "brand": data["search"]["brand"], "note": row["note"], "searchId": row["search_id"],
            "params": data["search"]["params"], "analyzed": len(data["videos"]), "totalCount": data["search"]["totalCount"],
            "advocates": len(data["creators"]), "creators": creators}


def board():
    """GET /api/leaderboard: per brand and overall, the top creators by advocate score. Built once from Postgres."""
    with LOCK:
        if "board" not in CACHE:
            with connect() as db:
                rows = db.execute("SELECT slug, note, search_id, pulled_at FROM leaderboard ORDER BY position").fetchall()
            brands = [brand_board(r) for r in rows]
            # Overall: creators who said or wrote the brand; a name that is only text in the frame stays on its brand's tab.
            overall = sorted((c for b in brands for c in b["creators"] if c["kinds"]["spoken"] + c["kinds"]["tagged"]),
                             key=lambda c: (-c["score"]["total"], -c["views"]))
            CACHE["board"] = {"pulledAt": rows[0]["pulled_at"] if rows else None, "brands": brands, "overall": overall[:TOP * 2]}
        return CACHE["board"]


def sample_digest():
    """A weekly report built from the board's first brand with a week of mentions: (digest-like row, search id, videos, since).
    Real videos from the snapshot: the ones published in the 7 days before the pull, or failing that the latest eight."""
    import digest
    with connect() as db:
        rows = db.execute("SELECT search_id, pulled_at FROM leaderboard ORDER BY position").fetchall()
    best = None
    for r in rows:
        data = server.load(r["search_id"])
        videos = sorted((v for v in data["videos"] if v["kind"] in digest.KIND_LABEL and v.get("publishedAt")),
                        key=lambda v: v["publishedAt"], reverse=True)
        since = r["pulled_at"] - timedelta(days=digest.EVERY_DAYS)
        week = [v for v in videos if v["publishedAt"][:10] >= since.date().isoformat()]
        if len(week) < 3 and videos:
            week = videos[:digest.MAX_ITEMS]
            since = datetime.fromisoformat(week[-1]["publishedAt"].replace("Z", "+00:00"))
        if week and (best is None or len(week) > len(best[2])):
            search = data["search"]
            d = {"id": None, "brand": search["brand"], "email": "you@brand.com", "token": "sample",
                 "params": {k: search["params"].get(k) for k in ("variants", "platform", "lang")}}
            best = (d, r["search_id"], sorted(week, key=lambda v: -(v["views"] or 0)), since, r["pulled_at"])
            if len(week) >= digest.MAX_ITEMS:
                break
    return best


def pull(limit=PULL_LIMIT):
    """Pay Oriane once per brand and rewrite the snapshot. One page each, the same query the search box sends."""
    out = []
    for b in BRANDS:
        brand, variants, filters, params = server.parse({"brand": b["brand"], "variants": b["variants"], "days": b["days"]})
        try:
            data = server.oriane(server.channel_query(brand, variants, filters), limit, "transcriptRelevance", 0)
        except ApiError as e:
            print("%s: skipped (%s)" % (brand, e), file=sys.stderr)
            continue
        results = data["data"]["results"]
        total = (data["metadata"].get("pagination") or {}).get("totalCount", len(results))
        print("%s: %d rows of %s" % (brand, len(results), total), flush=True)
        if results:
            out.append({"slug": b["slug"], "brand": brand, "note": b["note"], "params": params, "totalCount": total,
                        "totalViews": data["data"]["aggregations"].get("totalViewsCount") or 0, "results": results})
    if not out:
        raise SystemExit("Nothing pulled; the snapshot is unchanged.")
    snapshot = {"pulledAt": datetime.now(timezone.utc).isoformat(timespec="seconds"), "source": "Oriane contents search", "brands": out}
    SNAPSHOT.parent.mkdir(exist_ok=True)
    with gzip.open(SNAPSHOT, "wt", encoding="utf-8") as f:
        json.dump(snapshot, f, ensure_ascii=False, separators=(",", ":"))
    store(snapshot)
    print("Wrote %s (%d brands, %d KB)" % (SNAPSHOT, len(out), SNAPSHOT.stat().st_size // 1024))


if __name__ == "__main__":
    if sys.argv[1:2] != ["pull"]:
        raise SystemExit(__doc__)
    server.init_db()
    pull(int(sys.argv[2]) if len(sys.argv) > 2 else PULL_LIMIT)
