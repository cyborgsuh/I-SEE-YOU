"""MCP server for Unprompted: POST /mcp speaks JSON-RPC over streamable HTTP (initialize, tools/list, tools/call),
so an AI agent can do what the web app does. Every tool calls the same functions as the web routes; GET /mcp is the
human page (endpoint, tools, client config)."""
import html
import json
import re

import creator
import server
from psycopg.types.json import Jsonb
from server import ApiError

NAME, VERSION = "unprompted", "1.0.0"
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
ROW_CREDITS = 48   # Oriane's price per result row at projection=full (GET /rest/wallet/pricing, search_contents_full)
SEARCH_COST = server.SEARCH_LIMIT * ROW_CREDITS                       # worst case: a full page of results
LOOK_COST = SEARCH_COST + server.VISUAL_LIMIT * ROW_CREDITS + 2       # plus the visual page and the look's asset
CHECK_COST = 30 * ROW_CREDITS                                         # the creator's 30 latest videos
PRICING = "Oriane bills %d credits per video returned" % ROW_CREDITS
LIMIT_DOC = "How many creators to return, best first."

INSTRUCTIONS = (
    "I SEE YOU finds creators who say or show a brand on camera without being paid, with the receipts (quote, "
    "timestamp, video link, views, date). Credits: find_advocates and score_check_creator call Oriane and spend "
    "thousands of credits per call (billed per video returned); list_saved_searches, open_saved_search and "
    "get_creator_receipts read stored results and are free. "
    "Both store what they pull in Postgres and return it for free on every later call unless fresh is true. "
    "Start with list_saved_searches and reopen a saved search when one fits; ask the user before a call that spends "
    "credits. Ready-made skills are served as prompts: unprompted-shortlist and unprompted-outreach. "
    "Everything returned is real social content: never invent creators, quotes or numbers around it.")


def _obj(props, required=()):
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


LIMIT = {"type": "integer", "minimum": 1, "maximum": 50, "default": 10, "description": LIMIT_DOC}
OUTREACH = {"type": "boolean", "default": False}

TOOLS = [
    {
        "name": "list_saved_searches",
        "title": "List saved searches",
        "cost": "Free",
        "description": "FREE (no Oriane credits). The 20 latest brand searches already run, with their id, brand, filters, "
                       "date and how many videos were analyzed. Call this first: if the brand is here, reopen it with "
                       "open_saved_search instead of paying for a new find_advocates.",
        "inputSchema": _obj({}),
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "open_saved_search",
        "title": "Reopen a saved search",
        "cost": "Free",
        "description": "FREE (no Oriane credits). Reopen a saved search by id: the ranked advocates (unpaid creators who said, "
                       "tagged or showed the brand) with score, followers, organic views, audience sentiment, contact emails and "
                       "their top receipt. Same output as find_advocates. This is the cheap path: prefer it whenever "
                       "list_saved_searches has the brand.",
        "inputSchema": _obj({
            "search_id": {"type": "integer", "description": "Id from list_saved_searches or find_advocates."},
            "limit": LIMIT,
            "outreach_ready_only": {**OUTREACH, "description": "Only creators with a public contact email."},
            "location": {"type": "string", "description": "Only creators whose city or country contains this text (e.g. Dubai)."},
        }, ["search_id"]),
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "get_creator_receipts",
        "title": "Get a creator's receipts",
        "cost": "Free",
        "description": "FREE (no Oriane credits). The receipts for one creator in a saved search: every video where they said or "
                       "showed the brand, with the quote, its timestamp in seconds, the video URL, views, publish date, whether "
                       "it was unpaid or sponsored, the audience sentiment of the comments (-1..1) and the creator's contact email.",
        "inputSchema": _obj({
            "search_id": {"type": "integer", "description": "Id from list_saved_searches or find_advocates."},
            "handle": {"type": "string", "description": "Creator handle, with or without @."},
            "platform": {"type": "string", "enum": list(server.PLATFORMS),
                         "description": "Only needed when the handle exists on several platforms in this search."},
        }, ["search_id", "handle"]),
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "find_advocates",
        "title": "Find a brand's advocates",
        "cost": "Up to %d Oriane credits (%d with a product look)" % (SEARCH_COST, LOOK_COST),
        "description": "COSTS ORIANE CREDITS. %s: up to %d for a new search (%d videos), up to %d with `look` (a second, "
                       "visual query). Every search is stored in Postgres: the same brand and filters again return the stored "
                       "search for FREE, whatever its age, unless `fresh` is true. Check list_saved_searches first and ask "
                       "the user before spending. Searches Oriane's video index for creators "
                       "who say the brand on camera, write it, or show it, drops the brand's own and sponsored posts, and returns "
                       "the ranked unpaid advocates with their top receipt. The search is saved: use the returned search_id with "
                       "get_creator_receipts and open_saved_search for free."
                       % (PRICING, SEARCH_COST, server.SEARCH_LIMIT, LOOK_COST),
        "inputSchema": _obj({
            "brand": {"type": "string", "description": "Brand name, 2-60 characters."},
            "variants": {"type": "array", "items": {"type": "string"}, "maxItems": 5,
                         "description": "Other spellings or nicknames, e.g. how speech-to-text hears it."},
            "about": {"type": "array", "items": {"type": "string"}, "maxItems": 5,
                      "description": "What the brand sells (e.g. candle, lipstick): needed nearby when the name is also an everyday word."},
            "look": {"type": "string", "maxLength": 300,
                     "description": "What the product looks like (e.g. 'matte black water bottle with a gold cap'). Adds visual "
                                    "matches: videos where it is seen but never said. Costs more credits."},
            "country": {"type": "string", "description": "Creator country: name or 2-letter code (e.g. UAE, AE, Saudi Arabia)."},
            "city": {"type": "string", "description": "Creator city (e.g. Dubai)."},
            "platform": {"type": "string", "enum": ["all", *server.PLATFORMS], "default": "all"},
            "lang": {"type": "string", "enum": ["any", *server.LANGS], "default": "any", "description": "Spoken language."},
            "days": {"type": "integer", "enum": [30, 90, 365, 0], "default": 365, "description": "Published in the last N days; 0 = any time."},
            "outreach_ready_only": {**OUTREACH, "description": "Only videos from creators with a public contact email (filters the search itself)."},
            "limit": LIMIT,
            "fresh": {"type": "boolean", "default": False,
                      "description": "Pay for a new search even when this brand and filters are already stored."},
        }, ["brand"]),
        "annotations": {"readOnlyHint": False, "openWorldHint": True},
    },
    {
        "name": "score_check_creator",
        "title": "Score-check a creator",
        "cost": "Up to %d Oriane credits (free once stored)" % CHECK_COST,
        "description": "COSTS ORIANE CREDITS. %s: up to %d, unless this creator was ever checked for this brand: checks "
                       "are stored in Postgres and returned for FREE unless `fresh` is true. Pulls the creator's 30 latest videos "
                       "and scores them 0-100: brand "
                       "safety (flagged videos with quotes), performance against their following, and affinity (how often they "
                       "mention the brand), with a verdict: Ready to pitch, Review first or Risky." % (PRICING, CHECK_COST),
        "inputSchema": _obj({
            "brand": {"type": "string"},
            "platform": {"type": "string", "enum": list(server.PLATFORMS)},
            "handle": {"type": "string", "description": "Creator handle, with or without @."},
            "variants": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
            "fresh": {"type": "boolean", "default": False, "description": "Ignore the stored check and pay for a new one."},
        }, ["brand", "platform", "handle"]),
        "annotations": {"readOnlyHint": False, "openWorldHint": True},
    },
]


# ---------- tools

def _csv(value):
    return ",".join(str(v) for v in value) if isinstance(value, list) else str(value or "")


def _limit(args):
    try:
        return max(1, min(50, int(args.get("limit") or 10)))
    except (TypeError, ValueError):
        raise ApiError(400, "limit must be a number from 1 to 50.")


def _search_id(args):
    sid = args.get("search_id")
    if isinstance(sid, bool) or not str(sid).isdigit():
        raise ApiError(400, "search_id must be the number from list_saved_searches or find_advocates.")
    return int(sid)


def _handle(args):
    return str(args.get("handle") or "").strip().lstrip("@")


def receipt(v):
    """One video as evidence: where the brand is said or shown, and how it did."""
    q = v.get("quote") or {}
    return {"kind": v["kind"], "platform": v["platform"], "videoUrl": v["url"], "views": v["views"],
            "publishedAt": v["publishedAt"], "quote": q.get("text"),
            "quoteSource": None if not q else "on-screen text" if q.get("onScreen") else "spoken",
            "timestampSeconds": q.get("start"), "frameUrl": q.get("frame") or v.get("thumb"),
            "channels": v["channels"], "language": v.get("lang"), "audienceSentiment": v.get("love"),
            "engagementRatePerViews": v.get("er"), "caption": v.get("caption") or None}


def advocates(data, limit, email_only=False, location=""):
    """load()'s dashboard, cut down to what an agent needs: the ranked creators, each with their best receipt."""
    videos = {v["id"]: v for v in data["videos"]}
    place = " ".join(str(location or "").lower().split())
    creators = [c for c in data["creators"] if (c["emails"] or not email_only) and place in (c["location"] or "").lower()]
    out = []
    for c in creators[:limit]:
        mine = [videos[i] for i in c["videoIds"] if i in videos and videos[i]["kind"] in server.ORGANIC]
        mine.sort(key=lambda v: (not (v.get("quote") or {}).get("text"), -v["views"]))
        check = data["checks"].get("%s:%s" % (c["platform"], c["handle"]))
        out.append({
            "handle": c["handle"], "platform": c["platform"], "name": c["name"], "profileUrl": c["profileUrl"],
            "followers": c["followers"], "verified": c["verified"], "location": c["location"],
            "advocateScore": c["score"]["total"], "unpaidVideos": c["organic"], "saidOnCamera": c["spoken"],
            "seenNotSaid": c["seen"], "sponsoredVideos": c["sponsored"], "unpaidViews": c["views"],
            "audienceSentiment": c["love"], "contactEmails": c["emails"],
            "scoreCheck": {"total": check["total"], "verdict": check["verdict"]} if check else None,
            "topReceipt": receipt(mine[0]) if mine else None,
        })
    s = data["search"]
    return {"searchId": s["id"], "brand": s["brand"], "filters": s["params"], "searchedAt": s["createdAt"],
            "videosAnalyzed": len(data["videos"]), "videosMatchedInOriane": s["totalCount"],
            "advocatesFound": len(creators), "advocates": out,
            "next": "get_creator_receipts(search_id=%d, handle=...) lists every receipt for one creator, free." % s["id"]}


def list_saved_searches(args, user):
    rows = server.list_searches(user)
    return {"searches": [{"searchId": r["id"], "brand": r["brand"], "filters": r["params"], "searchedAt": r["createdAt"],
                          "videosAnalyzed": r["analyzed"], "videosMatchedInOriane": r["totalCount"]} for r in rows],
            "next": "open_saved_search(search_id=...) reopens one for free."}


def open_saved_search(args, user):
    return advocates(server.load(_search_id(args)), _limit(args), bool(args.get("outreach_ready_only")), args.get("location"))


def find_advocates(args, user):
    body = {k: args[k] for k in ("brand", "look", "country", "city") if args.get(k) is not None}
    body.update(variants=_csv(args.get("variants")), about=args.get("about") or [],
                platform=args.get("platform") or "all", lang=args.get("lang") or "any",
                days=365 if args.get("days") is None else args["days"], emailOnly=bool(args.get("outreach_ready_only")))
    limit = _limit(args)
    brand, _, _, params = server.parse(body)
    if not args.get("fresh"):
        # Credits are short: the same brand and filters, at any age, come back from Postgres instead of Oriane.
        with server.connect() as db:
            saved = db.execute("SELECT id FROM searches WHERE lower(brand) = lower(%s) AND params = %s AND user_id = %s"
                               " ORDER BY id DESC LIMIT 1", (brand, Jsonb(params), user["id"])).fetchone()
        if saved:
            return {**advocates(server.load(saved["id"]), limit),
                    "source": "stored search (free); pass fresh=true to pay for a new one"}
    data = server.run_search(body, user)
    stored = data["timing"]["source"] == "cache"
    return {**advocates(data, limit), "source": "stored search (free)" if stored else "live Oriane search, now stored"}


def get_creator_receipts(args, user):
    data, handle = server.load(_search_id(args)), _handle(args).lower()
    found = [c for c in data["creators"] if c["handle"].lower() == handle
             and args.get("platform") in (None, "", c["platform"])]
    if not found:
        raise ApiError(404, "@%s is not an advocate in search %d. open_saved_search lists the handles." % (handle, data["search"]["id"]))
    out = []
    for c in found:
        mine = [v for v in data["videos"] if v["platform"] == c["platform"] and v["handle"] == c["handle"] and v["kind"] != "owned"]
        check = data["checks"].get("%s:%s" % (c["platform"], c["handle"]))
        out.append({
            "handle": c["handle"], "platform": c["platform"], "name": c["name"], "profileUrl": c["profileUrl"],
            "followers": c["followers"], "location": c["location"], "bio": c["bio"],
            "contactEmails": c["emails"], "contactEmail": c["emails"][0] if c["emails"] else None,
            "advocateScore": c["score"], "audienceSentiment": c["love"], "unpaidVideos": c["organic"],
            "sponsoredVideos": c["sponsored"], "unpaidViews": c["views"],
            "scoreCheck": {"total": check["total"], "verdict": check["verdict"], "checkedAt": check["createdAt"]} if check else None,
            "receipts": [receipt(v) for v in mine],
        })
    return {"searchId": data["search"]["id"], "brand": data["search"]["brand"], "creators": out}


def score_check_creator(args, user):
    body = {"brand": args.get("brand"), "variants": _csv(args.get("variants")), "platform": args.get("platform"),
            "handle": _handle(args), "fresh": bool(args.get("fresh"))}
    if body["platform"] not in server.PLATFORMS or not server.HANDLE_RE.fullmatch(body["handle"]):
        raise ApiError(400, "Invalid creator.")
    brand = server.parse({"brand": body["brand"]})[0]
    stored = None
    if not body["fresh"]:
        with server.connect() as db:
            stored = db.execute('SELECT result, created_at AS "createdAt" FROM checks WHERE platform = %s AND handle = %s'
                                " AND lower(brand) = lower(%s) ORDER BY created_at DESC LIMIT 1",
                                (body["platform"], body["handle"], brand)).fetchone()
    result = {**stored["result"], "createdAt": stored["createdAt"]} if stored else server.run_check(body, user)
    result = {**result, "moodboard": {k: v for k, v in result["moodboard"].items() if k != "frames"}}
    return {"brand": brand, "platform": body["platform"], "handle": body["handle"],
            "profileUrl": server.profile_url(body["platform"], body["handle"]),
            "source": "stored check (free); pass fresh=true to pay for a new one" if stored else "live Oriane check, now stored",
            **result}


HANDLERS = {"list_saved_searches": list_saved_searches, "open_saved_search": open_saved_search,
            "get_creator_receipts": get_creator_receipts, "find_advocates": find_advocates,
            "score_check_creator": score_check_creator}


# ---------- skills, served as MCP prompts

SKILLS_DIR = server.ROOT / ".agents" / "skills"
PROMPT_ARGS = {
    "unprompted-shortlist": [
        {"name": "brand", "description": "The brand to shortlist creators for.", "required": True},
        {"name": "brief", "description": "Market, platform, product look, how many creators, contact-ready only.", "required": False}],
    "unprompted-outreach": [
        {"name": "brand", "description": "The brand writing to the creators.", "required": True},
        {"name": "offer", "description": "What the brand is offering (product, paid post, licensing) and who signs the email.",
         "required": False}],
}


def skills():
    """The SKILL.md files shipped in .agents/skills: {name: {description, body}}."""
    out = {}
    for name in PROMPT_ARGS:
        path = SKILLS_DIR / name / "SKILL.md"
        if not path.exists():
            continue
        m = re.fullmatch(r"---\n(.*?)\n---\n(.*)", path.read_text(encoding="utf-8"), re.S)
        if m:
            desc = re.search(r"^description:\s*(.+)$", m.group(1), re.M)
            out[name] = {"description": desc.group(1).strip() if desc else name, "body": m.group(2).strip()}
    return out


def get_prompt(params):
    skill, args = skills().get(params.get("name")), params.get("arguments") or {}
    if not skill or not isinstance(args, dict):
        return None
    task = "\n".join("%s: %s" % (a["name"].capitalize(), str(args[a["name"]]).strip()[:600])
                     for a in PROMPT_ARGS[params["name"]] if str(args.get(a["name"]) or "").strip())
    text = skill["body"] + ("\n\n## This task\n\n" + task if task else "")
    return {"description": skill["description"], "messages": [{"role": "user", "content": {"type": "text", "text": text}}]}


# ---------- JSON-RPC

def _text(obj):
    return json.dumps(obj, ensure_ascii=False, default=lambda o: o.isoformat() if hasattr(o, "isoformat") else str(o))


def call_tool(params, headers):
    name, args = params.get("name"), params.get("arguments") or {}
    if name not in HANDLERS or not isinstance(args, dict):
        return None
    try:
        user = creator.require_role(headers, "brand", "Sign in to I SEE YOU with a brand account to use its tools.")
        result = json.loads(_text(HANDLERS[name](args, user)))
    except ApiError as e:
        return {"content": [{"type": "text", "text": str(e)}], "isError": True}
    except Exception:
        server.traceback.print_exc()
        return {"content": [{"type": "text", "text": "Something broke on our side. Nothing more is known; try again."}], "isError": True}
    return {"content": [{"type": "text", "text": _text(result)}], "structuredContent": result, "isError": False}


def rpc(msg, headers):
    """One JSON-RPC message -> its response, or None for a notification."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return {"jsonrpc": "2.0", "id": msg.get("id") if isinstance(msg, dict) else None,
                "error": {"code": -32600, "message": "Invalid Request"}}
    if "id" not in msg:
        return None
    method, params = msg["method"], msg.get("params") if isinstance(msg.get("params"), dict) else {}
    error = None
    if method == "initialize":
        wanted = params.get("protocolVersion")
        result = {"protocolVersion": wanted if wanted in PROTOCOLS else PROTOCOLS[0],
                  "capabilities": {"tools": {"listChanged": False}, "prompts": {"listChanged": False}},
                  "serverInfo": {"name": NAME, "title": "I SEE YOU", "version": VERSION}, "instructions": INSTRUCTIONS}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [{k: v for k, v in t.items() if k != "cost"} for t in TOOLS]}
    elif method == "prompts/list":
        result = {"prompts": [{"name": n, "title": n.replace("unprompted-", "").capitalize(), "description": s["description"],
                               "arguments": PROMPT_ARGS[n]} for n, s in skills().items()]}
    elif method == "prompts/get":
        result = get_prompt(params)
        if result is None:
            error = {"code": -32602, "message": "Unknown prompt: %s" % params.get("name")}
    elif method == "tools/call":
        result = call_tool(params, headers)
        if result is None:
            error = {"code": -32602, "message": "Unknown tool: %s" % params.get("name")}
    else:
        error = {"code": -32601, "message": "Method not found: %s" % method}
    return {"jsonrpc": "2.0", "id": msg["id"], **({"error": error} if error else {"result": result})}


def _send(handler, status, body=b"", content_type="application/json", headers=()):
    handler.send_response(status)
    if body:
        handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    for k, v in headers:
        handler.send_header(k, v)
    handler.end_headers()
    if body and handler.command != "HEAD":
        handler.wfile.write(body)


def post(handler):
    """POST /mcp: one JSON-RPC message (or a batch) in, JSON out. Stateless: no session id, no server-sent stream."""
    try:
        msg = json.loads(handler.rfile.read(min(int(handler.headers.get("Content-Length") or 0), 1_000_000)) or b"")
    except ValueError:
        return _send(handler, 400, _text({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}).encode())
    if isinstance(msg, list):
        out = [r for r in (rpc(m, handler.headers) for m in msg) if r is not None] or None
    else:
        out = rpc(msg, handler.headers)
    if out is None:
        return _send(handler, 202)
    _send(handler, 200, _text(out).encode())


# ---------- the page

def endpoint(handler):
    proto = (handler.headers.get("X-Forwarded-Proto") or "http").split(",")[0].strip()
    host = handler.headers.get("X-Forwarded-Host") or handler.headers.get("Host") or "127.0.0.1:8000"
    return "%s://%s/mcp" % (proto if proto in ("http", "https") else "http", host.split(",")[0].strip())


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>I SEE YOU MCP</title>
<link rel="stylesheet" href="/ui/ui.css?v=11">
<script src="/ui/ui.js?v=9"></script>
<link rel="stylesheet" href="/ui/looks.css?v=7">
<link rel="stylesheet" href="/ui/looks-stage.css?v=11">
<link rel="stylesheet" href="/ui/signal-pages.css?v=5">
<script>if (new URLSearchParams(location.search).get("skin") !== "0") document.documentElement.dataset.look = "5";</script>
<link rel="stylesheet" href="/ui/wow.css?v=1">
<script src="/ui/wow.js?v=2"></script>
<style>
  body { margin: 0; background: var(--bg, #fff); color: var(--text, #151515); font: 400 1rem/1.55 var(--sans, system-ui, sans-serif); }
  main { max-width: 860px; margin: 0 auto; padding: 48px 24px 96px; }
  details.skill { padding: 14px 0; border-top: 1px solid var(--border, #ddd); }
  details.skill summary { cursor: pointer; }
  details.skill summary code { font-size: 0.9375rem; font-weight: 600; }
  details.skill summary span { display: block; margin-top: 4px; color: var(--text-2, #666); max-width: 64ch; }
  details.skill pre { margin-top: 12px; white-space: pre-wrap; }
  a { color: inherit; }
  .eyebrow { font: 500 0.75rem var(--mono, ui-monospace, monospace); letter-spacing: 0.08em; text-transform: uppercase;
             color: var(--text-2, #666); }
  h1 { margin: 12px 0 12px; font: 600 clamp(2rem, 1.2rem + 3vw, 3.25rem)/1.05 var(--display, system-ui, sans-serif); letter-spacing: -0.03em; }
  h2 { margin: 48px 0 12px; font: 600 1.25rem/1.2 var(--display, system-ui, sans-serif); letter-spacing: -0.01em; }
  p { margin: 0 0 12px; max-width: 64ch; color: var(--text-2, #555); }
  pre, code { font-family: var(--mono, ui-monospace, monospace); font-size: 0.8125rem; }
  pre { position: relative; margin: 0 0 12px; padding: 16px; overflow-x: auto; border: 1px solid var(--border, #ddd);
        border-radius: 12px;
        background: var(--surface, #f6f6f4); color: var(--text, #151515); line-height: 1.5; }
  pre button { position: absolute; top: 8px; right: 8px; padding: 4px 10px; border: 1px solid var(--border, #ddd); border-radius: 999px;
               background: var(--bg, #fff); color: inherit; font: 500 0.75rem var(--sans, system-ui, sans-serif); cursor: pointer; }
  .tool { padding: 16px 0; border-top: 1px solid var(--border, #ddd); }
  .tool-h { display: flex; flex-wrap: wrap; align-items: baseline; gap: 8px 12px; margin-bottom: 6px; }
  .tool-h code { font-size: 0.9375rem; font-weight: 600; }
  .cost { padding: 2px 10px; border-radius: 999px; border: 1px solid var(--border, #ddd);
          font: 500 0.75rem var(--mono, ui-monospace, monospace); white-space: nowrap; }
  .cost.free { background: var(--highlight, #d4f05a); color: var(--on-highlight, #173a2d); border-color: transparent; }
  .args { margin: 0; color: var(--text-2, #666); font: 400 0.8125rem var(--mono, ui-monospace, monospace); }
</style></head><body>
<header class="u-bar"><a class="u-logo" href="/">I SEE <mark>YOU</mark></a><nav class="u-appnav" data-u-appnav aria-label="App" hidden></nav></header>
<main>
<span class="eyebrow">I SEE YOU for agents</span>
<h1>Everything the app does, as MCP tools</h1>
<p>Point Devin, Claude or Cursor at this endpoint and ask for a brand's advocates: creators who said or showed it on camera
without being paid, with the quote, the timestamp and the link.</p>
<h2>Endpoint</h2>
<pre><code>__ENDPOINT__</code></pre>
<p>Streamable HTTP, JSON-RPC 2.0: <code>initialize</code>, <code>tools/list</code>, <code>tools/call</code>, <code>prompts/list</code>,
<code>prompts/get</code>. Stateless, plain JSON responses.</p>
<h2>Client config</h2>
<pre><code>__CONFIG__</code></pre>
<p>Claude Code: <code>claude mcp add --transport http unprompted __ENDPOINT__</code></p>
<h2>Tools</h2>
<p>Reopening a saved search is free. Only a new search and a new score check spend Oriane credits, and each is stored in
Postgres, so asking again costs nothing.</p>
__TOOLS__
<h2>Skills</h2>
<p>So an agent does not start from zero: the playbooks ship with the server as MCP prompts, and as <code>SKILL.md</code> files in
<code>.agents/skills/</code> of the repo. Both steer the agent to saved searches first and make it ask before spending credits.</p>
__SKILLS__
<h2>Try it</h2>
<pre><code>__CURL__</code></pre>
<p><a href="/">Back to I SEE YOU</a></p>
</main>
<script>
for (const pre of document.querySelectorAll('pre')) {
  const b = document.createElement('button');
  b.type = 'button'; b.textContent = 'Copy';
  b.onclick = () => navigator.clipboard.writeText(pre.querySelector('code').textContent)
    .then(() => { b.textContent = 'Copied'; setTimeout(() => b.textContent = 'Copy', 1200); });
  pre.append(b);
}
</script></body></html>"""


def page(url):
    tools = []
    for t in TOOLS:
        props, required = t["inputSchema"]["properties"], t["inputSchema"]["required"]
        args = ", ".join(k if k in required else k + "?" for k in props) or "no arguments"
        tools.append('<div class="tool"><div class="tool-h"><code>%s</code><span class="cost%s">%s</span></div><p>%s</p><p class="args">%s</p></div>'
                     % (t["name"], " free" if t["cost"] == "Free" else "", html.escape(t["cost"]),
                        html.escape(t["description"]), html.escape(args)))
    shipped = "\n".join('<details class="skill"><summary><code>%s</code><span>%s</span></summary><pre><code>%s</code></pre></details>'
                        % (n, html.escape(s["description"]), html.escape(s["body"])) for n, s in skills().items())
    config = json.dumps({"mcpServers": {"unprompted": {"type": "http", "url": url}}}, indent=2)
    curl = ("curl -s %s -H 'Content-Type: application/json' \\\n  -H 'Accept: application/json, text/event-stream' \\\n"
            "  -d '{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/call\",\"params\":{\"name\":\"list_saved_searches\",\"arguments\":{}}}'" % url)
    return (PAGE.replace("__TOOLS__", "\n".join(tools)).replace("__SKILLS__", shipped).replace("__CONFIG__", html.escape(config))
            .replace("__CURL__", html.escape(curl)).replace("__ENDPOINT__", html.escape(url)))


def get(handler):
    """GET /mcp: the page for people. An MCP client asking for a server-sent stream gets 405: this server never pushes."""
    if "text/event-stream" in (handler.headers.get("Accept") or "") and "text/html" not in (handler.headers.get("Accept") or ""):
        return _send(handler, 405, headers=[("Allow", "GET, POST")])
    _send(handler, 200, page(endpoint(handler)).encode(), "text/html; charset=utf-8")
