from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Mapping
from pathlib import Path

import httpx
import pytest

from crawlmap.crawl import Crawler, retry_after
from crawlmap.errors import CrawlmapError
from crawlmap.graph import Graph
from crawlmap.model import Kind, Site
from crawlmap.rules import Finding, audit
from crawlmap.settings import Settings

START = "https://a.example/"
Reply = httpx.Response | Callable[[httpx.Request], httpx.Response]


def html(body: str, head: str = "<title>t</title>") -> httpx.Response:
    text = f"<html><head>{head}</head><body>{body}</body></html>"
    return httpx.Response(200, text=text, headers={"content-type": "text/html"})


def to(place: str) -> httpx.Response:
    return httpx.Response(301, headers={"location": place})


def links(*places: str) -> str:
    return "".join(f'<a href="{place}">{place}</a>' for place in places)


class Web:
    """A site as a table; unknown addresses are 404."""

    def __init__(self, table: Mapping[str, Reply]) -> None:
        self.table = table
        self.asked: Counter[str] = Counter()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        key = url.removeprefix("https://a.example")
        self.asked[key] += 1
        reply = self.table.get(key)
        if reply is None:
            return httpx.Response(404, text="missing")
        if callable(reply):
            return reply(request)
        # Responses are used up when read, so every visitor gets a copy.
        return httpx.Response(reply.status_code, headers=reply.headers, content=reply.content)


async def crawl(web: Web, start: str = START, state: Path | None = None, **given: object) -> Site:
    settings = Settings.model_validate({"concurrency": 4, **given})
    crawler = Crawler(start, settings, state=state, transport=httpx.MockTransport(web))
    return await crawler.run()


def found(site: Site, **given: object) -> dict[str, list[Finding]]:
    grouped: dict[str, list[Finding]] = {}
    for finding in audit(Graph.build(site), Settings.model_validate(given)):
        grouped.setdefault(finding.rule, []).append(finding)
    return grouped


async def test_every_page_is_asked_for_once() -> None:
    web = Web(
        {"/": html(links("/a", "/a#x", "/b", "./a")), "/a": html(links("/", "/b")), "/b": html("")}
    )
    site = await crawl(web)
    assert {url.removeprefix("https://a.example") for url in site.pages} == {"/", "/a", "/b"}
    # The start is opened twice: first to learn where the site lives.
    assert web.asked["/a"] == web.asked["/b"] == 1
    assert site.complete


async def test_depth_counts_clicks_and_not_redirects() -> None:
    web = Web(
        {
            "/": html(links("/old")),
            "/old": to("/new"),
            "/new": html(links("/end")),
            "/end": html(""),
        }
    )
    site = await crawl(web)
    Graph.build(site)
    depths = {url.removeprefix("https://a.example"): page.depth for url, page in site.pages.items()}
    assert depths == {"/": 0, "/old": 1, "/new": 1, "/end": 2}


async def test_the_site_may_live_at_another_address() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.host == "a.example":
            return to(f"https://www.a.example{request.url.path}")
        return html(links("/x")) if request.url.path == "/" else html("x")

    settings = Settings(external=False)
    crawler = Crawler("a.example", settings, transport=httpx.MockTransport(answer))
    site = await crawler.run()
    assert "https://www.a.example/x" in site.pages


async def test_robots_are_obeyed_and_reported() -> None:
    robots = httpx.Response(200, text="User-agent: *\nDisallow: /secret")
    web = Web({"/": html(links("/secret/1")), "/robots.txt": robots})
    site = await crawl(web)
    assert web.asked["/secret/1"] == 0
    assert site.pages["https://a.example/secret/1"].kind is Kind.blocked
    assert "blocked-page" in found(site)
    assert "broken-link" not in found(site)


async def test_without_an_answer_about_robots_nothing_is_crawled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("crawlmap.crawl._ATTEMPTS", 1)
    web = Web({"/": html(links("/a")), "/robots.txt": httpx.Response(503)})
    with pytest.raises(CrawlmapError, match=r"robots.txt answers 503"):
        await crawl(web)
    assert web.asked["/a"] == 0


async def test_a_busy_server_gets_its_break() -> None:
    answers = [httpx.Response(429, headers={"retry-after": "0"})] * 2

    def busy(_: httpx.Request) -> httpx.Response:
        return answers.pop() if answers else html("fine")

    site = await crawl(Web({"/": html(links("/busy")), "/busy": busy}))
    assert site.pages["https://a.example/busy"].status == 200
    assert "overload" in {moment.signal for moment in site.speed}


async def test_a_stopped_crawl_goes_on(tmp_path: Path) -> None:
    table = {"/": html(links("/a", "/b")), "/a": html(links("/c")), "/b": html(""), "/c": html("")}
    state = tmp_path / "deep" / "state.jsonl"
    whole = await crawl(Web(table), state=state)
    lines = state.read_text(encoding="utf-8").splitlines()
    # As if the power went out in the middle of the third line.
    state.write_text("\n".join([*lines[:3], lines[3][:20]]), encoding="utf-8")
    web = Web(table)
    again = await crawl(web, state=state)
    assert again.pages.keys() == whole.pages.keys()
    visited = {json.loads(line)["url"].removeprefix("https://a.example") for line in lines[1:3]}
    assert not any(web.asked[path] for path in visited - {"/"})


async def test_a_state_of_another_site_is_refused(tmp_path: Path) -> None:
    state = tmp_path / "state.jsonl"
    state.write_text('{"start": "https://b.example/"}\n', encoding="utf-8")
    with pytest.raises(CrawlmapError, match="another crawl"):
        await crawl(Web({"/": html("")}), state=state)


async def test_the_limit_counts_pages_and_not_images() -> None:
    images = "".join(f"<img alt='' src=/{n}.png>" for n in range(20))
    pages = {f"/{n}": html(images) for n in range(10)}
    site = await crawl(Web({"/": html(links(*pages)), **pages}), max_pages=5)
    assert sum(page.kind is Kind.page for page in site.pages.values()) == 5
    assert not site.complete


async def test_endless_addresses_are_cut_off() -> None:
    def calendar(request: httpx.Request) -> httpx.Response:
        return html(
            links(
                f"/cal?m={int(request.url.params['m']) + 1}",
                f"/cal?m={int(request.url.params['m']) + 2}",
            )
        )

    table: dict[str, Reply] = {"/": html(links("/cal?m=0"))}
    table |= {f"/cal?m={m}": calendar for m in range(400)}
    site = await crawl(Web(table), max_depth=200)
    assert site.endless == ["/cal"]
    assert len(site.pages) == 101


async def test_pages_that_only_the_sitemap_knows() -> None:
    urls = "".join(
        f"<url><loc>https://a.example{p}</loc></url>" for p in ("/", "/lost", "/gone", "/hidden")
    )
    web = Web(
        {
            "/": html(links("/hidden")),
            "/lost": html(links("/lost2")),
            "/lost2": html(""),
            "/hidden": html("", "<meta name=robots content=noindex>"),
            "/sitemap.xml": httpx.Response(200, text=f"<urlset>{urls}</urlset>"),
        }
    )
    site = await crawl(web)
    report = found(site)
    assert [f.url for f in report["orphan"]] == ["https://a.example/lost"]
    assert {f.detail for f in report["bad-sitemap"]} == {"HTTP 404", "says noindex"}
    assert site.pages["https://a.example/lost2"].depth is None


async def test_missing_pages_that_say_200_are_unmasked() -> None:
    sorry = "Sorry this page has moved or never existed please try the search instead " * 3

    def anything(_: httpx.Request) -> httpx.Response:
        return html(f"<p>{sorry}</p>")

    class Polite(Web):
        def __call__(self, request: httpx.Request) -> httpx.Response:
            answer = super().__call__(request)
            missing = answer.status_code == 404 and request.url.path != "/robots.txt"
            return anything(request) if missing else answer

    site = await crawl(
        Polite({"/": html(links("/nothing", "/real")), "/real": html("real text " * 9)})
    )
    assert [f.url for f in found(site)["soft-404"]] == ["https://a.example/nothing"]


async def test_links_to_other_sites() -> None:
    def outside(status: int) -> Callable[[httpx.Request], httpx.Response]:
        return lambda _: httpx.Response(status)

    def shy(request: httpx.Request) -> httpx.Response:
        return httpx.Response(405 if request.method == "HEAD" else 200)

    def dead(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no such host", request=request)

    table: dict[str, Reply] = {
        "/": html(
            links(
                "https://ok.example/",
                "https://gone.example/",
                "https://no-robots.example/",
                "https://shy.example/",
                "https://dead.example/",
            )
        ),
        "https://ok.example/": outside(200),
        "https://gone.example/": outside(404),
        "https://no-robots.example/": outside(403),
        "https://shy.example/": shy,
        "https://dead.example/": dead,
    }
    report = found(await crawl(Web(table)))
    assert {(f.url, f.detail) for f in report["broken-external"]} == {
        ("https://gone.example/", "HTTP 404"),
        ("https://dead.example/", "ConnectError: no such host"),
    }
    web = Web(table)
    await crawl(web, external=False)
    assert not any("example/" in url for url in web.asked)


async def test_a_dead_start_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("crawlmap.crawl._ATTEMPTS", 1)

    def dead(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no such host", request=request)

    with pytest.raises(CrawlmapError, match="cannot open"):
        await crawl(Web({"/": dead}))


def test_what_retry_after_may_say() -> None:
    assert retry_after("7") == 7
    assert retry_after("99999") == 120
    assert retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0
    assert retry_after("") == retry_after("soon") == 0


async def test_rules_about_canonicals_chains_and_assets() -> None:
    def canonical(place: str) -> str:
        return f"<title>{place}</title><link rel=canonical href={place}>"

    web = Web(
        {
            "/": html(
                links("/a", "/b", "/one", "/self")
                + '<img alt="" src="/no.png"><script src="http://b.example/x.js"></script>'
            ),
            "/a": html("", canonical("/missing")),
            "/b": html("", canonical("/moved")),
            "/self": html("", canonical("/self")),
            "/moved": to("/"),
            "/one": to("/two"),
            "/two": to("/three"),
            "/three": html(""),
        }
    )
    report = found(await crawl(web, external=False))
    assert {(f.url[-2:], f.detail) for f in report["bad-canonical"]} == {
        ("/a", "/missing answers 404"),
        ("/b", "/moved redirects"),
    }
    assert [f.detail for f in report["redirect-chain"]] == ["/one -> /two -> /three"]
    assert [f.url for f in report["broken-asset"]] == ["https://a.example/no.png"]
    assert [f.url for f in report["mixed-content"]] == ["http://b.example/x.js"]
    assert "broken-link" not in report


async def test_importance_flows_along_links() -> None:
    web = Web(
        {
            "/": html(links("/hub", "/leaf")),
            "/hub": html(links("/")),
            "/leaf": html(links("/hub") + '<a rel=nofollow href="/shy">s</a>'),
            "/shy": html(links("/hub")),
        }
    )
    graph = Graph.build(await crawl(web))
    rank = {url.removeprefix("https://a.example"): value for url, value in graph.rank.items()}
    assert rank["/hub"] > rank["/leaf"] > rank["/shy"]
    assert sum(rank.values()) == pytest.approx(len(rank))
