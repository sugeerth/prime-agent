"""Offline tests for the arxiv skill. Run: uv run --no-project --with pytest --with httpx --with beautifulsoup4 pytest tests"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import arxiv  # noqa: E402
from arxiv import client  # noqa: E402

FEED = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/"
      xmlns:arxiv="http://arxiv.org/schemas/atom">
  <opensearch:totalResults>{total}</opensearch:totalResults>
  {entries}
</feed>"""

ENTRY = """<entry>
  <id>http://arxiv.org/abs/{id}v2</id>
  <updated>2025-02-01T00:00:00Z</updated>
  <published>2025-01-15T00:00:00Z</published>
  <title>{title}</title>
  <summary>  We study   verifiable rewards
    for reasoning.  </summary>
  <author><name>Ada Lovelace</name></author>
  <author><name>Alan Turing</name></author>
  <author><name>Grace Hopper</name></author>
  <author><name>Claude Shannon</name></author>
  <arxiv:comment>12 pages</arxiv:comment>
  <arxiv:doi>10.1000/xyz</arxiv:doi>
  <arxiv:primary_category term="cs.LG"/>
  <category term="cs.LG"/><category term="cs.AI"/>
</entry>"""


def feed(*ids: str) -> str:
    entries = "".join(ENTRY.format(id=i, title=f"Paper {i}: Scaling\n  Verifiers") for i in ids)
    return FEED.format(total=len(ids), entries=entries)


class FakeClient:
    def __init__(self, feeds: list[str], html: str | None = None):
        self.feeds = list(feeds)
        self.html_text = html
        self.params: list[dict] = []

    def query(self, params):
        self.params.append(params)
        return client.parse_feed(self.feeds.pop(0))

    def html(self, paper_id):
        return self.html_text


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("PRIME_AGENT_ARXIV_DIR", str(tmp_path))


def use(monkeypatch, fake: FakeClient) -> FakeClient:
    monkeypatch.setattr(arxiv, "_client", fake)
    return fake


def test_parse_feed_normalizes_fields():
    papers, total = client.parse_feed(feed("2501.01234"))
    assert total == 1
    p = papers[0]
    assert (p.id, p.version) == ("2501.01234", "v2")
    assert p.title == "Paper 2501.01234: Scaling Verifiers"
    assert p.abstract == "We study verifiable rewards for reasoning."
    assert p.authors[:2] == ["Ada Lovelace", "Alan Turing"]
    assert p.primary_category == "cs.LG" and p.categories == ["cs.LG", "cs.AI"]
    assert p.short_authors() == "Ada Lovelace, Alan Turing, Grace Hopper et al."
    assert p.pdf_url == "https://arxiv.org/pdf/2501.01234v2"


def test_parse_feed_raises_on_api_error():
    err = FEED.format(
        total=1, entries="<entry><id>http://arxiv.org/api/errors#bad</id><summary>malformed id</summary></entry>"
    )
    with pytest.raises(RuntimeError, match="malformed id"):
        client.parse_feed(err)


@pytest.mark.parametrize(
    "ref,expected",
    [
        ("2310.06825", ("2310.06825", "")),
        ("https://arxiv.org/abs/2310.06825v3", ("2310.06825", "v3")),
        ("https://arxiv.org/pdf/2310.06825v1", ("2310.06825", "v1")),
        ("arXiv:1706.03762", ("1706.03762", "")),
        ("hep-th/9901001v2", ("hep-th/9901001", "v2")),
    ],
)
def test_parse_id(ref, expected):
    assert client.parse_id(ref) == expected


def test_parse_id_rejects_garbage():
    with pytest.raises(ValueError):
        client.parse_id("not a paper")


def test_build_query():
    assert client.build_query("rlhf reward model") == "(all:rlhf AND all:reward AND all:model)"
    assert client.build_query('"chain of thought"', category=["cs.CL", "cs.LG"]) == (
        '(all:"chain of thought") AND (cat:cs.CL OR cat:cs.LG)'
    )
    assert client.build_query('ti:"scaling laws"', author="Kaplan") == '(ti:"scaling laws") AND au:"Kaplan"'
    with pytest.raises(ValueError):
        client.build_query("")


def test_search_and_run(monkeypatch):
    fake = use(monkeypatch, FakeClient([feed("2501.00001", "2501.00002")] * 2))
    papers = asyncio.run(arxiv.search("grpo", max_results=500, sort="date", category="cs.LG"))
    assert [p.id for p in papers] == ["2501.00001", "2501.00002"]
    assert fake.params[0]["max_results"] == 200
    assert fake.params[0]["sortBy"] == "submittedDate"
    md = asyncio.run(arxiv.run("grpo", category="cs.LG"))
    assert md.startswith("## arXiv: grpo · cs.LG (relevance)")
    assert "https://arxiv.org/abs/2501.00002" in md


def test_search_rejects_bad_sort(monkeypatch):
    use(monkeypatch, FakeClient([]))
    with pytest.raises(ValueError):
        asyncio.run(arxiv.search("x", sort="citations"))


def test_get_preserves_order_and_reports_missing(monkeypatch):
    use(monkeypatch, FakeClient([feed("2501.00002", "2501.00001"), feed("2501.00001")]))
    got = asyncio.run(arxiv.get(["2501.00001", "https://arxiv.org/abs/2501.00002"]))
    assert [p.id for p in got] == ["2501.00001", "2501.00002"]
    with pytest.raises(LookupError, match="2501.09999"):
        asyncio.run(arxiv.get(["2501.00001", "2501.09999"]))


def test_bibtex(monkeypatch):
    use(monkeypatch, FakeClient([feed("2501.01234")]))
    bib = asyncio.run(arxiv.bibtex("2501.01234"))
    assert bib.startswith("@misc{lovelace2025paper,")
    assert "author = {Ada Lovelace and Alan Turing and Grace Hopper and Claude Shannon}" in bib
    assert "eprint = {2501.01234}" in bib and "doi = {10.1000/xyz}" in bib


HTML = """<html><body><nav>skip me</nav><article class="ltx_document">
<h1 class="ltx_title">Scaling Verifiers</h1>
<div class="ltx_authors">Ada Lovelace</div>
<section><h2>1 Introduction</h2>
<p>Rewards <math alttext="r(x)"><mi>r</mi></math> are   verifiable.</p>
<figure><figcaption>Figure 1: Accuracy vs steps.</figcaption></figure></section>
<section class="ltx_bibliography"><h2>References</h2><p>[1] Someone.</p></section>
</article></body></html>"""


def test_read_extracts_text(monkeypatch):
    use(monkeypatch, FakeClient([feed("2501.01234")], html=HTML))
    text = asyncio.run(arxiv.read("2501.01234"))
    assert text.startswith("# Paper 2501.01234: Scaling Verifiers")
    assert "## 1 Introduction" in text
    assert "Rewards r(x) are verifiable." in text
    assert "Figure 1: Accuracy vs steps." in text
    assert text.count("Scaling Verifiers") == 1
    assert "skip me" not in text and "References" not in text and "Someone" not in text


def test_read_falls_back_to_abstract(monkeypatch):
    use(monkeypatch, FakeClient([feed("2501.01234")], html=None))
    text = asyncio.run(arxiv.read("2501.01234"))
    assert "No HTML render available" in text
    assert "We study verifiable rewards for reasoning." in text


def test_read_truncates():
    assert client.html_to_text(HTML, max_chars=20).endswith("[truncated]")


def test_watch_returns_only_new(monkeypatch):
    use(monkeypatch, FakeClient([feed("2501.00001", "2501.00002"), feed("2501.00003", "2501.00001")]))
    first = asyncio.run(arxiv.watch("grpo", category="cs.LG"))
    assert [p.id for p in first] == ["2501.00001", "2501.00002"]
    second = asyncio.run(arxiv.watch("grpo", category="cs.LG"))
    assert [p.id for p in second] == ["2501.00003"]
    assert arxiv.forget("grpo", category="cs.LG") is True
    assert arxiv.forget("grpo", category="cs.LG") is False


def test_rate_limit_spacing(monkeypatch):
    sleeps: list[float] = []
    now = [100.0]
    monkeypatch.setattr(client.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(client.time, "sleep", lambda s: sleeps.append(s))
    client.Client._last = 0.0
    c = client.Client.__new__(client.Client)
    c._wait()
    c._wait()
    assert sleeps == [pytest.approx(client.MIN_INTERVAL)]
