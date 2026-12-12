"""Compare (/compare): share of voice for a brand against 1-3 rivals, and the competitor steal list.

Every brand's numbers come from one saved brand search (`searches` / `mentions` / `videos`, written by
server.search_events). A brand that already has a saved search with the same parameters is read from Postgres and
costs nothing; only brands not stored yet go to Oriane. A comparison itself is one row in `comparisons` pointing at
those searches, so reopening it never calls Oriane. Nothing here is estimated: every count is a count of stored videos.

  parse_request -> run (stream: one event per brand, then the board) -> build (board + steal list from Postgres)
  export / seed: the committed snapshot (fixtures/compare_snapshot.json.gz) that fills an empty database on start.
"""
import gzip
import json
import os
import re
import sys
from pathlib import Path

from psycopg.types.json import Jsonb

import creator
import server
from server import ApiError, connect

SNAPSHOT = Path(__file__).resolve().parent / "fixtures" / "compare_snapshot.json.gz"
MENTION = (*server.ORGANIC, "sponsored")   # the brand is really in the video; leaves out its own account and unverified matches
MAX_RIVALS = 3
STEAL_LIMIT = 40
PLACES = 6

SCHEMA = """
CREATE TABLE IF NOT EXISTS comparisons (
  id         serial PRIMARY KEY,
  user_id    int REFERENCES users ON DELETE CASCADE,   -- NULL: shipped with the snapshot, visible to everyone
  brand      text NOT NULL,                            -- your brand
  rivals     text[] NOT NULL,
  scope      jsonb NOT NULL,                           -- filters shared by every brand: platform, lang, days, country
  search_ids int[] NOT NULL,                           -- one saved search per brand: yours, then the rivals in order
  fresh      text[] NOT NULL DEFAULT '{}',             -- brands pulled from Oriane the last time it ran
  created_at timestamptz NOT NULL DEFAULT now()
);
"""

# A saved search the user may read: their own, or one shipped with the snapshot.
VISIBLE = "(user_id IS NOT DISTINCT FROM %s OR user_id IS NULL)"


# ---------- request

def parse_request(body):
    """-> (brand names: yours first, scope). Each name is validated by server.parse when its search is resolved."""
    if not isinstance(body, dict):
        raise ApiError(400, "Invalid request.")
    rivals = body.get("rivals") or []
    if isinstance(rivals, str):
        rivals = rivals.split(",")
    names = [" ".join(str(n).split()) for n in [body.get("brand") or "", *rivals]]
    names = [n for n in names if n]
    if len({n.lower() for n in names}) != len(names):
        raise ApiError(400, "Each brand can appear only once.")
    if not body.get("brand") or not 2 <= len(names) <= MAX_RIVALS + 1:
        raise ApiError(400, "Enter your brand and 1 to %d rivals." % MAX_RIVALS)
    scope = {"platform": body.get("platform", "all"), "lang": body.get("lang", "any"), "days": body.get("days", 365)}
    if body.get("country"):
        scope["country"] = body["country"]
    return names, scope


def saved_search(brand, params, user_id):
    """The latest saved search for this brand with exactly these parameters, however old."""
    with connect() as db:
        return db.execute(
            'SELECT id, brand, params, total_count AS "totalCount", total_views AS "totalViews", created_at AS "createdAt"'
            " FROM searches WHERE lower(brand) = lower(%s) AND params = %s AND " + VISIBLE + " ORDER BY id DESC LIMIT 1",
            (brand, Jsonb(params), user_id)).fetchone()


# ---------- run

def run(body, user):
    """Resolve each brand to a saved search (storage first, Oriane only for the missing ones), save the comparison,
    and yield progress: {"type": "brand", ...} per brand, then {"type": "done", "data": board}."""
    names, scope = parse_request(body)
    parsed = [server.parse({"brand": n, **scope}) for n in names]
    scope = {k: v for k, v in parsed[0][3].items() if k in ("platform", "lang", "days", "country")}   # as normalised by parse
    stored = [saved_search(p[0], p[3], user["id"]) for p in parsed]
    missing = [p[0] for p, s in zip(parsed, stored) if not s]
    if missing and not os.environ.get("ORIANE_API_KEY"):
        raise ApiError(409, "Not stored yet: %s. Live search is off here (no ORIANE_API_KEY), so only brands already "
                       "saved in Postgres can be compared." % ", ".join(missing))
    search_ids, fresh = [], []
    for p, hit in zip(parsed, stored):
        if hit:
            sid = hit["id"]
        else:
            for event in server.search_events(*p, user=user, progress=False):
                pass
            sid = event["data"]["search"]["id"]
            fresh.append(p[0])
        search_ids.append(sid)
        yield {"type": "brand", "brand": p[0], "source": "storage" if hit else "oriane"}
    cid = save(user["id"], names, scope, search_ids, fresh)
    yield {"type": "done", "data": build(cid, user)}


def save(user_id, names, scope, search_ids, fresh):
    """One row per (user, brand set, scope): running the same comparison again updates it."""
    with connect() as db:
        row = db.execute(
            "SELECT id FROM comparisons WHERE user_id IS NOT DISTINCT FROM %s AND lower(brand) = lower(%s)"
            " AND lower(rivals::text) = lower(%s::text[]::text) AND scope = %s", (user_id, names[0], names[1:], Jsonb(scope))).fetchone()
        if row:
            db.execute("UPDATE comparisons SET search_ids = %s, fresh = %s, created_at = now() WHERE id = %s",
                       (search_ids, fresh, row["id"]))
            return row["id"]
        return db.execute(
            "INSERT INTO comparisons (user_id, brand, rivals, scope, search_ids, fresh) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            (user_id, names[0], names[1:], Jsonb(scope), search_ids, fresh)).fetchone()["id"]


def list_saved(user):
    with connect() as db:
        return db.execute(
            'SELECT id, brand, rivals, scope, created_at AS "createdAt" FROM comparisons WHERE ' + VISIBLE +
            " ORDER BY created_at DESC, id DESC LIMIT 30", (user["id"],)).fetchall()


# ---------- board (Postgres only)

def creator_key(raw):
    return raw["platform"], raw["profileHandle"].lower()


def weighted_love(raws):
    """Audience love over some videos: comment sentiment (-1..1) weighted by Oriane's confidence. (love, videos measured)."""
    loved = [(server.love_of(r), r.get("commentsGlobalSentimentPolarityConfidence") or 0) for r in raws]
    loved = [(p, w) for p, w in loved if p is not None]
    return (round(sum(p * w for p, w in loved) / sum(w for _, w in loved), 2) if loved else None), len(loved)


def mean(rows, key):
    vals = [r["raw"][key] for r in rows if r["raw"].get(key) is not None]
    return sum(vals) / len(vals) if vals else None


def places(rows, field):
    """Mentions, views and creators per city or country, biggest first. Videos without a location are left out."""
    out = {}
    for r in rows:
        name = r["raw"].get(field) or (r["raw"].get("locationCountryCode") if field == "locationCountry" else None)
        if not name:
            continue
        p = out.setdefault(name, {"name": name, "mentions": 0, "views": 0, "who": set()})
        p["mentions"] += 1
        p["views"] += r["raw"].get("viewsCount") or 0
        p["who"].add(creator_key(r["raw"]))
    ranked = sorted(out.values(), key=lambda p: (-p["mentions"], -p["views"]))[:PLACES]
    return [{"name": p["name"], "mentions": p["mentions"], "views": p["views"], "creators": len(p["who"])} for p in ranked]


def brand_stats(search, rows):
    """One column of the board, from one saved search's stored videos."""
    mentions = [r for r in rows if r["kind"] in MENTION]
    who = {}
    for r in mentions:
        who.setdefault(creator_key(r["raw"]), []).append(r["raw"])
    love, love_videos = weighted_love([r["raw"] for r in mentions])
    kinds = {k: sum(r["kind"] == k for r in mentions) for k in MENTION}
    return {
        "brand": search["brand"], "searchId": search["id"], "searchedAt": search["createdAt"],
        "indexed": search["totalCount"],                       # videos Oriane matched for the brand; the search stored the top ones
        "analyzed": len(rows),
        "mentions": len(mentions), "views": sum(r["raw"].get("viewsCount") or 0 for r in mentions),
        "creators": len(who),
        "kinds": {"said": kinds["spoken"], "tagged": kinds["tagged"], "onScreen": kinds["onscreen"],
                  "seen": kinds["seen"], "paid": kinds["sponsored"]},
        "love": love, "loveVideos": love_videos,
        "contactReady": sum(any(raw.get("profileEmails") for raw in raws) for raws in who.values()),
        "located": sum(bool(r["raw"].get("locationCity") or r["raw"].get("locationCountry") or r["raw"].get("locationCountryCode"))
                       for r in mentions),
        "cities": places(mentions, "locationCity"), "countries": places(mentions, "locationCountry"),
    }


def receipt(row, rival):
    """The proof for one mention: quote (or the caption when the brand is only written), link, views, date."""
    raw, q = row["raw"], row["quote"] or {}
    return {"rival": rival, "kind": row["kind"], "platform": raw["platform"], "handle": raw["profileHandle"],
            "url": server.post_url(raw), "views": raw.get("viewsCount") or 0, "publishedAt": raw.get("publishedAt"),
            "frame": q.get("frame") or raw.get("thumbnailMediaUrl"),
            "quote": {k: q.get(k) for k in ("text", "hit", "start")} if q.get("text") else None,
            "onScreen": bool(q.get("onScreen")), "caption": (raw.get("caption") or "")[:220] or None}


def steal_list(brand, rival_rows, user_id):
    """Creators with a real mention of a rival who are in none of the videos stored for `brand`, best first.

    "Never mentioned you" is checked against every saved search of the brand, not just this comparison's."""
    with connect() as db:
        yours = db.execute(
            "SELECT v.platform, lower(v.handle) AS handle FROM mentions m"
            " JOIN searches s ON s.id = m.search_id JOIN videos v ON v.id = m.video_id"
            " WHERE lower(s.brand) = lower(%s) AND m.kind <> 'unverified' AND " + VISIBLE.replace("user_id", "s.user_id") +
            " GROUP BY v.platform, lower(v.handle)", (brand, user_id)).fetchall()
        checked = db.execute(
            "SELECT count(DISTINCT m.video_id) AS n FROM mentions m JOIN searches s ON s.id = m.search_id"
            " WHERE lower(s.brand) = lower(%s) AND " + VISIBLE.replace("user_id", "s.user_id"), (brand, user_id)).fetchone()["n"]
    known = {(r["platform"], r["handle"]) for r in yours}
    found = {}
    for rival, rows in rival_rows:
        for r in rows:
            if r["kind"] in MENTION and creator_key(r["raw"]) not in known:
                found.setdefault(creator_key(r["raw"]), []).append((rival, r))
    out = []
    for hits in found.values():
        hits = list({r["raw"]["id"] + rival: (rival, r) for rival, r in hits}.values())
        raws = [r["raw"] for _, r in hits]
        organic = [r for _, r in hits if r["kind"] in server.ORGANIC]
        love, _ = weighted_love(raws)
        said = sum(r["kind"] == "spoken" for r in organic)
        score = server.score(len(organic), said, sum(r["raw"].get("viewsCount") or 0 for r in organic),
                             mean(organic, "engagementRatePerViews"), mean(organic, "engagementRatePerFollowers"),
                             mean(organic, "viewsRatePerFollowers"), love)
        best = max(hits, key=lambda h: (bool((h[1]["quote"] or {}).get("text")), h[1]["kind"] == "spoken", h[1]["raw"].get("viewsCount") or 0))
        first = raws[0]
        out.append({
            "platform": first["platform"], "handle": first["profileHandle"], "name": first.get("profileDisplayName"),
            "pfp": first.get("profilePictureUrl"), "profileUrl": server.profile_url(first["platform"], first["profileHandle"]),
            "followers": max((r.get("profileFollowersCount") or 0 for r in raws), default=0) or None,
            "location": next((server.place_of(r) for r in raws if server.place_of(r)), None),
            "rivals": sorted({rival for rival, _ in hits}), "videos": len(hits), "said": said,
            "paid": sum(r["kind"] == "sponsored" for _, r in hits),
            "views": sum(r.get("viewsCount") or 0 for r in raws), "love": love,
            "emails": list(dict.fromkeys(e for r in raws for e in r.get("profileEmails") or []))[:3],
            "score": score["total"], "receipt": receipt(best[1], best[0]),
        })
    out.sort(key=lambda c: (-c["score"], -c["views"]))
    return {"creators": out[:STEAL_LIMIT], "total": len(out), "checkedVideos": checked, "knownCreators": len(known)}


def build(cid, user):
    """The whole page for one saved comparison, read from Postgres: no Oriane call."""
    with connect() as db:
        c = db.execute('SELECT id, brand, rivals, scope, search_ids, fresh, created_at AS "createdAt" FROM comparisons'
                       " WHERE id = %s AND " + VISIBLE, (cid, user["id"])).fetchone()
        if not c:
            raise ApiError(404, "Comparison not found.")
        searches = {s["id"]: s for s in db.execute(
            'SELECT id, brand, total_count AS "totalCount", created_at AS "createdAt" FROM searches WHERE id = ANY(%s)',
            (c["search_ids"],)).fetchall()}
        rows = {sid: [] for sid in c["search_ids"]}
        for r in db.execute("SELECT m.search_id, v.raw, m.kind, m.quote FROM mentions m JOIN videos v ON v.id = m.video_id"
                            " WHERE m.search_id = ANY(%s) ORDER BY v.views DESC", (c["search_ids"],)).fetchall():
            rows[r["search_id"]].append(r)
    if len(searches) != len(c["search_ids"]):
        raise ApiError(410, "A search behind this comparison was deleted. Run it again.")
    brands = [brand_stats(searches[sid], rows[sid]) for sid in c["search_ids"]]
    for b in brands:
        b["source"] = "oriane" if b["brand"] in c["fresh"] else "storage"
    for key in ("mentions", "views", "indexed"):
        total = sum(b[key] for b in brands)
        for b in brands:
            b.setdefault("share", {})[key] = round(100 * b[key] / total, 1) if total else None
    rivals = [(searches[sid]["brand"], rows[sid]) for sid in c["search_ids"][1:]]
    return {"id": c["id"], "brand": brands[0]["brand"], "rivals": [b["brand"] for b in brands[1:]], "scope": c["scope"],
            "createdAt": c["createdAt"], "brands": brands, "steal": steal_list(brands[0]["brand"], rivals, user["id"])}


# ---------- routes

def dispatch(handler):
    """GET /api/compare (saved list), GET /api/compare/<id> (board), POST /api/compare (run and save, streamed)."""
    user = server.require_brand_user(handler.headers)
    path = handler.path.split("?")[0].rstrip("/")
    one = re.fullmatch(r"/api/compare/(\d+)", path)
    if handler.command == "GET" and one:
        return build(int(one.group(1)), user)
    if handler.command == "GET" and path == "/api/compare":
        return {"comparisons": list_saved(user), "live": bool(os.environ.get("ORIANE_API_KEY")),
                "videosPerBrand": server.SEARCH_LIMIT, "maxRivals": MAX_RIVALS}
    if handler.command == "POST" and path == "/api/compare":
        body = creator.read_json(handler)
        parse_request(body)                      # reject a bad form before the stream starts
        return server.Stream(run(body, user))
    raise ApiError(404, "Not found.")


# ---------- snapshot: the saved comparisons shipped with the repo

def export(path=SNAPSHOT):
    """Write every saved comparison with its searches, mentions and videos. `python3 backend/compare.py export`."""
    with connect() as db:
        comparisons = db.execute("SELECT brand, rivals, scope, search_ids, created_at FROM comparisons ORDER BY id").fetchall()
        sids = sorted({sid for c in comparisons for sid in c["search_ids"]})
        searches = db.execute("SELECT id, brand, params, total_count, total_views, fetch_ms, created_at FROM searches"
                              " WHERE id = ANY(%s) ORDER BY id", (sids,)).fetchall()
        mentions = db.execute("SELECT search_id, video_id, kind, hits, quote, channels FROM mentions WHERE search_id = ANY(%s)"
                              " ORDER BY search_id, video_id", (sids,)).fetchall()
        videos = db.execute("SELECT raw FROM videos WHERE id IN (SELECT video_id FROM mentions WHERE search_id = ANY(%s)) ORDER BY id",
                            (sids,)).fetchall()
    data = {"comparisons": comparisons, "searches": searches, "mentions": mentions, "videos": [v["raw"] for v in videos]}
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=9) as f:
        json.dump(json.loads(server.dumps(data)), f, ensure_ascii=False, separators=(",", ":"))
    return {k: len(v) for k, v in data.items()}


def seed(path=SNAPSHOT):
    """On start: when no comparison is stored yet, load the committed snapshot (real Oriane results saved earlier), so
    a new machine opens /compare with data and no Oriane key. Searches get new ids; they go to the demo user when
    DEMO_NO_AUTH made one, else to nobody (visible to everyone on /compare)."""
    if not path.exists():
        return 0
    with connect() as db:
        if db.execute("SELECT 1 FROM comparisons LIMIT 1").fetchone():
            return 0
        data = json.loads(gzip.open(path, "rt", encoding="utf-8").read())
        owner = db.execute("SELECT id FROM users WHERE email = %s", (creator.DEMO_EMAIL,)).fetchone() if creator.demo_no_auth() else None
        owner = owner["id"] if owner else None
        with db.cursor() as cur:
            cur.executemany(server.VIDEO_UPSERT.split("ON CONFLICT")[0] + "ON CONFLICT (id) DO NOTHING",
                            [server.video_row(v) for v in data["videos"]])
        ids = {}
        for s in data["searches"]:
            ids[s["id"]] = db.execute(
                "INSERT INTO searches (brand, params, total_count, total_views, fetch_ms, created_at, user_id)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (s["brand"], Jsonb(s["params"]), s["total_count"], s["total_views"], s["fetch_ms"], s["created_at"], owner)).fetchone()["id"]
        with db.cursor() as cur:
            cur.executemany(
                "INSERT INTO mentions (search_id, video_id, kind, hits, quote, channels) VALUES (%s, %s, %s, %s, %s, %s)",
                [(ids[m["search_id"]], m["video_id"], m["kind"], m["hits"], Jsonb(m["quote"]) if m["quote"] else None,
                  Jsonb(m["channels"])) for m in data["mentions"]])
        for c in data["comparisons"]:
            db.execute("INSERT INTO comparisons (user_id, brand, rivals, scope, search_ids, created_at) VALUES (%s, %s, %s, %s, %s, %s)",
                       (owner, c["brand"], c["rivals"], Jsonb(c["scope"]), [ids[i] for i in c["search_ids"]], c["created_at"]))
    return len(data["comparisons"])


if __name__ == "__main__":
    if sys.argv[1:] == ["export"]:
        print(export())
    else:
        sys.exit("usage: python3 backend/compare.py export")
