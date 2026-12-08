"""Rental deal finder: ranks rental listings by how far below the local market they sit."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from . import scoring, sources
from .models import DealReport, Listing, Query
from .sources import Http

__all__ = ["DealReport", "Listing", "Query", "forget", "run", "search", "seen_path"]


def _split_cities(city: str | list[str]) -> list[str]:
    items = city.split(",") if isinstance(city, str) else city
    cities = [c.strip() for c in items if c and c.strip()]
    if not cities:
        raise ValueError("city is required, e.g. 'San Francisco' or 'Sunnyvale,San Jose'")
    return cities


def seen_path(query: Query) -> Path:
    safe = re.sub(r"[^a-z0-9]+", "-", query.label().lower()).strip("-")
    return sources.state_dir() / f"seen-{safe or 'default'}.json"


def _load_seen(path: Path) -> set[str]:
    try:
        return set(json.loads(path.read_text()))
    except (OSError, ValueError):
        return set()


def _save_seen(path: Path, ids: set[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sorted(ids)))


def find(query: Query, *, watch: bool = False, http: Http | None = None) -> DealReport:
    """Synchronous pipeline: scrape, score, filter, enrich, rescore, tier."""
    own = http is None
    http = http or Http()
    warnings: list[str] = []
    try:
        raw: list[Listing] = []
        for city in query.cities:
            raw.extend(sources.scrape_craigslist(http, city, query, warnings))
        raw.extend(sources.fetch_zillow(http, query, warnings))
        listings = list({x.id: x for x in raw}.values())

        if listings:
            scoring.score(listings)
            scoring.classify(listings, query.max_discount)
            if query.enrich:
                candidates = [x for x in listings if not x.flags][: query.enrich]
                sources.enrich_details(http, candidates, query.enrich)
                sources.enrich_rentcast(http, candidates, query.enrich)
                scoring.score(listings)
                scoring.classify(listings, query.max_discount)
        elif not warnings:
            warnings.append("No listings returned. Widen budget/beds, or wait if Craigslist is rate-limiting.")

        deals, verify, filtered = scoring.tiers(listings)
        report = DealReport(
            query=query,
            pulled=len(listings),
            deals=deals,
            verify=verify,
            filtered=filtered,
            generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            warnings=warnings,
        )
        if watch and listings:
            path = seen_path(query)
            seen = _load_seen(path)
            report.new = [x for x in report.top if x.id not in seen]
            _save_seen(path, seen | {x.id for x in listings})
        elif watch:
            report.new = []
        return report
    finally:
        if own:
            http.close()


async def search(
    city: str | list[str],
    budget: int | None = None,
    beds: int = 0,
    *,
    max_beds: int = 0,
    min_budget: int = 0,
    min_sqft: int = 0,
    zip: str = "",
    radius: int = 5,
    state: str = "",
    keyword: str = "",
    sort: str = "date",
    pages: int = 2,
    top: int = 12,
    enrich: int = 25,
    max_discount: float = 0.5,
    watch: bool = False,
) -> DealReport:
    """Return a structured DealReport (use .deals, .verify, .filtered, .new, .to_dataframe())."""
    query = Query(
        cities=_split_cities(city),
        budget=budget,
        min_budget=min_budget,
        beds=beds,
        max_beds=max_beds,
        min_sqft=min_sqft,
        zip=zip,
        radius=radius,
        state=state,
        keyword=keyword,
        sort=sort,
        pages=pages,
        top=top,
        enrich=enrich,
        max_discount=max_discount,
    )
    return await asyncio.to_thread(find, query, watch=watch)


async def run(
    city: str,
    budget: int | None = None,
    beds: int = 0,
    max_beds: int = 0,
    min_sqft: int = 0,
    zip: str = "",
    radius: int = 5,
    keyword: str = "",
    pages: int = 2,
    top: int = 12,
    enrich: int = 25,
    watch: bool = False,
    json_out: str = "",
) -> str:
    """Find the best-value rentals in one or more cities, ranked by % below market.

    Args:
        city: City or comma-separated cities, e.g. "San Francisco,Sunnyvale,San Jose".
        budget: Max monthly rent in USD (None = no cap).
        beds: Minimum bedrooms (0 = studio and up).
        max_beds: Maximum bedrooms (0 = no cap).
        min_sqft: Minimum square feet.
        zip: ZIP code to center the search on (best outside the Bay Area).
        radius: Search radius in miles around `zip`.
        keyword: Free-text filter, e.g. "shuttle" or "in-unit laundry".
        pages: Craigslist result pages per city (120 listings each).
        top: Number of headline deals to show.
        enrich: Fetch detail pages for this many top candidates to get sqft/geo (0 = off).
        watch: Remember listings across runs and report which top deals are new.
        json_out: Optional path to also write the full report as JSON.

    Returns:
        A markdown report. Use `await rental_deals.search(...)` for structured data.
    """
    report = await search(
        city, budget, beds,
        max_beds=max_beds, min_sqft=min_sqft, zip=zip, radius=radius, keyword=keyword,
        pages=pages, top=top, enrich=enrich, watch=watch,
    )
    if json_out:
        Path(json_out).expanduser().write_text(json.dumps(report.to_dict(), indent=2))
    return report.to_markdown()


def forget(city: str | list[str], budget: int | None = None, beds: int = 0) -> bool:
    """Clear watch state for a search so the next watch run treats everything as new."""
    path = seen_path(Query(cities=_split_cities(city), budget=budget, beds=beds))
    if path.exists():
        path.unlink()
        return True
    return False
