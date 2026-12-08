"""Data types shared across the rental-deals skill."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Query:
    cities: list[str]
    budget: int | None = None
    min_budget: int = 0
    beds: int = 0
    max_beds: int = 0
    min_sqft: int = 0
    zip: str = ""
    radius: int = 5
    state: str = ""
    keyword: str = ""
    sort: str = "date"
    pages: int = 2
    top: int = 12
    enrich: int = 25
    max_discount: float = 0.5

    def label(self) -> str:
        return ",".join(c.lower() for c in self.cities) + f"|b{self.budget}|bd{self.beds}"


@dataclass
class Listing:
    source: str
    id: str
    title: str
    url: str
    price: int
    beds: float | None = None
    baths: float | None = None
    sqft: int | None = None
    lat: float | None = None
    lng: float | None = None
    city: str = ""
    region: str = ""
    neighborhood: str = ""
    query_city: str = ""
    rent_estimate: float | None = None
    deal_score: float = 0.0
    deal_pct: float = 0.0
    rent_per_bed: int | None = None
    ppsf: float | None = None
    flags: list[str] = field(default_factory=list)

    @property
    def where(self) -> str:
        return (self.neighborhood or self.city or "").title()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DealReport:
    query: Query
    pulled: int
    deals: list[Listing]
    """Clean listings below the verify threshold, best first (the headline list)."""
    verify: list[Listing]
    """Clean but suspiciously cheap (>= verify threshold below market)."""
    filtered: list[Listing]
    """Listings removed by quality filters, with reasons in `flags`."""
    new: list[Listing] | None = None
    """With watch=True: headline deals not seen on any previous run."""
    generated_at: str = ""
    warnings: list[str] = field(default_factory=list)

    @property
    def top(self) -> list[Listing]:
        return self.deals[: self.query.top]

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": asdict(self.query),
            "pulled": self.pulled,
            "generated_at": self.generated_at,
            "deals": [d.to_dict() for d in self.deals],
            "verify": [d.to_dict() for d in self.verify],
            "filtered": [d.to_dict() for d in self.filtered],
            "new": None if self.new is None else [d.to_dict() for d in self.new],
            "warnings": list(self.warnings),
        }

    def to_dataframe(self):
        import pandas as pd

        rows = []
        for tier, items in (("deal", self.deals), ("verify", self.verify), ("filtered", self.filtered)):
            for item in items:
                row = item.to_dict()
                row["tier"] = tier
                row["flags"] = ", ".join(item.flags)
                rows.append(row)
        return pd.DataFrame(rows)

    def to_markdown(self) -> str:
        from .report import render

        return render(self)

    def __str__(self) -> str:
        return self.to_markdown()
