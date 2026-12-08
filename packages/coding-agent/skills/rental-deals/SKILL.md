---
name: rental-deals
description: Find the best-value rental listings in one or more US cities under a budget, ranked by how far below the comparable market each sits, with scam, room-share, duplicate, and out-of-area filtering. Craigslist needs no key; RentCast and Zillow enrichment are optional. Use when the user asks to find apartments or rentals, compare rents, hunt for a housing deal, or set up a recurring rental-deal alert.
---

# Rental Deals

Scrapes Craigslist apartment listings and scores each one by how far below
the comparable market it sits (rent per bedroom, $/sqft and, with a key, a
RentCast market-rent estimate). Quality filters remove scam bait, rooms and
shares, non-apartments, out-of-state cross-posts, and duplicate units.

## Usage

Markdown report (good for showing the user):

```python
print(await rental_deals("San Francisco,Sunnyvale,San Jose", budget=4000, beds=2))
print(await rental_deals("Austin", budget=2200, beds=2, zip="78704", radius=5))
```

Structured data (good for follow-up analysis in the kernel):

```python
r = await rental_deals.search("Sunnyvale", budget=3500, beds=1)
r.deals      # clean below-market listings, best first (Listing dataclasses)
r.verify     # clean but >= 35% below market: likely scam, BMR, or mislabeled
r.filtered   # removed listings; reasons in .flags
df = r.to_dataframe()
```

Options for both: `max_beds`, `min_sqft`, `zip`, `radius`, `keyword`
(e.g. `"in-unit laundry"`), `pages` (120 listings each, default 2), `top`,
`enrich` (detail pages fetched for sqft/geo, default 25, ~1s each), `watch`.
`search` also takes `min_budget`, `state`, `sort`, `max_discount`.

Shell form: `!rental_deals "Oakland" --budget 3000 --beds 1`.

## Presenting results

- If the user named only a city, choose sensible defaults, run, and say which you used.
- Lead with the top 3-5 deals: rent, beds, $/sqft, % below market, area, link.
- Treat `verify` listings as suspect. Tell the user to see the unit in person
  and never wire a deposit sight unseen.
- Report how many listings were pulled versus how many passed filters.
- If results are thin, suggest widening budget or beds, or `pages=3`.
- If `warnings` shows HTTP 403/429, Craigslist is rate-limiting or the network
  blocks it; wait and retry with fewer pages rather than looping.

## Recurring alerts

`watch=True` stores seen listing IDs under `~/.prime/agent/rental-deals/`
(override with `PRIME_AGENT_RENTAL_DEALS_DIR`) and fills `r.new` with headline
deals not seen on previous runs. Pair it with a schedule so the agent checks
daily while detached:

```bash
prime-agent schedule add <agent> "0 9 * * *" -- \
  "Run rental_deals('Sunnyvale', budget=3500, beds=1, watch=True). Report only r.new; say nothing if empty."
```

For a check inside the current session, use the `rlm-heartbeat` skill with a
long interval (e.g. `"24h"`). `rental_deals.forget(city, budget, beds)` resets
watch state for one search.

## Optional keys

- `RENTCAST_API_KEY`: per-listing market-rent estimate (free tier 50 requests/month).
- `OPENWEBNINJA_KEY` (+ optional `OPENWEBNINJA_HOST`): Zillow for-rent listings with rentZestimate.

Zillow and Apartments.com block direct scraping, so the skill does not try.
Keep `pages` modest: requests are throttled for personal use, not bulk collection.
