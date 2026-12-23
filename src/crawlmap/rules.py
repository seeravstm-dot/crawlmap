"""What can be wrong with a site. Every rule is a function that yields findings."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import urlsplit

from pydantic import BaseModel

from crawlmap.graph import Graph
from crawlmap.model import Kind, Page
from crawlmap.settings import Settings
from crawlmap.simhash import CLOSE, clusters, distance

# These answers are for robots, a person may well see the page.
_SHY = {401, 403, 405, 406, 429, 451, 503, 999}
_FEW_WORDS = 40


class Severity(StrEnum):
    error = "error"
    warning = "warning"
    notice = "notice"


class Finding(BaseModel):
    rule: str
    severity: Severity
    url: str
    detail: str
    sources: list[str] = []
    """Pages to edit in order to fix it."""

    @property
    def key(self) -> tuple[str, str]:
        return self.rule, self.url


@dataclass(frozen=True, slots=True)
class Case:
    graph: Graph
    settings: Settings

    @property
    def pages(self) -> list[Page]:
        """Pages a visitor can read."""
        return [p for p in self.graph.site.pages.values() if p.kind is Kind.page and p.ok]

    @property
    def indexed(self) -> list[Page]:
        """Pages a search engine is supposed to show."""
        return [p for p in self.pages if not p.noindex and p.canonical in ("", p.url)]

    def sources(self, url: str) -> list[str]:
        return list(dict.fromkeys(page.url for page, _ in self.graph.inbound.get(url, [])))


Found = Iterator[tuple[str, str, list[str]]]
Check = Callable[[Case], Found]


@dataclass(frozen=True, slots=True)
class Rule:
    name: str
    severity: Severity
    about: str
    check: Check


RULES: dict[str, Rule] = {}


def rule(name: str, severity: Severity, about: str) -> Callable[[Check], Check]:
    def register(check: Check) -> Check:
        RULES[name] = Rule(name, severity, about, check)
        return check

    return register


def audit(graph: Graph, settings: Settings) -> list[Finding]:
    case = Case(graph, settings)
    found = [
        Finding(rule=r.name, severity=r.severity, url=url, detail=detail, sources=sources)
        for r in RULES.values()
        for url, detail, sources in r.check(case)
    ]
    order = list(Severity)
    # Among equals, what many pages link to matters more.
    return sorted(found, key=lambda f: (order.index(f.severity), f.rule, -len(f.sources), f.url))


def _simplest_first(urls: list[str]) -> list[str]:
    """Pages arrive in any order, reports should not."""
    return sorted(urls, key=lambda url: (len(url), url))


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


@rule("broken-link", Severity.error, "A link inside the site leads to an error")
def _broken_link(case: Case) -> Found:
    for page in case.graph.site.pages.values():
        if page.kind is Kind.external or not page.broken:
            continue
        linked = [link for _, link in case.graph.inbound.get(page.url, [])]
        if linked and all(link.asset for link in linked):
            continue
        sources = case.sources(page.url)
        if sources or page.url == case.graph.site.start:
            yield page.url, page.error or f"HTTP {page.status}", sources


@rule("broken-asset", Severity.error, "An image, script or style sheet does not load")
def _broken_asset(case: Case) -> Found:
    for page in case.graph.site.pages.values():
        linked = [link for _, link in case.graph.inbound.get(page.url, [])]
        if page.broken and linked and all(link.asset for link in linked):
            if page.kind is Kind.external and page.status in _SHY:
                continue
            yield page.url, page.error or f"HTTP {page.status}", case.sources(page.url)


@rule("broken-external", Severity.warning, "A link to another site leads nowhere")
def _broken_external(case: Case) -> Found:
    for page in case.graph.site.pages.values():
        linked = [link for _, link in case.graph.inbound.get(page.url, [])]
        if page.kind is not Kind.external or all(link.asset for link in linked):
            continue
        if page.broken and page.status not in _SHY:
            yield page.url, page.error or f"HTTP {page.status}", case.sources(page.url)


@rule("redirect-loop", Severity.error, "Redirects lead back to where they came from")
def _redirect_loop(case: Case) -> Found:
    reported: set[str] = set()
    for page in case.graph.site.pages.values():
        route = case.graph.route(page.url)
        if route.loop and page.url not in reported:
            reported.update(route.hops)
            yield page.url, " -> ".join(_short(hop) for hop in route.hops), case.sources(page.url)


@rule("redirect-chain", Severity.warning, "Several redirects in a row instead of one")
def _redirect_chain(case: Case) -> Found:
    for page in case.graph.site.pages.values():
        route = case.graph.route(page.url)
        # Report the first address of a chain, not every part of it.
        if len(route.hops) > 2 and not route.loop and case.sources(page.url):
            yield page.url, " -> ".join(_short(hop) for hop in route.hops), case.sources(page.url)


@rule("redirected-link", Severity.notice, "A link inside the site could go straight to the target")
def _redirected_link(case: Case) -> Found:
    for page in case.graph.site.pages.values():
        route = case.graph.route(page.url)
        if len(route.hops) == 2 and not route.loop and (sources := case.sources(page.url)):
            yield page.url, f"goes to {_short(route.end)}", sources


@rule("missing-anchor", Severity.warning, "A link points to a part of a page that is not there")
def _missing_anchor(case: Case) -> Found:
    wanted: defaultdict[tuple[str, str], list[str]] = defaultdict(list)
    for url, uses in case.graph.inbound.items():
        end = case.graph.site.pages.get(case.graph.route(url).end)
        if end is None or end.kind is not Kind.page or not end.ok:
            continue
        for source, link in uses:
            # `#top` works without an anchor, `#/path` and `#!` belong to scripts.
            special = link.fragment.lower() in ("", "top") or link.fragment[:1] in "/!:~"
            if not special and link.fragment not in end.anchors:
                wanted[end.url, link.fragment].append(source.url)
    for (url, fragment), sources in wanted.items():
        yield f"{url}#{fragment}", f"no element with id {fragment!r}", list(dict.fromkeys(sources))


@rule("soft-404", Severity.error, "A missing page that says 200")
def _soft_404(case: Case) -> Found:
    site = case.graph.site
    if not site.missing_print:
        return
    missing = int(site.missing_print, 16)
    for page in case.pages:
        if page.print and distance(int(page.print, 16), missing) <= CLOSE:
            yield page.url, "looks like the page for a made up address", case.sources(page.url)


@rule("orphan", Severity.warning, "In the sitemap, but no page links to it")
def _orphan(case: Case) -> Found:
    for url in case.graph.site.sitemap:
        page = case.graph.site.pages.get(url)
        if page is not None and page.ok and page.depth is None and not case.sources(url):
            yield url, "nobody can click to this page", []


@rule("bad-sitemap", Severity.warning, "The sitemap lists an address that should not be there")
def _bad_sitemap(case: Case) -> Found:
    for url in case.graph.site.sitemap:
        page = case.graph.site.pages.get(url)
        if page is None:
            continue
        if page.kind is Kind.blocked:
            yield url, "forbidden by robots.txt", []
        elif page.location:
            yield url, f"redirects to {_short(page.location)}", []
        elif page.broken:
            yield url, page.error or f"HTTP {page.status}", []
        elif page.noindex:
            yield url, "says noindex", []
        elif page.canonical and page.canonical != url:
            yield url, f"canonical is {_short(page.canonical)}", []


@rule("bad-canonical", Severity.error, "The canonical address is not a good page")
def _bad_canonical(case: Case) -> Found:
    for page in case.pages:
        if not page.canonical or page.canonical == page.url:
            continue
        target = case.graph.site.pages.get(page.canonical)
        if target is None:
            continue
        reason = (
            f"answers {target.status or target.error}" if target.broken
            else "redirects" if target.location
            else "says noindex" if target.noindex
            else f"has another canonical, {_short(target.canonical)}"
            if target.canonical and target.canonical != target.url
            else ""
        )  # fmt: skip
        if reason:
            yield page.url, f"{_short(page.canonical)} {reason}", [page.url]


@rule("duplicate-title", Severity.warning, "Several pages have the same title")
def _duplicate_title(case: Case) -> Found:
    groups: defaultdict[str, list[str]] = defaultdict(list)
    for page in case.indexed:
        if page.title:
            groups[page.title].append(page.url)
    for title, group in groups.items():
        if len(group) > 1:
            urls = _simplest_first(group)
            yield urls[0], f"{_plural(len(urls), 'page')} are called {title!r}", urls


@rule("duplicate-content", Severity.warning, "Almost the same text at several addresses")
def _duplicate_content(case: Case) -> Found:
    prints = {p.url: int(p.print, 16) for p in case.indexed if p.print and p.words >= _FEW_WORDS}
    for group in clusters(prints):
        urls = _simplest_first(group)
        yield urls[0], f"{_plural(len(urls), 'page')} with nearly equal text", urls


@rule("missing-title", Severity.warning, "The page has no title")
def _missing_title(case: Case) -> Found:
    for page in case.indexed:
        if not page.title:
            yield page.url, "the search result will show the address", [page.url]


@rule("missing-description", Severity.notice, "The page has no description for search results")
def _missing_description(case: Case) -> Found:
    for page in case.indexed:
        if not page.description:
            yield page.url, "", [page.url]


@rule("headings", Severity.notice, "The page has no main heading, or several")
def _headings(case: Case) -> Found:
    for page in case.indexed:
        if len(page.headings) != 1:
            count = len(page.headings)
            yield page.url, f"{_plural(count, 'h1 element') if count else 'no h1'}", [page.url]


@rule("mixed-content", Severity.error, "A secure page loads something over plain HTTP")
def _mixed_content(case: Case) -> Found:
    unsafe: defaultdict[str, dict[str, None]] = defaultdict(dict)
    for page in case.pages:
        if urlsplit(page.url).scheme == "https":
            for link in page.links:
                if link.asset and link.url.startswith("http:"):
                    unsafe[link.url][page.url] = None
    for url, sources in unsafe.items():
        yield url, "browsers block it", list(sources)


@rule("images-without-alt", Severity.notice, "Images without a text for people who cannot see them")
def _alt(case: Case) -> Found:
    for page in case.pages:
        if page.images_without_alt:
            yield page.url, _plural(page.images_without_alt, "image"), [page.url]


@rule("deep-page", Severity.notice, "Too many clicks from the start")
def _deep(case: Case) -> Found:
    for page in case.pages:
        if page.depth is not None and page.depth > case.settings.deep_clicks:
            yield page.url, _plural(page.depth, "click"), case.sources(page.url)


@rule("slow-page", Severity.warning, "The page takes long to load")
def _slow(case: Case) -> Found:
    for page in case.pages:
        if page.ms > case.settings.slow_ms:
            yield page.url, f"{page.ms / 1000:.1f} s", [page.url]


@rule("large-page", Severity.warning, "The HTML alone is very large")
def _large(case: Case) -> Found:
    for page in case.pages:
        if page.size > case.settings.large_kb * 1000:
            yield page.url, f"{page.size / 1000:,.0f} kB", [page.url]


@rule("blocked-page", Severity.notice, "Linked from the site, but forbidden by robots.txt")
def _blocked(case: Case) -> Found:
    for page in case.graph.site.pages.values():
        if page.kind is Kind.blocked and (sources := case.sources(page.url)):
            yield page.url, "", sources


@rule("endless-addresses", Severity.warning, "One path makes more and more addresses")
def _endless(case: Case) -> Found:
    for path in case.graph.site.endless:
        yield path, "the crawl skipped the rest", []


def _short(url: str) -> str:
    parts = urlsplit(url)
    return (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
