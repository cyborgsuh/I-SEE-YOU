---
name: unprompted-shortlist
description: Build a ranked creator shortlist for a brand from Unprompted's MCP tools - unpaid advocates who said or showed the brand on camera, ranked by advocate score, audience love, contact-readiness and location. Use when asked who a brand should work with, for a shortlist, or for creators to pitch.
---

# Build a creator shortlist with Unprompted

You have the Unprompted MCP server. It finds creators who say or SHOW a brand on camera without being paid, and keeps
the receipt for each: the quote, its timestamp, the video link, views and date.

## Credits: free first, ask before paying

- Free, use at will: `list_saved_searches`, `open_saved_search`, `get_creator_receipts`.
- Paid: `find_advocates` (a new search) and `score_check_creator` (a new check) call Oriane, which bills per video
  returned: thousands of credits per call. Both are stored in Postgres once paid for, and both return the stored result
  for free on every later call unless you pass `fresh: true`. The result's `source` says which one you got.
- Before any call that would spend credits, tell the user what it costs (it is in the tool description) and wait for a
  yes. Never pass `fresh: true` unless the user asks for new data.

## Steps

1. Call `list_saved_searches`. If the brand is there, take the newest search that matches the brief (platform, country,
   city, product look) and go to step 3.
2. No saved search fits: tell the user a new search is needed and what it costs. On a yes, call `find_advocates` with
   the brand, any nicknames in `variants`, `about` when the name is also an everyday word, and the brief's filters:
   `look` (a description of the product, for "seen, not said" matches), `country`, `city`, `platform`,
   `outreach_ready_only`.
3. Call `open_saved_search` with `limit: 50`. Add `outreach_ready_only: true` when the user wants people they can email
   today, and `location` when the brief names a market.
4. Rank. Start from the order returned (advocate score, then unpaid views) and apply the brief:
   - `advocateScore` is the base: loyalty (3+ unpaid videos), reach, engagement, said on camera, audience reaction.
   - `audienceSentiment` is the audience love on their unpaid mentions, -1 to 1. Prefer 0.3 and up; flag anything
     below 0 and keep it out of the shortlist unless the user asks. `null` means too few comments to tell: say so.
   - Contact-ready: `contactEmails` is not empty. If the user wants outreach, these come first.
   - Location: match the brief's market against `location`. `null` is unknown, not a mismatch: say so.
   - `sponsoredVideos` above 0 means they have also been paid by the brand: keep them, but label it.
   - `seenNotSaid` above 0 means the product is on camera without being named: the visual match.
5. For the top 5 to 10, call `get_creator_receipts` and pick each creator's strongest receipt: a spoken quote that
   names the brand, on their most viewed unpaid video.
6. Only if the user asks for vetting: `score_check_creator` on the finalists, one at a time, asking first. A `scoreCheck`
   already on the creator is free to read.

## Output

A table, best first, one row per creator: rank, handle and platform (linked to `profileUrl`), followers, location,
advocate score, audience love, unpaid videos and views, contact email, and the receipt: the quote, its timestamp, the
video link, views and date. Then one line per creator on why they made the cut. End with the search id and its date, so
the user knows how fresh the data is, and with what you left out and why.

## Rules

- Every creator, quote and number comes from a tool result. Never invent, round up or fill a gap; write "unknown".
- Quotes are verbatim, in their original language. Translate next to the quote, not instead of it.
- This is a brands-only product: the shortlist is for the brand's team, not for the creators.
