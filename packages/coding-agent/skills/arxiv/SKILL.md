---
name: arxiv
description: Search arXiv, read paper full text, export BibTeX, and watch a topic for newly submitted papers. No API key. Use when the user asks for papers, related work, a literature review, citations, what is new on a research topic, or to read or summarize an arXiv paper by id or URL.
---

# arXiv

Call directly in the IPython kernel:

```python
print(await arxiv("verifiable rewards", category="cs.LG", sort="date"))  # markdown list
papers = await arxiv.search('ti:"scaling laws"', author="Kaplan", max_results=20)
paper  = await arxiv.get("https://arxiv.org/abs/2310.06825")   # or a list of ids
text   = await arxiv.read("2310.06825")                         # full text, markdown headings
bib    = await arxiv.bibtex(["2310.06825", "1706.03762"])
new    = await arxiv.watch("reward hacking", category="cs.LG")  # unseen papers only
```

`Paper` fields: `id`, `version`, `title`, `authors`, `abstract`, `published`,
`updated`, `primary_category`, `categories`, `comment`, `journal_ref`, `doi`,
`url`, `pdf_url`, `.bibtex()`, `.to_dict()`.

## Queries

- Plain text matches every word in any field: `"mixture of experts routing"`.
  Quote phrases: `'"chain of thought" faithfulness'`.
- arXiv fielded syntax passes through: `ti:`, `au:`, `abs:`, `cat:`, with `AND`,
  `OR`, `ANDNOT`.
- `category` takes one category or a list (`["cs.LG", "cs.CL"]`).
- `sort`: `"relevance"` (default), `"date"` (newest submitted), `"updated"`.

## Reading papers

`read()` uses arXiv's HTML render and keeps section headings, which makes the
text easy to split by section for `rlm(...)` sub-agents on long papers. It
truncates at 60,000 characters by default (`max_chars=None` for everything). Older
or PDF-only papers fall back to the abstract and PDF link.

## Literature workflows

- Related work: search a few phrasings, dedupe by `id`, read the abstracts,
  then `read()` only the most relevant papers.
- Always cite with the arXiv id and URL. Do not invent papers or results that are
  not in the returned text.

## Watching a topic

`watch()` returns papers not returned by previous calls with the same query,
category, and author, with state under `~/.prime/agent/arxiv/` (override with
`PRIME_AGENT_ARXIV_DIR`). The first call returns the current newest papers.
Pair it with a schedule for a daily digest:

```bash
prime-agent schedule add <agent> "0 8 * * 1-5" -- \
  "Run arxiv.watch('reward hacking', category='cs.LG'). Summarize each new paper in two lines; say nothing if none."
```

`arxiv.forget(query, category=..., author=...)` resets one watch.

The client waits 3 seconds between API requests, as arXiv asks; batch ids into
one `get([...])` call rather than looping.
