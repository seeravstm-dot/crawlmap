"""A small shop with a blog, manuals and one flaw of every kind, served on this machine."""

from __future__ import annotations

import asyncio
import random
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from html import escape
from urllib.parse import urlsplit

_REASONS = {200: "OK", 301: "Moved Permanently", 404: "Not Found", 429: "Too Many Requests"}
_WORDS = [
    "clay",
    "glaze",
    "kiln",
    "wheel",
    "bowl",
    "handle",
    "rim",
    "foot",
    "slip",
    "bisque",
    "firing",
    "oxide",
    "cobalt",
    "ash",
    "celadon",
    "porcelain",
    "stoneware",
    "studio",
    "batch",
    "crack",
    "polish",
    "weight",
    "balance",
    "shelf",
    "order",
    "parcel",
    "repair",
    "summer",
    "winter",
    "morning",
    "table",
    "kitchen",
    "guest",
    "letter",
    "price",
    "season",
    "colour",
    "surface",
    "texture",
]


@dataclass(slots=True)
class Answer:
    body: str = ""
    status: int = 200
    type: str = "text/html; charset=utf-8"
    headers: dict[str, str] = field(default_factory=dict)
    delay: float = 0.0


Pages = dict[str, Answer]


def _prose(seed: str, count: int = 90) -> str:
    rng = random.Random(seed)
    return " ".join(rng.choice(_WORDS) for _ in range(count)).capitalize() + "."


def _page(title: str, body: str, *, head: str = "", heading: str | None = None) -> Answer:
    menu = " ".join(f'<a href="/{s}/">{s}</a>' for s in ("shop", "blog", "manuals"))
    return Answer(
        "<!doctype html><html lang=en><head>"
        + (f"<title>{escape(title)}</title>" if title else "")
        + f'<meta name="description" content="About {escape(title.lower())}">{head}'
        '<link rel="stylesheet" href="/style.css"></head><body>'
        f'<header><a href="/">Clay &amp; Co</a> {menu}</header>'
        f"<main><h1>{escape(heading or title)}</h1>{body}</main>"
        '<footer><a href="/about">About us</a> <a href="/terms">Terms</a></footer></body></html>'
    )


def _list(links: list[tuple[str, str]]) -> str:
    return "".join(f'<p><a href="{url}">{escape(text)}</a></p>' for url, text in links)


def build(elsewhere: str) -> Pages:
    """The whole site as a table of answers. `elsewhere` is another site to link to."""
    rng = random.Random(4)
    pages: Pages = {}
    kinds = ("mugs", "bowls", "vases", "plates", "lamps")
    pages["/"] = _page(
        "Clay & Co",
        _prose("home") + _list([(f"/shop/{k}/", k) for k in kinds] + [("/store", "Old shop")]),
    )
    for name in ("about", "terms"):
        pages[f"/{name}"] = _page(name.capitalize(), _prose(name))
    pages["/style.css"] = Answer("body{}", type="text/css")

    items: list[str] = []
    for kind in kinds:
        inside = [f"/shop/{kind}/{n}" for n in range(1, 13)]
        items += inside
        pages[f"/shop/{kind}/"] = _page(
            f"{kind.capitalize()} by hand",
            _prose(kind) + _list([(url, f"{kind} no. {url[-2:].strip('/')}") for url in inside]),
        )
        for number, url in enumerate(inside, 1):
            also = rng.sample([i for i in inside if i != url], 3)
            pages[url] = _page(
                f"{kind[:-1].capitalize()} no. {number}",
                f'<img src="/photo.jpg" alt="{kind}">'
                + _prose(url)
                + _list([(u, u) for u in also]),
            )
    pages["/photo.jpg"] = Answer("jpg", type="image/jpeg")
    pages["/shop/"] = _page("Shop", _prose("shop") + _list([(f"/shop/{k}/", k) for k in kinds]))

    posts = [f"/blog/{2019 + n // 8}/post-{n}" for n in range(1, 41)]
    for n in range(5):
        more = [(f"/blog/?page={n + 2}", "older")] if n < 4 else []
        path = "/blog/" if n == 0 else f"/blog/?page={n + 1}"
        listed = [(url, f"Post {url[-2:].strip('-')}") for url in posts[n * 8 : n * 8 + 8]]
        pages[path] = _page(f"Blog, page {n + 1}", _prose(path) + _list(listed + more))
    for number, url in enumerate(posts, 1):
        pages[url] = _page(
            f"Post {number}: {_prose(url, 3)[:-1]}",
            _prose(url)
            + _list([(rng.choice(items), "the piece"), (rng.choice(posts), "see also")]),
        )

    guides = [f"/manuals/{name}" for name in ("glazing", "firing", "cleaning", "packing", "setup")]
    pages["/manuals/"] = _page("Manuals", _prose("m") + _list([(g, g[9:]) for g in guides]))
    for url in guides:
        parts = "".join(f'<h2 id="part-{n}">Part {n}</h2>{_prose(url + str(n))}' for n in (1, 2, 3))
        pages[url] = _page(f"Manual: {url[9:]}", parts + _list([(f"{url}#part-2", "Part 2")]))

    _spoil(pages, elsewhere)
    listed_pages = [u for u in pages if not u.endswith((".css", ".jpg")) and "?" not in u][:60]
    listed_pages += ["/sale/spring", "/thanks", "/blog/2018/removed"]
    entries = "".join(f"<url><loc>{{origin}}{url}</loc></url>" for url in listed_pages)
    pages["/sitemap.xml"] = Answer(
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{entries}</urlset>',
        type="application/xml",
    )
    pages["/robots.txt"] = Answer(
        "User-agent: *\nDisallow: /admin/\nAllow: /admin/help$\nSitemap: {origin}/sitemap.xml\n",
        type="text/plain",
    )
    return pages


PLANTED: dict[str, str] = {
    "broken-link": "/blog/2017/lost",
    "broken-asset": "/img/kiln.png",
    "broken-external": "/gone",
    "redirect-loop": "/account",
    "redirect-chain": "/store",
    "redirected-link": "/manuals/care",
    "missing-anchor": "/manuals/setup#part-9",
    "orphan": "/sale/spring",
    "bad-sitemap": "/thanks",
    "bad-canonical": "/shop/vases/3",
    "duplicate-title": "/shop/bowls/4",
    "duplicate-content": "/blog/2020/post-9",
    "missing-title": "/shop/plates/6",
    "missing-description": "/blog/2021/post-20",
    "headings": "/shop/lamps/2",
    "images-without-alt": "/shop/lamps/5",
    "deep-page": "/archive/6",
    "slow-page": "/manuals/firing",
    "blocked-page": "/admin/orders",
    "endless-addresses": "/calendar",
}


def _spoil(pages: Pages, elsewhere: str) -> None:
    def add(url: str, html: str) -> None:
        pages[url].body = pages[url].body.replace("</main>", f"{html}</main>")

    for url in ("/blog/2019/post-3", "/blog/2020/post-12", "/blog/2021/post-21"):
        add(url, '<a href="/blog/2017/lost">our first kiln</a>')
    add("/blog/2019/post-5", '<img src="/img/kiln.png" alt="the kiln">')
    add("/blog/2020/post-10", f'<a href="{elsewhere}/fine">f</a><a href="{elsewhere}/gone">g</a>')
    pages["/account"] = Answer(status=301, headers={"location": "/account/"})
    pages["/account/"] = Answer(status=301, headers={"location": "/account"})
    add("/about", '<a href="/account">Your account</a>')
    pages["/store"] = Answer(status=301, headers={"location": "/shop"})
    pages["/shop"] = Answer(status=301, headers={"location": "/shop/"})
    pages["/manuals/care"] = Answer(status=301, headers={"location": "/manuals/cleaning"})
    add("/shop/mugs/1", '<a href="/manuals/care">Care</a>')
    add("/manuals/packing", '<a href="/manuals/setup#part-9">Labels</a>')
    pages["/sale/spring"] = _page("Spring sale", _prose("spring"))
    pages["/thanks"] = _page(
        "Thanks", _prose("thanks"), head='<meta name="robots" content="noindex">'
    )
    add("/shop/", '<a href="/thanks">Newsletter</a>')

    def head(url: str, html: str) -> None:
        pages[url].body = pages[url].body.replace("</head>", f"{html}</head>")

    head("/shop/vases/3", '<link rel="canonical" href="/shop/vases/three">')
    pages["/shop/bowls/7"].body = pages["/shop/bowls/7"].body.replace("Bowl no. 7", "Bowl no. 4")
    pages["/blog/2020/post-13"].body = pages["/blog/2020/post-9"].body.replace("Post 9", "Post 13")
    without = pages["/shop/plates/6"]
    without.body = without.body.replace("<title>Plate no. 6</title>", "")
    plain = pages["/blog/2021/post-20"]
    plain.body = plain.body.replace('name="description"', 'name="summary"')
    pages["/shop/lamps/2"].body = pages["/shop/lamps/2"].body.replace("h1", "h3")
    add("/shop/lamps/5", '<img src="/photo.jpg"><img src="/photo.jpg">')
    for n in range(1, 7):
        further = [(f"/archive/{n + 1}", "further back")] if n < 6 else []
        pages[f"/archive/{n}"] = _page(f"Archive, box {n}", _prose(f"a{n}") + _list(further))
    add("/terms", '<a href="/archive/1">Archive</a>')
    pages["/manuals/firing"].delay = 0.7
    add("/about", '<a href="/admin/orders">Orders</a> <a href="/admin/help">Help</a>')
    pages["/admin/help"] = _page("Help", _prose("help"))
    add("/about", '<a href="/calendar?month=1">Calendar</a>')


Handler = Callable[[str, str], Awaitable[Answer]]


def _calendar(query: str) -> Answer:
    month = int(query.partition("=")[2] or 1)
    links = _list([(f"/calendar?month={month + 1}", "next month")])
    head = '<link rel="canonical" href="/calendar?month=1">'
    return _page(f"Month {month}", _prose(f"month {month}") + links, head=head)


class Shop:
    """Answers like a small server: with more than `capacity` visitors at once it says 429."""

    def __init__(self, pages: Pages, *, capacity: int = 10, delay: float = 0.04) -> None:
        self.pages = pages
        self.capacity = capacity
        self.delay = delay
        self.active = 0
        self.refused = 0

    async def __call__(self, _method: str, target: str) -> Answer:
        if self.active >= self.capacity:
            self.refused += 1
            return Answer("slow down", 429, "text/plain", {"retry-after": "0"})
        self.active += 1
        try:
            parts = urlsplit(target)
            if parts.path == "/calendar":
                answer = _calendar(parts.query)
            else:
                answer = self.pages.get(target) or _page("Not found", "<p>No such page.</p>")
                if target not in self.pages:
                    answer.status = 404
            await asyncio.sleep(self.delay + answer.delay)
            return answer
        finally:
            self.active -= 1


@asynccontextmanager
async def serve(handler: Handler) -> AsyncIterator[str]:
    """A tiny HTTP server on a free port; gives its address."""

    async def talk(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while line := await reader.readline():
                method, target, _ = line.decode("latin-1").split(" ", 2)
                while (await reader.readline()).strip():
                    pass
                answer = await handler(method, target)
                origin = "http://{}:{}".format(*writer.get_extra_info("sockname")[:2])
                body = answer.body.replace("{origin}", origin).encode()
                headers = {
                    "content-type": answer.type,
                    "content-length": str(len(body)),
                    **answer.headers,
                }
                lines = [f"HTTP/1.1 {answer.status} {_REASONS.get(answer.status, 'Error')}"]
                lines += [f"{name}: {value}" for name, value in headers.items()]
                writer.write("\r\n".join([*lines, "", ""]).encode())
                if method != "HEAD":
                    writer.write(body)
                await writer.drain()
        except (ConnectionError, ValueError, asyncio.CancelledError):
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(talk, "127.0.0.1", 0)
    try:
        yield "http://{}:{}".format(*server.sockets[0].getsockname()[:2])
    finally:
        server.close()


async def other_site(_method: str, target: str) -> Answer:
    return _page("Fine", "ok") if target == "/fine" else Answer("gone", 404)
