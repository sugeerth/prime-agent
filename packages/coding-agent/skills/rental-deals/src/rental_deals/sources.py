"""Listing sources: Craigslist (no key), Zillow via OpenWebNinja and RentCast AVM (keyed)."""

from __future__ import annotations

import html as htmllib
import json
import os
import re
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

import httpx

from .models import Listing, Query

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

# city -> (craigslist site, subarea). Anything else resolves via reference.craigslist.org/Areas.
CITY_MAP: dict[str, tuple[str, str]] = {
    "san francisco": ("sfbay", "sfc"), "sf": ("sfbay", "sfc"),
    "sunnyvale": ("sfbay", "sby"), "san jose": ("sfbay", "sby"),
    "santa clara": ("sfbay", "sby"), "mountain view": ("sfbay", "sby"),
    "cupertino": ("sfbay", "sby"), "milpitas": ("sfbay", "sby"),
    "campbell": ("sfbay", "sby"), "south bay": ("sfbay", "sby"),
    "oakland": ("sfbay", "eby"), "berkeley": ("sfbay", "eby"),
    "fremont": ("sfbay", "eby"), "emeryville": ("sfbay", "eby"),
    "east bay": ("sfbay", "eby"),
    "palo alto": ("sfbay", "pen"), "menlo park": ("sfbay", "pen"),
    "redwood city": ("sfbay", "pen"), "san mateo": ("sfbay", "pen"),
    "peninsula": ("sfbay", "pen"),
    "marin": ("sfbay", "nby"), "north bay": ("sfbay", "nby"),
    "santa cruz": ("sfbay", "scz"),
    "seattle": ("seattle", ""), "bellevue": ("seattle", "est"),
    "redmond": ("seattle", "est"), "austin": ("austin", ""),
    "new york": ("newyork", ""), "nyc": ("newyork", ""),
    "los angeles": ("losangeles", ""), "san diego": ("sandiego", ""),
    "denver": ("denver", ""), "boston": ("boston", ""),
    "chicago": ("chicago", ""), "portland": ("portland", ""),
    "washington dc": ("washingtondc", ""), "dc": ("washingtondc", ""),
    "atlanta": ("atlanta", ""), "raleigh": ("raleigh", ""),
}

Fetch = Callable[[str], str]


class Http:
    """Small polite HTTP client. Replace `get_text` in tests to run offline."""

    def __init__(self, timeout: float = 30.0, tries: int = 3):
        self.tries = tries
        self._client = httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"},
        )

    def get_text(self, url: str) -> str:
        last = ""
        for attempt in range(self.tries):
            try:
                r = self._client.get(url)
                if r.status_code == 200:
                    return r.text
                last = f"HTTP {r.status_code}"
            except httpx.HTTPError as e:
                last = f"{type(e).__name__}: {e}"
            time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"GET failed ({last}) for {url}")

    def get_json(self, url: str, headers: dict[str, str] | None = None) -> tuple[object | None, str | None]:
        try:
            r = self._client.get(url, headers=headers or {})
        except httpx.HTTPError as e:
            return None, f"{type(e).__name__}: {e}"
        if r.status_code != 200:
            return None, f"HTTP {r.status_code}"
        try:
            return r.json(), None
        except ValueError as e:
            return None, f"bad JSON: {e}"

    def close(self) -> None:
        self._client.close()


def state_dir() -> Path:
    raw = os.environ.get("PRIME_AGENT_RENTAL_DEALS_DIR")
    if raw:
        return Path(raw).expanduser()
    agent = os.environ.get("PRIME_AGENT_CODING_AGENT_DIR") or str(Path.home() / ".prime" / "agent")
    return Path(agent).expanduser() / "rental-deals"


# --- City resolution ----------------------------------------------------------
def resolve_city(city: str, http: Http | None) -> tuple[str, str]:
    key = city.strip().lower()
    if key in CITY_MAP:
        return CITY_MAP[key]
    areas = _load_areas(http) if http else None
    if areas:
        for area in areas:
            host = (area.get("Hostname") or "").lower()
            names = [(area.get("AreaName") or "").lower(), (area.get("Region") or "").lower()]
            if key == host or key in names:
                return host, ""
            for sa in area.get("SubAreas") or []:
                if key in (sa.get("Description") or "").lower():
                    return host, sa.get("Abbreviation") or ""
        for area in areas:
            host = (area.get("Hostname") or "").lower()
            if key.replace(" ", "") in host:
                return host, ""
    return key.replace(" ", ""), ""


def _load_areas(http: Http) -> list[dict] | None:
    cache = state_dir() / "craigslist_areas.json"
    if cache.exists():
        try:
            return json.loads(cache.read_text())
        except (OSError, ValueError):
            pass
    data, _ = http.get_json("https://reference.craigslist.org/Areas")
    if isinstance(data, list):
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(data))
        except OSError:
            pass
        return data
    return None


# --- Craigslist ---------------------------------------------------------------
LI_RE = re.compile(r'<li class="cl-static-search-result"[^>]*title="([^"]*)"[^>]*>(.*?)</li>', re.S)
HREF_RE = re.compile(r'href="([^"]+)"')
PRICE_RE = re.compile(r'<div class="price">\s*\$?([\d,]+)\s*</div>')
LOC_RE = re.compile(r'<div class="location">\s*(.*?)\s*</div>', re.S)
JSONLD_RE = re.compile(r'<script[^>]*id="ld_searchpage_results"[^>]*>(.*?)</script>', re.S)
POSTID_RE = re.compile(r"/(\d+)\.html")
SQFT_RE = re.compile(r"(\d{3,5})\s*ft(?:2|<sup>2</sup>)", re.I)
BR_RE = re.compile(r"(\d+)\s*br", re.I)
LAT_RE = re.compile(r'data-latitude="([\-0-9.]+)"')
LNG_RE = re.compile(r'data-longitude="([\-0-9.]+)"')


def norm(s: str | None) -> str:
    return re.sub(r"\s+", " ", htmllib.unescape(s or "")).strip().lower()


def match_key(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "", htmllib.unescape(s or "").lower())


def build_search_url(site: str, subarea: str, q: Query, offset: int) -> str:
    base = f"https://{site}.craigslist.org/search/" + (f"{subarea}/apa" if subarea else "apa")
    params = ["availabilityMode=0", "hasPic=1", "bundleDuplicates=1", f"sort={q.sort}"]
    if q.budget:
        params.append(f"max_price={int(q.budget)}")
    if q.min_budget:
        params.append(f"min_price={int(q.min_budget)}")
    if q.beds:
        params.append(f"min_bedrooms={int(q.beds)}")
    if q.max_beds:
        params.append(f"max_bedrooms={int(q.max_beds)}")
    if q.min_sqft:
        params.append(f"minSqft={int(q.min_sqft)}")
    if q.zip:
        params.append(f"postal={quote(q.zip)}")
        params.append(f"search_distance={int(q.radius or 5)}")
    if q.keyword:
        params.append(f"query={quote(q.keyword)}")
    if offset:
        params.append(f"s={offset}")
    return base + "?" + "&".join(params)


def parse_jsonld(html_text: str) -> dict[str, dict]:
    m = JSONLD_RE.search(html_text)
    if not m:
        return {}
    try:
        data = json.loads(m.group(1))
    except ValueError:
        return {}
    out: dict[str, dict] = {}
    for el in data.get("itemListElement", []):
        item = el.get("item", {})
        name = (item.get("name") or "").strip()
        if not name:
            continue
        addr = item.get("address", {}) or {}
        out[match_key(name)] = {
            "beds": item.get("numberOfBedrooms"),
            "baths": item.get("numberOfBathroomsTotal"),
            "lat": item.get("latitude"),
            "lng": item.get("longitude"),
            "city": addr.get("addressLocality") or "",
            "region": addr.get("addressRegion") or "",
        }
    return out


def parse_search_page(html_text: str) -> list[Listing]:
    ld = parse_jsonld(html_text)
    out: list[Listing] = []
    seen: set[str] = set()
    for m in LI_RE.finditer(html_text):
        title_attr, body = m.group(1), m.group(2)
        href_m, price_m = HREF_RE.search(body), PRICE_RE.search(body)
        if not href_m or not price_m:
            continue
        url = href_m.group(1)
        pid_m = POSTID_RE.search(url)
        pid = pid_m.group(1) if pid_m else url
        if pid in seen:
            continue
        seen.add(pid)
        loc_m = LOC_RE.search(body)
        meta = ld.get(match_key(title_attr), {})
        beds = meta.get("beds")
        if beds is None:
            bm = BR_RE.search(title_attr)
            beds = int(bm.group(1)) if bm else None
        out.append(
            Listing(
                source="craigslist",
                id=f"cl-{pid}",
                title=htmllib.unescape(title_attr),
                url=url,
                price=int(price_m.group(1).replace(",", "")),
                beds=beds,
                baths=meta.get("baths"),
                lat=meta.get("lat"),
                lng=meta.get("lng"),
                city=meta.get("city") or "",
                region=meta.get("region") or "",
                neighborhood=norm(loc_m.group(1)) if loc_m else "",
            )
        )
    return out


def scrape_craigslist(http: Http, city: str, q: Query, warnings: list[str]) -> list[Listing]:
    site, subarea = resolve_city(city, http)
    listings: list[Listing] = []
    seen: set[str] = set()
    for page in range(max(q.pages, 1)):
        url = build_search_url(site, subarea, q, page * 120)
        try:
            html_text = http.get_text(url)
        except RuntimeError as e:
            warnings.append(f"craigslist {city} page {page}: {e}")
            break
        added = 0
        for item in parse_search_page(html_text):
            if item.id in seen:
                continue
            seen.add(item.id)
            item.query_city = city
            listings.append(item)
            added += 1
        if added == 0:
            break
        if page < q.pages - 1:
            time.sleep(2.0)
    return listings


def parse_detail_page(html_text: str, item: Listing) -> None:
    sm = SQFT_RE.search(html_text)
    if sm:
        sq = int(sm.group(1))
        if 120 <= sq <= 15000:
            item.sqft = sq
    if item.lat is None:
        la, lo = LAT_RE.search(html_text), LNG_RE.search(html_text)
        if la and lo:
            item.lat, item.lng = float(la.group(1)), float(lo.group(1))


def enrich_details(http: Http, listings: list[Listing], limit: int) -> None:
    n = 0
    for item in listings:
        if n >= limit:
            break
        if item.source != "craigslist" or item.sqft:
            continue
        try:
            parse_detail_page(http.get_text(item.url), item)
        except RuntimeError:
            continue
        n += 1
        time.sleep(1.2)


# --- Keyed enrichers ----------------------------------------------------------
def fetch_zillow(http: Http, q: Query, warnings: list[str]) -> list[Listing]:
    key = os.environ.get("OPENWEBNINJA_KEY")
    if not key:
        return []
    host = os.environ.get("OPENWEBNINJA_HOST", "zillow-com1.p.rapidapi.com")
    out: list[Listing] = []
    for city in q.cities:
        loc = f"{city}, {q.state}" if q.state else city
        url = f"https://{host}/propertyExtendedSearch?location={quote(loc)}&status_type=ForRent"
        data, err = http.get_json(url, headers={"X-RapidAPI-Key": key, "X-RapidAPI-Host": host})
        if err or not isinstance(data, dict):
            warnings.append(f"zillow {city}: {err or 'no data'}")
            continue
        for pr in data.get("props") or data.get("results") or []:
            raw = pr.get("price") or pr.get("rentZestimate")
            digits = re.sub(r"[^\d]", "", str(raw or ""))[:7]
            if not digits:
                continue
            rent = int(digits)
            if q.budget and rent > q.budget:
                continue
            zpid = pr.get("zpid")
            out.append(
                Listing(
                    source="zillow",
                    id=f"zillow-{zpid}",
                    title=pr.get("address") or "Zillow listing",
                    url="https://www.zillow.com" + (pr.get("detailUrl") or f"/homedetails/{zpid}_zpid/"),
                    price=rent,
                    beds=pr.get("bedrooms"),
                    baths=pr.get("bathrooms"),
                    sqft=pr.get("livingArea"),
                    lat=pr.get("latitude"),
                    lng=pr.get("longitude"),
                    city=city,
                    query_city=city,
                    rent_estimate=pr.get("rentZestimate"),
                )
            )
    return out


def enrich_rentcast(http: Http, listings: list[Listing], limit: int) -> None:
    key = os.environ.get("RENTCAST_API_KEY")
    if not key:
        return
    n = 0
    for item in listings:
        if n >= limit:
            break
        if item.rent_estimate or item.lat is None or not item.beds:
            continue
        url = (
            "https://api.rentcast.io/v1/avm/rent/long-term"
            f"?latitude={item.lat}&longitude={item.lng}&bedrooms={int(item.beds)}&propertyType=Apartment"
        )
        if item.sqft:
            url += f"&squareFootage={int(item.sqft)}"
        data, _ = http.get_json(url, headers={"X-Api-Key": key})
        if isinstance(data, dict) and data.get("rent"):
            item.rent_estimate = float(data["rent"])
        n += 1
        time.sleep(0.2)
