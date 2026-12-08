"""Below-market scoring and quality flags."""

from __future__ import annotations

import re
import statistics

from .models import Listing
from .sources import match_key

VERIFY_PCT = 35.0
"""Clean listings at least this far below market go to the `verify` tier."""

ROOM_RE = re.compile(
    r"\b(in[\s-]?law|inlaw|room|rooms|roommate|shared|share|sublet|sublease|"
    r"private room|master bedroom available|bunk|couch|bed available)\b",
    re.I,
)
NONAPT_RE = re.compile(
    r"\b(rv|trailer|motorhome|mobile home|storage|parking|garage only|office|"
    r"commercial|warehouse|tiny home|boat)\b",
    re.I,
)


def _rent_estimate(item: Listing) -> float | None:
    if item.rent_estimate is None:
        return None
    try:
        est = float(re.sub(r"[^\d.]", "", str(item.rent_estimate)))
    except ValueError:
        return None
    return est if est > 0 else None


def score(listings: list[Listing]) -> None:
    """Score each listing by how far below the comparable median it sits.

    Blends rent-per-bedroom gap (w=0.5), $/sqft gap (w=0.3, when sqft is known
    for >=3 comps) and AVM gap (w=0.6, when a market-rent estimate exists).
    Comps exclude already-flagged listings so scam bait does not drag the median.
    """
    priced = [x for x in listings if x.price and x.beds]
    if not priced:
        for x in listings:
            x.deal_score, x.deal_pct = 0.0, 0.0
        return
    pool = [x for x in priced if not x.flags]
    if len(pool) < 8:
        pool = priced
    med_rpb = statistics.median(x.price / max(x.beds or 1, 1) for x in pool)
    ppsfs = [x.price / x.sqft for x in pool if x.sqft]
    med_ppsf = statistics.median(ppsfs) if len(ppsfs) >= 3 else None

    for x in listings:
        parts: list[tuple[float, float]] = []
        if x.price and x.beds:
            parts.append(((med_rpb - x.price / max(x.beds, 1)) / med_rpb, 0.5))
        if x.sqft and med_ppsf:
            parts.append(((med_ppsf - x.price / x.sqft) / med_ppsf, 0.3))
        est = _rent_estimate(x)
        if est and x.price:
            parts.append(((est - x.price) / est, 0.6))
        total = sum(w for _, w in parts)
        x.deal_score = sum(g * w for g, w in parts) / total if total else 0.0
        x.deal_pct = round(x.deal_score * 100, 1)
        x.rent_per_bed = round(x.price / max(x.beds or 1, 1)) if x.price else None
        x.ppsf = round(x.price / x.sqft, 2) if x.sqft and x.price else None
    listings.sort(key=lambda x: x.deal_score, reverse=True)


def _unit_key(x: Listing) -> tuple:
    return (x.price, x.beds, match_key(x.city) or match_key(x.neighborhood))


def classify(listings: list[Listing], max_discount: float = 0.5) -> None:
    """Attach quality flags: rooms, non-apartments, out-of-area, scam-priced, duplicates."""
    best_title: dict[str, str] = {}
    best_unit: dict[tuple, str] = {}
    for x in sorted(listings, key=lambda x: x.deal_score, reverse=True):
        best_title.setdefault(match_key(x.title), x.id)
        best_unit.setdefault(_unit_key(x), x.id)
    regions = [x.region for x in listings if x.region]
    home = statistics.mode(regions) if regions else None
    for x in listings:
        flags: list[str] = []
        if ROOM_RE.search(x.title):
            flags.append("room/shared")
        if NONAPT_RE.search(x.title):
            flags.append("not-an-apartment")
        if home and x.region and x.region != home:
            flags.append("out-of-area")
        if x.deal_score > max_discount:
            flags.append("too-good-to-be-true")
        if best_title.get(match_key(x.title)) != x.id or best_unit.get(_unit_key(x)) != x.id:
            flags.append("duplicate")
        if not x.beds and not x.sqft and _rent_estimate(x) is None:
            flags.append("unscorable")
        x.flags = flags


def tiers(listings: list[Listing]) -> tuple[list[Listing], list[Listing], list[Listing]]:
    """Split into (deals, verify, filtered), each sorted best-first."""
    ordered = sorted(listings, key=lambda x: x.deal_score, reverse=True)
    clean = [x for x in ordered if not x.flags]
    deals = [x for x in clean if x.deal_pct < VERIFY_PCT]
    verify = [x for x in clean if x.deal_pct >= VERIFY_PCT]
    filtered = [x for x in ordered if x.flags]
    return deals, verify, filtered
