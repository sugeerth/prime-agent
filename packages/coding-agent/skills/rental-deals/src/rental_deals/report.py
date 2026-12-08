"""Markdown rendering for DealReport."""

from __future__ import annotations

from .models import DealReport, Listing
from .scoring import VERIFY_PCT


def _table(rows: list[Listing], title: str) -> str:
    lines = [f"## {title}", ""]
    if not rows:
        lines.append("_No matching listings._")
        return "\n".join(lines)
    lines.append("| # | Rent | Beds | $/sqft | Below mkt | Where | Listing |")
    lines.append("|--:|-----:|:----:|-------:|----------:|-------|---------|")
    for i, x in enumerate(rows, 1):
        deal = f"**{x.deal_pct:+.0f}%**" if x.deal_pct else "-"
        if x.deal_pct >= VERIFY_PCT:
            deal += " (verify)"
        ppsf = f"${x.ppsf:.2f}" if x.ppsf else "-"
        beds = f"{x.beds:g}" if x.beds is not None else "?"
        src = {"craigslist": "CL", "zillow": "Z"}.get(x.source, x.source)
        title = x.title[:42].replace("|", "/")
        lines.append(
            f"| {i} | ${x.price:,} | {beds} | {ppsf} | {deal} | {x.where[:24]} | [{src}: {title}]({x.url}) |"
        )
    return "\n".join(lines)


def _flagged(rows: list[Listing]) -> str:
    lines = ["| Rent | Beds | Why filtered | Where | Listing |", "|-----:|:----:|--------------|-------|---------|"]
    for x in rows:
        beds = f"{x.beds:g}" if x.beds is not None else "?"
        lines.append(f"| ${x.price:,} | {beds} | {', '.join(x.flags)} | {x.where[:20]} | [link]({x.url}) |")
    return "\n".join(lines)


def render(r: DealReport) -> str:
    q = r.query
    out = [
        f"# Rental deals: {', '.join(q.cities)}",
        f"_budget <= {'$' + format(q.budget, ',') if q.budget else 'any'} · beds >= {q.beds or 'studio'}"
        f" · {r.generated_at}_",
        "",
        f"Pulled **{r.pulled}** unique listings; **{len(r.deals) + len(r.verify)}** pass quality filters "
        f"({len(r.deals)} solid, {len(r.verify)} suspiciously cheap); {len(r.filtered)} filtered out.",
        "",
    ]
    if r.new is not None:
        out.append(_table(r.new, f"New since last run ({len(r.new)})"))
        out.append("")
    out.append(_table(r.top, f"Top {len(r.top)} below-market deals"))
    if r.verify:
        out += ["", _table(r.verify[:8], f"Suspiciously cheap: verify first (>= {VERIFY_PCT:.0f}% below market)")]
        out.append("\n_Scam / BMR / out-of-area risk. Never wire a deposit before seeing the unit in person._")
    if r.filtered:
        out += ["", f"<details><summary>{len(r.filtered)} filtered out</summary>", "", _flagged(r.filtered[:10]), "", "</details>"]
    if r.warnings:
        out += ["", "Warnings:"] + [f"- {w}" for w in r.warnings]
    return "\n".join(out)
