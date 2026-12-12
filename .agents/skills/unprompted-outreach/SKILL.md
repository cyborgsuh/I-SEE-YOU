---
name: unprompted-outreach
description: Draft outreach emails from a brand to creators on an Unprompted shortlist, each one quoting the creator's own receipt (what they said or showed, when, on which video). Use when asked to write, draft or prepare outreach, pitches or first-contact emails for creators found with Unprompted.
---

# Draft outreach that quotes the creator's own receipt

You have the Unprompted MCP server. Every creator on a shortlist already talked about the brand unprompted, and there
is a receipt for it. The email works because it proves the brand actually watched: it quotes them.

## Credits

Everything this skill needs is free: `list_saved_searches`, `open_saved_search`, `get_creator_receipts`. Do not call
`find_advocates` or `score_check_creator` from here. If there is no saved search for the brand, stop and offer the
`unprompted-shortlist` skill, which asks before spending credits.

## Steps

1. Find the search: use the search id you were given, or `list_saved_searches` and the newest one for the brand.
2. Find the creators: use the shortlist you were given, or `open_saved_search` with `outreach_ready_only: true`.
3. For each creator call `get_creator_receipts` and choose one receipt:
   - `kind` is spoken, tagged, onscreen or seen. Never quote a `sponsored` video as if it were unprompted.
   - Prefer a spoken `quote` with a `timestampSeconds`, on their most viewed video.
   - A `seen` receipt has no quote: describe what is on screen ("your video from 2 November where the bottle is on
     the desk") and link it. Do not put words in their mouth.
4. Write the email to `contactEmail`. No email on file: write the same message as a DM draft and say so.
5. Do not send anything. Return drafts for the brand's team to review and send.

## The email

- Subject: specific to them, under 60 characters, no "collab opportunity".
- First line: their own words, verbatim, in quotation marks, with the date and the video it is from. If the quote is
  not in the language you are writing in, quote the original and add a translation in brackets.
- Second: one sentence on why that mattered to the brand. Use a real number from the receipt if it helps (views, date).
- Third: the ask, one concrete thing (send product, a paid post, licensing that video as an ad). Use what the user told
  you the offer is; if they did not, ask before drafting rather than inventing an offer, a fee or a deadline.
- Close: one line, the sender's name and role as given by the user. Under 120 words in total.
- Tone: a person who watched the video, not a campaign. No "we love your content", no emojis unless the creator's own
  caption uses them.

## Output

Per creator: handle, platform, where it goes (email address or DM), subject, body, and under it the receipt used:
video link, timestamp, views, date. Then a list of anyone skipped and why (no receipt worth quoting, only sponsored
posts, negative audience sentiment).

## Rules

- Quotes are verbatim from `quote`. Trim with an ellipsis if long; never reword, merge or complete one.
- Every number and date comes from the receipt. Nothing invented, including the creator's name: use `name` or the
  handle.
- Do not say the brand "found" them through a tool or mention scores. Say the team saw the video.
- One creator, one email: never reuse a quote from another creator.
