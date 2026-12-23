"""What is known about a site after a crawl. This is also the JSON format."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


class Kind(StrEnum):
    page = "page"
    file = "file"
    external = "external"
    blocked = "blocked"
    """Forbidden by robots.txt, so nobody looked."""


class Link(BaseModel):
    url: str
    text: str = ""
    fragment: str = ""
    nofollow: bool = False
    asset: bool = False
    """An image, script or style sheet instead of a link."""


class Page(BaseModel):
    url: str
    kind: Kind
    status: int | None = None
    error: str = ""
    depth: int | None = Field(default=None, description="Clicks from the start; None if unlinked")
    ms: int = 0
    size: int = 0
    type: str = ""
    location: str = ""
    title: str = ""
    description: str = ""
    headings: list[str] = []
    canonical: str = ""
    noindex: bool = False
    words: int = 0
    print: str = Field(default="", description="Fingerprint of the main text")
    anchors: list[str] = []
    links: list[Link] = []
    images_without_alt: int = 0

    @property
    def ok(self) -> bool:
        return self.status is not None and 200 <= self.status < 300

    @property
    def redirects(self) -> bool:
        return bool(self.location)

    @property
    def broken(self) -> bool:
        return self.kind is not Kind.blocked and (self.status is None or self.status >= 400)


class Speed(BaseModel):
    at: float
    window: float
    signal: str


class Site(BaseModel):
    version: Literal[1] = 1
    start: str
    pages: dict[str, Page] = {}
    sitemap: list[str] = []
    missing_status: int | None = Field(
        default=None, description="Status of an address that cannot exist"
    )
    missing_print: str = ""
    endless: list[str] = Field(default=[], description="Paths with endless addresses")
    speed: list[Speed] = []
    seconds: float = 0
    requests: int = 0
    complete: bool = True
