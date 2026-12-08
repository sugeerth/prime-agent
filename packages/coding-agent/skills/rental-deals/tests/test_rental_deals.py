"""Offline tests for the rental-deals skill. Run: uv run --with pytest --with httpx pytest tests"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import rental_deals  # noqa: E402
from rental_deals import Query, find, scoring, sources  # noqa: E402
from rental_deals.models import Listing  # noqa: E402

# (post id, title, price, beds, region, neighborhood)
ROWS = [
    (101, "Sunny 2br near Caltrain", 3200, 2, "CA", "sunnyvale"),
    (102, "Modern 2br with parking spot", 3400, 2, "CA", "sunnyvale"),
    (103, "Spacious 2br remodeled", 3500, 2, "CA", "san jose"),
    (104, "Quiet 2br garden unit", 3300, 2, "CA", "santa clara"),
    (105, "2br close to Apple Park", 3600, 2, "CA", "cupertino"),
    (106, "Updated 2br, pool", 3450, 2, "CA", "san jose"),
    (107, "Bright 2br top floor", 3550, 2, "CA", "sunnyvale"),
    (108, "Cozy 2br townhouse", 3150, 2, "CA", "milpitas"),
    (109, "Great deal 2br!!", 2500, 2, "CA", "sunnyvale"),
    (110, "WIRE DEPOSIT 2br luxury", 900, 2, "CA", "sunnyvale"),
    (111, "Private room in shared 2br", 1400, 2, "CA", "sunnyvale"),
    (112, "Nice 2br downtown", 2900, 2, "NV", "reno"),
    (113, "Cozy 2br townhouse", 3150, 2, "CA", "milpitas"),
]


def search_page(rows=ROWS) -> str:
    items, lis = [], []
    for pid, title, price, beds, region, hood in rows:
        items.append(
            {
                "item": {
                    "name": title,
                    "numberOfBedrooms": beds,
                    "address": {"addressLocality": hood.title(), "addressRegion": region},
                }
            }
        )
        lis.append(
            f'<li class="cl-static-search-result" title="{title}">'
            f'<a href="https://sfbay.craigslist.org/sby/apa/d/x/{pid}.html">'
            f'<div class="title">{title}</div><div class="details">'
            f'<div class="price">${price:,}</div><div class="location">\n {hood}\n</div>'
            f"</div></a></li>"
        )
    ld = json.dumps({"itemListElement": items})
    return (
        f'<html><script type="application/ld+json" id="ld_searchpage_results">{ld}</script>'
        f'<ol>{"".join(lis)}</ol></html>'
    )


class FakeHttp:
    def __init__(self, pages: list[str], detail: str = ""):
        self.pages = list(pages)
        self.detail = detail
        self.urls: list[str] = []

    def get_text(self, url: str) -> str:
        self.urls.append(url)
        if "/search/" in url:
            return self.pages.pop(0) if self.pages else "<html></html>"
        return self.detail

    def get_json(self, url, headers=None):
        return None, "offline"

    def close(self):
        pass


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    monkeypatch.setenv("PRIME_AGENT_RENTAL_DEALS_DIR", str(tmp_path))
    monkeypatch.delenv("RENTCAST_API_KEY", raising=False)
    monkeypatch.delenv("OPENWEBNINJA_KEY", raising=False)
    monkeypatch.setattr(sources.time, "sleep", lambda _s: None)


def test_parse_search_page_extracts_fields():
    items = sources.parse_search_page(search_page())
    assert len(items) == len(ROWS)
    first = items[0]
    assert first.id == "cl-101"
    assert first.price == 3200
    assert first.beds == 2
    assert first.region == "CA"
    assert first.neighborhood == "sunnyvale"


def test_build_search_url_encodes_filters():
    q = Query(cities=["Sunnyvale"], budget=3500, beds=2, keyword="in unit laundry", zip="94086")
    url = sources.build_search_url("sfbay", "sby", q, 120)
    assert url.startswith("https://sfbay.craigslist.org/search/sby/apa?")
    for part in ("max_price=3500", "min_bedrooms=2", "query=in%20unit%20laundry", "postal=94086", "s=120"):
        assert part in url


def test_resolve_city_uses_builtin_map_without_network():
    assert sources.resolve_city("Mountain View", None) == ("sfbay", "sby")
    assert sources.resolve_city("Austin", None) == ("austin", "")


def test_pipeline_tiers_and_flags():
    http = FakeHttp([search_page()], detail='<span>950ft2</span>')
    report = find(Query(cities=["Sunnyvale"], budget=4000, beds=2, pages=1, enrich=0), http=http)

    reasons = {x.id: x.flags for x in report.filtered}
    assert "too-good-to-be-true" in reasons["cl-110"]
    assert "room/shared" in reasons["cl-111"]
    assert "out-of-area" in reasons["cl-112"]
    assert "duplicate" in reasons["cl-113"] or "duplicate" in reasons.get("cl-108", [])

    clean_ids = [x.id for x in report.deals + report.verify]
    assert "cl-110" not in clean_ids and "cl-111" not in clean_ids
    assert report.deals == sorted(report.deals, key=lambda x: x.deal_score, reverse=True)
    assert all(x.deal_pct < scoring.VERIFY_PCT for x in report.deals)
    assert report.deals[0].id == "cl-109"
    assert report.pulled == len(ROWS)


def test_enrich_adds_sqft():
    http = FakeHttp([search_page()], detail='<span class="attr">950ft<sup>2</sup></span>')
    report = find(Query(cities=["Sunnyvale"], pages=1, enrich=3), http=http)
    with_sqft = [x for x in report.deals + report.verify + report.filtered if x.sqft == 950]
    assert len(with_sqft) == 3
    assert all(x.ppsf for x in with_sqft)


def test_watch_reports_only_new_listings():
    q = Query(cities=["Sunnyvale"], budget=4000, beds=2, pages=1, enrich=0)
    first = find(q, watch=True, http=FakeHttp([search_page()]))
    assert first.new is not None and len(first.new) == len(first.top)

    second = find(q, watch=True, http=FakeHttp([search_page()]))
    assert second.new == []

    extra = ROWS + [(120, "Fresh 2br just listed", 3000, 2, "CA", "sunnyvale")]
    third = find(q, watch=True, http=FakeHttp([search_page(extra)]))
    assert [x.id for x in third.new] == ["cl-120"]

    assert rental_deals.forget("Sunnyvale", 4000, 2) is True
    assert rental_deals.forget("Sunnyvale", 4000, 2) is False


def test_rentcast_estimate_dominates_score():
    items = [
        Listing(source="craigslist", id=f"cl-{i}", title=f"unit {i}", url="u", price=3000, beds=2)
        for i in range(10)
    ]
    items[0].rent_estimate = 4000.0
    scoring.score(items)
    assert items[0].id == "cl-0"
    assert items[0].deal_pct > 10


def test_markdown_and_dataframe():
    report = find(Query(cities=["Sunnyvale"], pages=1, enrich=0), http=FakeHttp([search_page()]))
    md = report.to_markdown()
    assert md.startswith("# Rental deals: Sunnyvale")
    assert "filtered out" in md
    assert "cl-" not in md.split("Top")[0]
    pd = pytest.importorskip("pandas")
    df = report.to_dataframe()
    assert isinstance(df, pd.DataFrame)
    assert set(df["tier"]) >= {"deal", "filtered"}


def test_empty_results_warn():
    report = find(Query(cities=["Sunnyvale"], pages=1), http=FakeHttp(["<html></html>"]))
    assert report.pulled == 0
    assert report.warnings


def test_run_requires_city():
    with pytest.raises(ValueError):
        asyncio.run(rental_deals.search(" , "))
