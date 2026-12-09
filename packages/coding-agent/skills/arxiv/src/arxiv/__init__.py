"""arXiv research skill: search, read, cite, and watch papers from the IPython kernel."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

from .client import SORTS, Client, Paper, build_query, html_to_text, parse_id, state_dir

__all__ = ["Paper", "bibtex", "forget", "get", "read", "run", "search", "watch"]

_client: Client | None = None


def _c() -> Client:
    global _client
    if _client is None:
        _client = Client()
    return _client


def _search_sync(
    query: str,
    max_results: int,
    sort: str,
    category: str | list[str] | None,
    author: str,
    title: str,
    start: int = 0,
) -> list[Paper]:
    if sort not in SORTS:
        raise ValueError(f"sort must be one of {sorted(SORTS)}")
    params = {
        "search_query": build_query(query, category=category, author=author, title=title),
        "start": start,
        "max_results": max(1, min(max_results, 200)),
        "sortBy": SORTS[sort],
        "sortOrder": "descending",
    }
    papers, _ = _c().query(params)
    return papers


def _get_sync(refs: list[str]) -> list[Paper]:
    ids = [parse_id(r)[0] for r in refs]
    papers, _ = _c().query({"id_list": ",".join(ids), "max_results": len(ids)})
    by_id = {p.id: p for p in papers}
    missing = [i for i in ids if i not in by_id]
    if missing:
        raise LookupError(f"arXiv has no paper with id {', '.join(missing)}")
    return [by_id[i] for i in ids]


def _format(papers: list[Paper], *, abstracts: bool = True, heading: str = "") -> str:
    out = [heading, ""] if heading else []
    if not papers:
        out.append("_No papers found._")
    for i, p in enumerate(papers, 1):
        out.append(f"{i}. **{p.title}** ({p.year})  ")
        out.append(f"   {p.short_authors()} · `{p.id}` · {p.primary_category} · {p.url}")
        if abstracts:
            abstract = p.abstract if len(p.abstract) <= 600 else p.abstract[:600].rsplit(" ", 1)[0] + " ..."
            out.append(f"   > {abstract}")
        out.append("")
    return "\n".join(out).rstrip()


async def search(
    query: str = "",
    max_results: int = 10,
    sort: str = "relevance",
    category: str | list[str] | None = None,
    author: str = "",
    title: str = "",
) -> list[Paper]:
    """Search arXiv and return Paper objects (.id, .title, .authors, .abstract, .url, .bibtex())."""
    return await asyncio.to_thread(_search_sync, query, max_results, sort, category, author, title)


async def get(ref: str | list[str]) -> Paper | list[Paper]:
    """Fetch metadata for one id/URL (returns Paper) or a list of them (returns list[Paper])."""
    refs = [ref] if isinstance(ref, str) else list(ref)
    papers = await asyncio.to_thread(_get_sync, refs)
    return papers[0] if isinstance(ref, str) else papers


async def read(ref: str, max_chars: int | None = 60000) -> str:
    """Return the paper's full text (from arXiv's HTML render), falling back to the abstract.

    Sections keep markdown headings so the text can be chunked or summarized
    with sub-agents. Set max_chars=None for the complete text.
    """
    paper = await get(ref)
    assert isinstance(paper, Paper)
    raw = await asyncio.to_thread(_c().html, paper.id + paper.version)
    head = f"# {paper.title}\n{', '.join(paper.authors)} · arXiv:{paper.id}{paper.version} · {paper.url}\n\n"
    if raw is None:
        return head + "_No HTML render available (PDF only). Abstract:_\n\n" + paper.abstract + f"\n\nPDF: {paper.pdf_url}"
    return head + html_to_text(raw, max_chars=max_chars)


async def bibtex(ref: str | list[str]) -> str:
    """BibTeX entries for one or more arXiv ids/URLs."""
    got = await get(ref)
    papers = [got] if isinstance(got, Paper) else got
    return "\n\n".join(p.bibtex() for p in papers)


def _watch_path(key: str) -> Path:
    safe = re.sub(r"[^a-z0-9]+", "-", key.lower()).strip("-")[:120]
    return state_dir() / f"watch-{safe or 'default'}.json"


def _watch_key(query: str, category: str | list[str] | None, author: str) -> str:
    cats = ",".join([category] if isinstance(category, str) else list(category or []))
    return f"{query}|{cats}|{author}"


async def watch(
    query: str = "",
    category: str | list[str] | None = None,
    author: str = "",
    max_results: int = 50,
) -> list[Paper]:
    """Return papers matching the search that were not returned by any previous watch() call.

    State lives under ~/.prime/agent/arxiv/ (override with PRIME_AGENT_ARXIV_DIR).
    The first call returns the current newest papers and records them.
    """
    papers = await asyncio.to_thread(_search_sync, query, max_results, "date", category, author, "")
    path = _watch_path(_watch_key(query, category, author))
    try:
        seen = set(json.loads(path.read_text()))
    except (OSError, ValueError):
        seen = set()
    new = [p for p in papers if p.id not in seen]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sorted(seen | {p.id for p in papers})))
    return new


def forget(query: str = "", category: str | list[str] | None = None, author: str = "") -> bool:
    """Reset watch() state for a search."""
    path = _watch_path(_watch_key(query, category, author))
    if path.exists():
        path.unlink()
        return True
    return False


async def run(
    query: str = "",
    max_results: int = 10,
    sort: str = "relevance",
    category: str = "",
    author: str = "",
    title: str = "",
    abstracts: bool = True,
) -> str:
    """Search arXiv and return a markdown list of papers.

    Args:
        query: Free text (all words must match) or arXiv fielded syntax,
            e.g. 'ti:"reinforcement learning" AND abs:verifier'.
        max_results: Number of papers to return (max 200).
        sort: "relevance", "date" (newest submitted), or "updated".
        category: arXiv category filter, e.g. "cs.LG" or "cs.CL".
        author: Author name filter.
        title: Phrase that must appear in the title.
        abstracts: Include abstracts in the output.

    Returns:
        Markdown. Use arxiv.search(...) for Paper objects, arxiv.read(id) for
        full text, arxiv.bibtex(id) for citations, arxiv.watch(...) for new papers.
    """
    papers = await search(query, max_results, sort, category or None, author, title)
    label = " · ".join(x for x in (query, title and f'title "{title}"', author and f"author {author}", category) if x)
    return _format(papers, abstracts=abstracts, heading=f"## arXiv: {label} ({sort})")
