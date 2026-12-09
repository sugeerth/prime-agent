"""arXiv API client: Atom feed parsing, polite rate limiting, full-text extraction."""

from __future__ import annotations

import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

API_URL = "https://export.arxiv.org/api/query"
ABS_URL = "https://arxiv.org/abs/"
HTML_URL = "https://arxiv.org/html/"
PDF_URL = "https://arxiv.org/pdf/"
MIN_INTERVAL = 3.0
"""arXiv asks API clients to wait 3 seconds between requests."""

NS = {
    "a": "http://www.w3.org/2005/Atom",
    "arxiv": "http://arxiv.org/schemas/atom",
    "os": "http://a9.com/-/spec/opensearch/1.1/",
}
ID_RE = re.compile(r"(?:arxiv\.org/(?:abs|pdf|html)/|arxiv:)?([a-z\-]+(?:\.[A-Z]{2})?/\d{7}|\d{4}\.\d{4,5})(v\d+)?", re.I)
SORTS = {"relevance": "relevance", "date": "submittedDate", "updated": "lastUpdatedDate"}


@dataclass
class Paper:
    id: str
    """Bare arXiv id without version, e.g. 2310.06825."""
    version: str
    title: str
    authors: list[str]
    abstract: str
    published: str
    updated: str
    primary_category: str
    categories: list[str] = field(default_factory=list)
    comment: str = ""
    journal_ref: str = ""
    doi: str = ""

    @property
    def url(self) -> str:
        return ABS_URL + self.id

    @property
    def pdf_url(self) -> str:
        return PDF_URL + self.id + self.version

    @property
    def year(self) -> str:
        return self.published[:4]

    def short_authors(self, n: int = 3) -> str:
        if len(self.authors) <= n:
            return ", ".join(self.authors)
        return ", ".join(self.authors[:n]) + " et al."

    def bibtex(self) -> str:
        last = (self.authors[0].split()[-1] if self.authors else "anon").lower()
        last = re.sub(r"[^a-z]", "", last) or "anon"
        first_word = next((w for w in re.findall(r"[a-z]+", self.title.lower()) if len(w) > 3), "paper")
        fields = [
            ("title", "{" + self.title + "}"),
            ("author", " and ".join(self.authors)),
            ("year", self.year),
            ("eprint", self.id),
            ("archivePrefix", "arXiv"),
            ("primaryClass", self.primary_category),
            ("url", self.url),
        ]
        if self.doi:
            fields.append(("doi", self.doi))
        body = ",\n".join(f"  {k} = {{{v}}}" for k, v in fields)
        return f"@misc{{{last}{self.year}{first_word},\n{body}\n}}"

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["url"] = self.url
        d["pdf_url"] = self.pdf_url
        return d


def parse_id(ref: str) -> tuple[str, str]:
    """Normalize an id or arXiv URL to (bare_id, version)."""
    m = ID_RE.search(ref.strip())
    if not m:
        raise ValueError(f"not an arXiv id or URL: {ref!r}")
    return m.group(1), m.group(2) or ""


def _text(el: ET.Element | None) -> str:
    return re.sub(r"\s+", " ", el.text or "").strip() if el is not None else ""


def parse_feed(xml_text: str) -> tuple[list[Paper], int]:
    """Parse an arXiv Atom feed into papers plus the total result count."""
    root = ET.fromstring(xml_text)
    total = int(_text(root.find("os:totalResults", NS)) or 0)
    papers: list[Paper] = []
    for entry in root.findall("a:entry", NS):
        raw_id = _text(entry.find("a:id", NS))
        if "/api/errors" in raw_id:
            raise RuntimeError("arXiv API error: " + _text(entry.find("a:summary", NS)))
        bare, version = parse_id(raw_id)
        prim = entry.find("arxiv:primary_category", NS)
        papers.append(
            Paper(
                id=bare,
                version=version,
                title=_text(entry.find("a:title", NS)),
                authors=[_text(a.find("a:name", NS)) for a in entry.findall("a:author", NS)],
                abstract=_text(entry.find("a:summary", NS)),
                published=_text(entry.find("a:published", NS)),
                updated=_text(entry.find("a:updated", NS)),
                primary_category=prim.get("term", "") if prim is not None else "",
                categories=[c.get("term", "") for c in entry.findall("a:category", NS)],
                comment=_text(entry.find("arxiv:comment", NS)),
                journal_ref=_text(entry.find("arxiv:journal_ref", NS)),
                doi=_text(entry.find("arxiv:doi", NS)),
            )
        )
    return papers, total


def build_query(query: str = "", *, category: str | list[str] | None = None, author: str = "", title: str = "") -> str:
    """Build an arXiv search_query. Plain text searches all fields; fielded syntax (ti:, au:, cat:) passes through."""
    parts: list[str] = []
    q = query.strip()
    if q:
        if re.search(r"\b(ti|au|abs|co|jr|cat|rn|all):", q):
            parts.append(f"({q})")
        else:
            words = [w for w in re.findall(r'"[^"]+"|\S+', q)]
            parts.append("(" + " AND ".join(f"all:{w}" for w in words) + ")")
    if title:
        parts.append(f'ti:"{title}"')
    if author:
        parts.append(f'au:"{author}"')
    cats = [category] if isinstance(category, str) else list(category or [])
    if cats:
        parts.append("(" + " OR ".join(f"cat:{c}" for c in cats) + ")")
    if not parts:
        raise ValueError("give a query, title, author, or category")
    return " AND ".join(parts)


def state_dir() -> Path:
    raw = os.environ.get("PRIME_AGENT_ARXIV_DIR")
    if raw:
        return Path(raw).expanduser()
    agent = os.environ.get("PRIME_AGENT_CODING_AGENT_DIR") or str(Path.home() / ".prime" / "agent")
    return Path(agent).expanduser() / "arxiv"


class Client:
    """Thread-safe client that enforces arXiv's 3-second spacing between API calls."""

    _lock = threading.Lock()
    _last = 0.0

    def __init__(self, timeout: float = 30.0):
        self._http = httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": "prime-agent-arxiv-skill/0.1 (+https://github.com/PrimeIntellect-ai/prime-agent)"},
        )

    def _wait(self) -> None:
        with Client._lock:
            delay = Client._last + MIN_INTERVAL - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            Client._last = time.monotonic()

    def get(self, url: str) -> httpx.Response:
        last = ""
        for attempt in range(3):
            self._wait()
            try:
                r = self._http.get(url)
            except httpx.HTTPError as e:
                last = f"{type(e).__name__}: {e}"
                continue
            if r.status_code in (429, 503):
                last = f"HTTP {r.status_code}"
                time.sleep(5 * (attempt + 1))
                continue
            return r
        raise RuntimeError(f"arXiv request failed ({last}): {url}")

    def query(self, params: dict[str, Any]) -> tuple[list[Paper], int]:
        r = self.get(API_URL + "?" + urlencode(params))
        r.raise_for_status()
        return parse_feed(r.text)

    def html(self, paper_id: str) -> str | None:
        r = self.get(HTML_URL + paper_id)
        if r.status_code != 200 or "ltx_document" not in r.text:
            return None
        return r.text

    def close(self) -> None:
        self._http.close()


def html_to_text(html: str, max_chars: int | None = None) -> str:
    """Extract readable text from an arXiv (LaTeXML) HTML render, keeping section headings."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    doc = soup.find(class_="ltx_document") or soup
    for sel in ("nav", "header", "footer", ".ltx_page_footer", ".ltx_authors", ".ltx_bibliography", "script", "style"):
        for el in doc.select(sel):
            el.decompose()
    for m in doc.find_all("math"):
        m.replace_with(m.get("alttext") or "")
    lines: list[str] = []
    for el in doc.find_all(["h2", "h3", "h4", "p", "figcaption"]):
        if el.find_parent(["p", "figcaption"]):
            continue
        text = re.sub(r"\s+", " ", el.get_text(" ")).strip()
        if not text:
            continue
        if el.name in ("h2", "h3", "h4"):
            lines.append("\n" + "#" * int(el.name[1]) + " " + text)
        else:
            lines.append(text)
    out = "\n\n".join(lines).strip()
    if max_chars and len(out) > max_chars:
        out = out[:max_chars].rsplit(" ", 1)[0] + "\n\n[truncated]"
    return out
