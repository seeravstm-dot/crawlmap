"""Addresses out of sitemaps, plain or zipped, including indexes of sitemaps."""

from __future__ import annotations

import gzip
import zlib

from lxml import etree

_LARGEST = 60_000_000


def unzip(content: bytes) -> bytes:
    if not content.startswith(b"\x1f\x8b"):
        return content
    # A few kilobytes may unpack into gigabytes, so the output is capped.
    return zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(content, _LARGEST)


def read(content: bytes) -> tuple[list[str], list[str]]:
    """(pages, further sitemaps)."""
    try:
        content = unzip(content)
    except (zlib.error, gzip.BadGzipFile):
        return [], []
    parser = etree.XMLParser(recover=True, resolve_entities=False, no_network=True, huge_tree=False)
    root = etree.fromstring(content, parser) if content.strip() else None
    if root is None:
        # The simplest sitemap is a text file with one address per line.
        lines = content.decode("utf-8", errors="replace").split()
        return [line for line in lines if line.startswith(("http://", "https://"))], []
    found: dict[str, list[str]] = {"url": [], "sitemap": []}
    for place in root.iter("{*}loc"):
        above = place.getparent()
        address = (place.text or "").strip()
        if above is not None and address:
            found.setdefault(etree.QName(above).localname, []).append(address)
    return found["url"], found["sitemap"]
