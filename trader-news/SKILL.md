---
name: trader-news
description: >-
  News Monitor. Tracks breaking news on every stock you watch and flags what
  moves it: Yahoo Finance headlines per ticker, US-company 8-K filings on
  SEC EDGAR (earnings, CEO changes, deals, restatements, bankruptcy) and how
  far each stock is from the previous close. Shows only what is new since the
  last check, newest first, in the configured market timezone, tags each item (earnings,
  analyst, deal, halt, regulatory, macro...) and never repeats one. Use when
  the user says "any news on TSLA", "why is this moving", "what's the news on
  my watchlist", "morning briefing", "pre-market news", "monitor the news",
  "did anything break", "check the 8-Ks", or after /trader-scanner finds setups.
argument-hint: "[tickers]"
---

# trader-news

A chart can look perfect and still be about to gap on an earnings date, a
halt or a lawsuit. Before a setup becomes a trade, this skill reads the
available news and filing feeds for every stock on the watchlist, and tells you
only what is new. It also prints how far each stock has moved today, so a
headline and a move sit side by side.

Tool in this folder (standard library Python, no keys):

```bash
python3 "${CLAUDE_SKILL_DIR}/news.py"                         # watchlist + plan + portfolio
python3 "${CLAUDE_SKILL_DIR}/news.py" --tickers TSLA NVDA --hours 12
python3 "${CLAUDE_SKILL_DIR}/news.py" --no-sec --json
```

## What it reads and writes

| file / feed | what |
| --- | --- |
| `--tickers`, else `trader/watchlist.json` | the scanner's hits (trader-scanner) |
| `trader/plan.json` | the trade you are planning (trader-exit) |
| `trader/portfolio.json` | what you hold (trader-broker records fills there) |
| Yahoo Finance headline RSS | Market-aware symbol, region and language from `trader/config.json` (`.NS`, `IN`, `en-IN` for India) |
| Yahoo Finance chart endpoint | the last price against the previous close (unofficial, can lag) |
| SEC EDGAR company Atom feed | 8-K by default (`--forms 8-K,10-Q` for more); needs `sec_user_agent` in `trader/config.json` or `SEC_USER_AGENT`, else filings are skipped with a note |
| NSE announcements RSS | [Public NSE feed](https://nsearchives.nseindia.in/content/RSS/Online_announcements.xml), matched using the configured universe CSV |
| BSE announcements RSS | [Official BSE RSS feed](https://www.bseindia.com/rss-feed), matched using the configured universe CSV; attachment URLs are restricted to `bseindia.com` |
| `trader/state/news.json` | items already shown (kept 30 days), and SEC CIKs when applicable |

With `market` set to `IN`, the tool keeps Yahoo headlines and chart moves using
`.NS` symbols and the India RSS locale. Yahoo returned headline items for
several tested NSE symbols, but may return an empty feed for a particular
symbol. SEC filings are skipped, and the public NSE and BSE announcement RSS
feeds are read instead. Both feeds are matched against company names in the
configured `universe_file` CSV; unmatched notices are not attributed to a
ticker.

Exchange announcements expose a common JSON shape: symbol, company, exchange,
category, publication and retrieval times, source URL, original headline and
RSS description. Category labels are keyword inferences, not exchange-issued
classifications. BSE's RSS description may be shorter than its linked
attachment, which the tool does not download. Its `pubDate` omits a timezone;
the raw value is preserved and interpreted in the configured market timezone
(Asia/Kolkata for India).

The JSON and text output also label each item's information type, source tier,
freshness, and heuristic sentiment. Source tiers describe provenance only:
`official_primary` and `regulatory_primary` identify official feeds, while
`aggregated_headline_source` identifies Yahoo Finance headlines; none of these
tiers verifies every claim in an item. Freshness is measured against the check
time using `--hours`; unavailable timestamps are `unknown`, and future-dated
items are called out separately. Sentiment is a small keyword heuristic
(`positive`, `negative`, `mixed`, or `unclassified`), not an AI model, verified
fact, confidence score, or trading signal. Rumour and unconfirmed-language
markers are labeled `reported_rumour`; that label describes the wording, not
the truth of the rumour.

## The rules

- **Headlines are leads, not facts.** Before telling the user something
  happened, open the story or the filing and read it. Quote the source and
  link it. Never summarise a paywalled story you could not read: say so.
- **Filings beat headlines.** If an 8-K and a headline disagree, the 8-K is
  what the company told the SEC.
- **Say what it touches.** Every item lists the tickers it touches and its
  tags: earnings, analyst, legal, deal, capital, people, risk, halt,
  regulatory, macro. Exchange notices add board, insider, material and debt
  (commercial paper, debenture interest and similar paperwork, usually
  routine for an equity day trade). Syndicated market-research releases
  ("... Market Forecast to Grow from $X Billion ...") that only name-drop a
  company are tagged `industry_report` and never count as earnings news. Filings marked `!` carry an important 8-K item: earnings
  results (2.02), an officer change (5.02), an impairment (2.06), a delisting
  notice (3.01), past financials no longer reliable (4.02), bankruptcy (1.03)
  or a cyber incident (1.05).
- **MOVING** marks a stock 3 % or more from the previous close (`--move-pct`).
  A move with no headline is worth saying out loud too.
- **No predictions.** Report what was published and how far the price is from
  the previous close. Never say what the stock will do next.

## Steps

1. Run the check: `python3 "${CLAUDE_SKILL_DIR}/news.py"`. Exit code 1 means
   nothing new. Only items actually shown are remembered as seen, so a later
   run with a wider `--hours` still shows older items it never displayed. An
   empty result says "No items in the last N hours" when the window is empty
   and "Nothing new" only when its items were shown before.
   `--all` shows items already seen, `--json` gives everything
   machine readable, `--dry-run` leaves the state alone.
2. Read the items that matter: every `!` filing, anything tagged earnings,
   halt, legal, regulatory or risk, and every MOVING ticker first.
3. Write a short brief, per ticker: what happened, the source and link, the
   move, and one line on why it matters to the setup (for example "earnings
   are this week: an overnight gap can jump past any stop").
4. If a story changes the picture, say so before `/trader-entry` and
   `/trader-exit`: an earnings date inside the trade, a halt, an offering.
   Never act on a headline alone.

During the session: `/loop 15m /trader-news`, or a scheduled task each
morning before the open.

## Example: the reel

Monday 2026-10-19, TSLA broke its opening range at 10:15 AM ET. The check at
10:15 (Yahoo Finance's TSLA feed, 16 headlines since 8:00) leads with the
morning's real stories: "Meta and Musk earnings and September pending home
sales: What to Watch" (8:00, earnings), "Tesla-SpaceX Merger Mania Strikes
Wall Street Ahead of Earnings" (8:04, earnings, deal), "Tech Stock Rebound
Nudges US Equity Futures Mostly Higher Pre-Bell" (8:02, macro). The brief:
"Tesla reports this week, so the stock can gap overnight; today's trade is
in and out before the close. No new 8-K." At 10:52 the price line reads
`TSLA 366.48 +3.31% vs the previous close 354.72 at 10:52 ET  MOVING`. When a
ticker has no news, say so rather than padding the brief.

## What it never does

- Never invents or embellishes a story, a quote or a number.
- Never trades on news, and never tells the user to buy or sell because of a
  headline.
- Never hammers a server: one request per NSE/BSE market-wide feed per run,
  one Yahoo request per ticker, a pause between calls, and SEC's 10 requests a
  second limit stays far away.

## Market switch and India setup

The shared `trader/config.json` selects `"market": "US"` (default) or
`"market": "IN"`. In India, use bare NSE symbols such as `INFY`; Yahoo gets
the `.NS` suffix automatically. SEC filings are skipped and the public NSE
and BSE announcements feeds are used. See
[README](../README.md#market-selection-and-indian-setup) for setup steps.

The same notice filed on both NSE and BSE is shown once, with `NSE/BSE` as
its source, when its subject text matches exactly on the same day; notices
worded differently on each exchange stay separate. A BSE notice whose
description is only "Enclosed" or similar is titled "<company> filing (no
description in the BSE feed; open the attachment)". An empty result says
whether nothing was in the window at all or only nothing new since the last
check.

## Known limitations

- Yahoo RSS can be empty for an individual NSE symbol.
- NSE and BSE announcements do not include usable ticker symbols in every
  record; matching uses company names in the configured universe CSV. BSE may
  include debt and other non-equity notices for a matched company.
- BSE's `pubDate` has no timezone offset; timestamps are interpreted in the
  configured market timezone, and the original timestamp is retained for
  review. The RSS description may not include the full linked filing.
- Announcement categories are heuristic keyword matches. The analyst's SEC
  source is US-only.
- News sentiment and rumour labels are heuristic text cues only. They can miss
  context, sarcasm, negation, or quoted language and must not be used as facts
  or trade triggers.

## Safety

Education and tooling, not financial advice. This skill only reads and
reports. No live order may be sent; the US broker workflow is paper-only and
blocks orders when `"paper": false`.
