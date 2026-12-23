"""Visit a site once, at the speed the site allows."""

from __future__ import annotations

import asyncio
import json
import re
import secrets
from collections import Counter, defaultdict
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from time import perf_counter
from typing import Self, TextIO
from urllib.parse import urlsplit

import httpx
import structlog
from pydantic import ValidationError

from crawlmap import parse, sitemap
from crawlmap.errors import CrawlmapError
from crawlmap.model import Kind, Page, Site, Speed
from crawlmap.pace import Pace
from crawlmap.robots import Robots
from crawlmap.settings import Settings
from crawlmap.urls import host_of, normalise, origin_of, runs_in_circles

log = structlog.get_logger()
_ATTEMPTS = 4
_BUSY = {429, 503}
_LONGEST_WAIT = 120.0
_LARGEST_PAGE = 10_000_000
_VARIANTS = 100
_SUSPICIOUS = 10
_SITEMAPS = 50
_EXTERNAL_WORKERS = 8
_HOPS = 10


def retry_after(value: str) -> float:
    """Seconds, or a date."""
    if value.strip().isdecimal():
        return min(float(value), _LONGEST_WAIT)
    with suppress(ValueError, TypeError):
        wait = (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()
        return min(max(wait, 0.0), _LONGEST_WAIT)
    return 0.0


def _charset(content: bytes) -> str:
    found = re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", content[:4096], re.I)
    return found[1].decode("ascii") if found else "utf-8"


class State:
    """Every visited page on a line of its own, so an interrupted crawl can go on."""

    def __init__(self, path: Path | None, start: str) -> None:
        self.pages: list[Page] = []
        self._file: TextIO | None = None
        if path is None:
            return
        if path.exists():
            self._load(path, start)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Written anew: the last line may have been cut off.
        self._file = path.open("w", encoding="utf-8", newline="\n")
        self._file.write(json.dumps({"start": start}) + "\n")
        for page in self.pages:
            self.add(page)

    def _load(self, path: Path, start: str) -> None:
        first, *rest = path.read_text(encoding="utf-8").splitlines() or ["{}"]
        with suppress(ValueError):
            if json.loads(first).get("start") == start:
                for line in rest:
                    with suppress(ValidationError):
                        self.pages.append(Page.model_validate_json(line))
                return
        raise CrawlmapError(f"{path} belongs to another crawl; delete it or choose another file")

    def add(self, page: Page) -> None:
        if self._file is not None:
            self._file.write(page.model_dump_json(exclude_defaults=True) + "\n")
            self._file.flush()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        if self._file is not None:
            self._file.close()


class Crawler:
    def __init__(
        self,
        start: str,
        settings: Settings,
        *,
        state: Path | None = None,
        on_page: Callable[[Page, Pace], None] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        found = normalise(start if "://" in start else f"https://{start}")
        if found is None:
            raise CrawlmapError(f"not a web address: {start}")
        self.settings = settings
        self.site = Site(start=found[0])
        self.robots = Robots()
        self.host = host_of(found[0])
        self._on_page = on_page
        self._state_path = state
        self._transport = transport
        self._seen: set[str] = set()
        self._planned = 0
        self._variants: Counter[str] = Counter()
        self._endless: dict[str, None] = {}
        self._inside: asyncio.Queue[tuple[str, int, bool]] = asyncio.Queue()
        self._outside: asyncio.Queue[str] = asyncio.Queue()
        self._outside_hosts: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    @property
    def planned(self) -> int:
        """Addresses known so far, visited or not."""
        return len(self._seen)

    async def run(self) -> Site:
        settings, began = self.settings, perf_counter()
        self.pace = Pace(settings.concurrency)
        limits = httpx.Limits(max_connections=settings.concurrency + _EXTERNAL_WORKERS)
        with State(self._state_path, self.site.start) as self._state:
            async with httpx.AsyncClient(
                headers={"user-agent": settings.user_agent, "accept": "text/html,*/*;q=0.8"},
                timeout=settings.timeout,
                limits=limits,
                http2=self._transport is None,
                default_encoding=_charset,
                transport=self._transport,
            ) as self._client:
                await self._prepare()
                known = {page.url: page for page in self._state.pages}
                if known:
                    log.info("going on with an earlier crawl", pages=len(known))
                self._known = known
                async with asyncio.TaskGroup() as group:
                    workers = [
                        group.create_task(self._work_inside()) for _ in range(settings.concurrency)
                    ]
                    workers += [
                        group.create_task(self._work_outside()) for _ in range(_EXTERNAL_WORKERS)
                    ]
                    self._plan(self.site.start, 0)
                    await self._inside.join()
                    # What only the sitemap knows comes last: these pages have no way in.
                    for url in self.site.sitemap:
                        self._plan(url, 0)
                    await self._inside.join()
                    await self._outside.join()
                    for worker in workers:
                        worker.cancel()
        site = self.site
        site.endless = list(self._endless)
        site.seconds = round(perf_counter() - began, 2)
        site.speed = [Speed(at=m.at, window=m.window, signal=m.signal) for m in self.pace.history]
        return site

    async def _prepare(self) -> None:
        """Where does the site live, what does it allow, what does it list?"""
        url = self.site.start
        for _ in range(_HOPS):
            page, _ = await self._ask("GET", url)
            if page.status is None:
                raise CrawlmapError(f"cannot open {url}: {page.error}")
            if not page.location:
                break
            url = page.location
        if host_of(url) != self.host:
            # `a.example` that sends everybody to `www.a.example` lives there.
            self.site.start, self.host = url, host_of(url)
        origin = origin_of(url)

        answer, content = await self._ask("GET", f"{origin}/robots.txt", keep=True)
        if answer.status is None or answer.status >= 500:
            raise CrawlmapError(
                f"{origin}/robots.txt answers {answer.status or answer.error}, "
                "so nobody knows what is allowed; try again later"
            )
        if answer.ok:
            self.robots = Robots(
                content.decode("utf-8", errors="replace"), self.settings.user_agent
            )
        self.pace.delay = self.robots.delay or 0.0
        await self._read_sitemaps(self.robots.sitemaps or [f"{origin}/sitemap.xml"])

        probe = f"{origin}/{secrets.token_hex(12)}"
        missing, content = await self._ask("GET", probe, keep=True)
        self.site.missing_status = missing.status
        if missing.ok:
            parse.read(missing, content.decode(errors="replace"))
            self.site.missing_print = missing.print

    async def _read_sitemaps(self, urls: list[str]) -> None:
        queue, done = list(urls), set[str]()
        listed: dict[str, None] = {}
        while queue and len(done) < _SITEMAPS:
            url = queue.pop(0)
            if url in done:
                continue
            done.add(url)
            page, content = await self._ask("GET", url, keep=True)
            for _ in range(_HOPS):
                if not page.location:
                    break
                page, content = await self._ask("GET", page.location, keep=True)
            if not page.ok or page.type == "text/html":
                continue
            pages, further = sitemap.read(content)
            queue += further
            for address in pages:
                found = normalise(address, url)
                if found and host_of(found[0]) == self.host:
                    listed[found[0]] = None
        self.site.sitemap = list(listed)

    def _plan(self, url: str, depth: int, *, asset: bool = False) -> None:
        """Queue an address, once."""
        if url in self._seen:
            return
        if host_of(url) != self.host:
            self._seen.add(url)
            if self.settings.external:
                self._outside.put_nowait(url)
            return
        parts = urlsplit(url)
        if depth > self.settings.max_depth:
            if self._variants[parts.path] >= _SUSPICIOUS:
                self._endless[parts.path] = None
            else:
                self.site.complete = False
            return
        if parts.query and not asset:
            self._variants[parts.path] += 1
            if self._variants[parts.path] > _VARIANTS:
                self._endless[parts.path] = None
                return
        if runs_in_circles(url):
            self._endless[parts.path[:120]] = None
            return
        if not asset:
            if self._planned >= self.settings.max_pages:
                self.site.complete = False
                return
            self._planned += 1
        self._seen.add(url)
        self._inside.put_nowait((url, depth, asset))

    async def _work_inside(self) -> None:
        while True:
            url, depth, asset = await self._inside.get()
            try:
                page = self._known.get(url) or await self._visit(url, asset=asset)
                self._keep(page, fresh=url not in self._known)
                if page.location:
                    self._plan(page.location, depth)
                if page.canonical:
                    self._plan(page.canonical, depth)
                for link in page.links:
                    self._plan(link.url, depth + 1, asset=link.asset)
            finally:
                self._inside.task_done()

    async def _visit(self, url: str, *, asset: bool) -> Page:
        if not self.robots.allows(url):
            return Page(url=url, kind=Kind.blocked)
        page, _ = await self._ask("HEAD" if asset else "GET", url)
        if asset and page.status in (403, 405, 501):
            page, _ = await self._ask("GET", url)
        return page

    async def _work_outside(self) -> None:
        while True:
            url = await self._outside.get()
            try:
                page = self._known.get(url)
                if page is None:
                    # One request at a time to a site that did not ask to be checked.
                    async with self._outside_hosts[host_of(url)]:
                        page = await self._glance(url)
                self._keep(page, fresh=url not in self._known)
            finally:
                self._outside.task_done()

    async def _glance(self, url: str) -> Page:
        page = Page(url=url, kind=Kind.external)
        began = perf_counter()
        for method in ("HEAD", "GET"):
            try:
                request = self._client.stream(method, url, follow_redirects=True)
                async with request as response:
                    page.status, page.error = response.status_code, ""
            except (httpx.HTTPError, httpx.InvalidURL) as error:
                page.status, page.error = None, _name(error)
            if page.ok:
                break
        page.ms = round((perf_counter() - began) * 1000)
        self.site.requests += 1
        return page

    def _keep(self, page: Page, *, fresh: bool) -> None:
        self.site.pages[page.url] = page
        if fresh:
            self._state.add(page)
        if self._on_page is not None:
            self._on_page(page, self.pace)

    async def _ask(self, method: str, url: str, *, keep: bool = False) -> tuple[Page, bytes]:
        """One address inside the site, with as many attempts as it takes."""
        for attempt in range(1, _ATTEMPTS + 1):
            page = Page(url=url, kind=Kind.file)
            content, wait = b"", 0.0
            ticket = await self.pace.enter()
            self.site.requests += 1
            busy = False
            try:
                async with self._client.stream(method, url) as response:
                    content = await self._receive(page, response, keep=keep)
                    busy = response.status_code in _BUSY
                    wait = retry_after(response.headers.get("retry-after", ""))
            except httpx.TimeoutException as error:
                page.error, busy = _name(error), True
            except (httpx.HTTPError, httpx.InvalidURL) as error:
                page.error = _name(error)
            finally:
                now = asyncio.get_running_loop().time()
                page.ms = round((now - ticket.start) * 1000)
                await self.pace.leave(ticket, overload=busy, retry_after=wait)
            if not busy and not page.error:
                break
            if attempt < _ATTEMPTS and not wait:
                await asyncio.sleep(0.25 * 2**attempt)
        return page, content

    async def _receive(self, page: Page, response: httpx.Response, *, keep: bool) -> bytes:
        page.status = response.status_code
        page.type = response.headers.get("content-type", "").partition(";")[0].strip().lower()
        length = response.headers.get("content-length", "")
        page.size = int(length) if length.isdecimal() else 0
        page.noindex = parse.is_noindex(response.headers.get("x-robots-tag", ""))
        if response.is_redirect and (to := normalise(response.headers["location"], page.url)):
            page.location = to[0]
            return b""
        html = page.type in ("text/html", "application/xhtml+xml")
        if html:
            page.kind = Kind.page
        if response.request.method == "HEAD" or not (html or keep):
            return b""
        chunks, size = [], 0
        async for chunk in response.aiter_bytes():
            chunks.append(chunk)
            size += len(chunk)
            if size > _LARGEST_PAGE:
                break
        content = b"".join(chunks)
        page.size = size
        if html and page.ok and not keep:
            encoding = response.charset_encoding or _charset(content)
            with suppress(LookupError):
                parse.read(page, content.decode(encoding, errors="replace"))
        return content


def _name(error: Exception) -> str:
    """`ConnectError` with an empty message helps nobody."""
    text = re.sub(r"^\[.*?\]\s*", "", str(error)).strip()
    return f"{type(error).__name__}: {text}" if text else type(error).__name__
