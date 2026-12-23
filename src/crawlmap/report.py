"""The map: one HTML file that needs nothing from the network."""

from __future__ import annotations

import json
from collections import Counter, deque
from collections.abc import Sequence
from html import escape
from importlib.resources import files
from typing import Any

from crawlmap.graph import Graph
from crawlmap.model import Kind, Page, Speed
from crawlmap.rules import RULES, Finding, Severity
from crawlmap.urls import host_of, section_of


def _label(page: Page, host: str) -> str:
    rest = page.url.partition(host)[2] if host_of(page.url) == host else page.url
    text = rest or "/"
    return text if len(text) <= 64 else f"{text[:40]}...{text[-20:]}"


def _state(page: Page) -> str:
    if page.kind is Kind.blocked:
        return "blocked by robots.txt"
    if page.location:
        return f"{page.status}, redirect"
    return page.error or f"HTTP {page.status}"


def _tree(graph: Graph, index: dict[str, int], start: str) -> list[tuple[int, int]]:
    """For every page, the first way in. All links at once are a ball of wool."""
    pages = graph.site.pages
    # A link that is on every page is a menu, and says little about its target.
    menu = Counter(url for page in pages.values() for url in {link.url for link in page.links})
    edges: list[tuple[int, int]] = []
    found = {start}
    queue = deque([start])
    later = deque(url for url in index if pages[url].depth is None)
    while queue or later:
        if not queue:
            url = later.popleft()
            if url in found:
                continue
            found.add(url)
            queue.append(url)
        here = queue.popleft()
        page = pages[here]
        targets = [page.location] if page.location else [link.url for link in page.links]
        for target in sorted(dict.fromkeys(targets), key=lambda u: menu[u] < len(pages) / 2):
            if target in index and target not in found:
                found.add(target)
                edges.append((index[here], index[target]))
                queue.append(target)
    return edges


def render(graph: Graph, findings: Sequence[Finding], *, limit: int = 3000) -> str:
    site = graph.site
    start = graph.route(site.start).end
    host = host_of(start if start in site.pages else site.start)
    worst: dict[str, Severity] = {}
    for finding in reversed(findings):
        worst[finding.url.partition("#")[0]] = finding.severity

    shown = [
        page
        for page in site.pages.values()
        if page.kind in (Kind.page, Kind.blocked) or page.broken or page.location
    ]
    shown.sort(key=lambda p: (p.url != site.start, not p.broken, -graph.rank.get(p.url, 0)))
    shown = shown[:limit]
    index = {page.url: number for number, page in enumerate(shown)}

    nodes = [
        {
            "url": page.url,
            "label": _label(page, host),
            "title": page.title[:120],
            "state": _state(page),
            "bad": page.broken,
            "warn": worst.get(page.url) in (Severity.error, Severity.warning),
            "depth": page.depth,
            "rank": round(graph.rank.get(page.url, 0), 3),
            "in": len({source.url for source, _ in graph.inbound.get(page.url, [])}),
            "out": len({link.url for link in page.links if not link.asset}),
            "words": page.words,
            "ms": page.ms,
        }
        for page in shown
    ]
    links = {
        (index[page.url], index[link.url])
        for page in shown
        for link in page.links
        if link.url in index and link.url != page.url
    }
    counts = Counter(finding.severity for finding in findings)
    sections = Counter(section_of(p.url) for p in site.pages.values() if p.kind is Kind.page)
    data: dict[str, Any] = {
        "host": host,
        "note": f"{len(sections)} sections" + ("" if site.complete else ", stopped at the limit"),
        "tiles": [
            [f"{sum(p.kind is Kind.page and p.ok for p in site.pages.values()):,}", "pages"],
            [f"{counts[Severity.error]:,}", "errors"],
            [f"{counts[Severity.warning]:,}", "warnings"],
            [f"{counts[Severity.notice]:,}", "notices"],
            [f"{site.requests:,}", "requests"],
            [f"{site.seconds:,.1f} s", "time"],
        ],
        "speed": [[m.at, m.window, m.signal] for m in _thin(site.speed)],
        "nodes": nodes,
        "tree": _tree(graph, index, shown[0].url) if shown else [],
        "links": sorted(links),
        "rules": {r.name: {"severity": r.severity, "about": r.about} for r in RULES.values()},
        "findings": [
            {
                "rule": f.rule,
                "label": _label(Page(url=f.url, kind=Kind.page), host) if "://" in f.url else f.url,
                "detail": f.detail,
                "pages": f"on {len(f.sources)} pages" if len(f.sources) > 1 else "",
                "node": index.get(f.url.partition("#")[0], -1),
                "sources": [index[url] for url in f.sources[:500] if url in index],
            }
            for f in findings
        ],
    }
    # `</script>` in a title must not end the data.
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    template = files("crawlmap").joinpath("report.html").read_text(encoding="utf-8")
    return template.replace("__TITLE__", escape(f"{host}: link map")).replace("__DATA__", text)


def _thin(items: Sequence[Speed], most: int = 400) -> list[Speed]:
    step = len(items) / most
    return list(items) if step <= 1 else [items[int(i * step)] for i in range(most)]
