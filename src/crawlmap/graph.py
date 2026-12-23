"""The site as a graph: ways in, distances and importance."""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field

from crawlmap.model import Kind, Link, Page, Site

_HOPS = 10


@dataclass(frozen=True, slots=True)
class Route:
    """Where an address leads in the end."""

    hops: tuple[str, ...]
    loop: bool = False

    @property
    def end(self) -> str:
        return self.hops[-1]


@dataclass(slots=True)
class Graph:
    site: Site
    inbound: dict[str, list[tuple[Page, Link]]] = field(default_factory=dict)
    rank: dict[str, float] = field(default_factory=dict)
    """Share of a random visitor's time, 1.0 is an average page."""

    @classmethod
    def build(cls, site: Site) -> Graph:
        graph = cls(site)
        inbound: defaultdict[str, list[tuple[Page, Link]]] = defaultdict(list)
        for page in site.pages.values():
            for link in page.links:
                inbound[link.url].append((page, link))
        graph.inbound = dict(inbound)
        graph._measure_depth()
        graph.rank = graph._pagerank()
        return graph

    def route(self, url: str) -> Route:
        hops = [url]
        while (page := self.site.pages.get(hops[-1])) is not None and page.location:
            if page.location in hops or len(hops) > _HOPS:
                return Route((*hops, page.location), loop=True)
            hops.append(page.location)
        return Route(tuple(hops))

    def _measure_depth(self) -> None:
        """Clicks from the start. A redirect is not a click."""
        pages = self.site.pages
        for each in pages.values():
            each.depth = None
        queue = deque([(self.site.start, 0)])
        while queue:
            url, depth = queue.popleft()
            page = pages.get(url)
            if page is None or page.depth is not None:
                continue
            page.depth = depth
            if page.location:
                # The front of the queue: same distance.
                queue.appendleft((page.location, depth))
            queue.extend((link.url, depth + 1) for link in page.links)

    def _pagerank(self, damping: float = 0.85, tolerance: float = 1e-9) -> dict[str, float]:
        nodes = [p.url for p in self.site.pages.values() if p.kind is Kind.page and p.ok]
        if not nodes:
            return {}
        known = set(nodes)
        targets: dict[str, list[str]] = {}
        for url in nodes:
            ends = (
                self.route(link.url).end
                for link in self.site.pages[url].links
                if not link.nofollow and not link.asset
            )
            targets[url] = [end for end in dict.fromkeys(ends) if end in known and end != url]
        count = len(nodes)
        rank = dict.fromkeys(nodes, 1 / count)
        for _ in range(200):
            idle = sum(rank[url] for url in nodes if not targets[url])
            fresh = dict.fromkeys(nodes, (1 - damping + damping * idle) / count)
            for url in nodes:
                for target in targets[url]:
                    fresh[target] += damping * rank[url] / len(targets[url])
            change = sum(abs(fresh[url] - rank[url]) for url in nodes)
            rank = fresh
            if change < tolerance:
                break
        return {url: value * count for url, value in rank.items()}
