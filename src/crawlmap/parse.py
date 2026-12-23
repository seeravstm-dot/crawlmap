"""Read the parts of a page a visitor or a search engine relies on."""

from __future__ import annotations

import re

import lxml.html
from lxml import etree
from lxml.html import HtmlElement

from crawlmap.model import Link, Page
from crawlmap.simhash import simhash
from crawlmap.urls import normalise

# Repeated on every page, so it says nothing about this one.
_FRAME = ("script", "style", "noscript", "template", "nav", "header", "footer", "aside")
_ASSETS = {"img": "src", "script": "src", "source": "src", "iframe": "src", "video": "src"}


def squash(text: str) -> str:
    return " ".join(text.split())


def _text(element: HtmlElement | None) -> str:
    return squash(str(element.text_content())) if element is not None else ""


def _meta(root: HtmlElement, name: str) -> str:
    for element in root.iter("meta"):
        if (element.get("name") or "").strip().lower() == name:
            return squash(element.get("content") or "")
    return ""


def is_noindex(value: str) -> bool:
    return bool(re.search(r"\b(?:noindex|none)\b", value.lower()))


def read(page: Page, html: str) -> None:
    """Fill in everything the HTML says about the page."""
    try:
        root: HtmlElement = lxml.html.document_fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", html))
    except (etree.ParserError, ValueError):
        return
    head = root.find("head")
    base = page.url
    if (tag := root.find(".//base[@href]")) is not None:
        found = normalise(tag.get("href") or "", page.url)
        base = found[0] if found else base

    page.title = _text(head.find("title") if head is not None else None)
    page.description = _meta(root, "description")
    page.headings = [_text(h) for h in root.iter("h1")]
    page.noindex = page.noindex or is_noindex(_meta(root, "robots"))
    page_nofollow = "nofollow" in _meta(root, "robots").lower()

    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        if name := element.get("id") or (element.get("name") if element.tag == "a" else None):
            page.anchors.append(name)
        if element.tag == "a":
            rel = (element.get("rel") or "").lower().split()
            _add(
                page, base, element.get("href"), _text(element), "nofollow" in rel or page_nofollow
            )
        elif element.tag == "link":
            _read_link(page, base, element)
        elif element.tag in _ASSETS:
            _add(
                page, base, element.get(_ASSETS[element.tag]), element.get("alt") or "", asset=True
            )
            if element.tag == "img" and element.get("alt") is None:
                page.images_without_alt += 1

    for name in _FRAME:
        for element in list(root.iter(name)):
            element.drop_tree()
    for element in [*root.iter("ul"), *root.iter("ol")]:
        if element.getparent() is not None and _is_menu(element):
            element.drop_tree()
    # Spaces between elements: `<h1>Mug</h1><p>Ten` is two words.
    body = root.find("body")
    text = squash(" ".join(map(str, body.itertext()))) if body is not None else ""
    page.words = len(text.split())
    page.print = f"{simhash(text):016x}" if text else ""


def _is_menu(element: HtmlElement) -> bool:
    """A list of nothing but links, such as the categories next to every page."""
    text = len(_text(element))
    linked = sum(len(_text(link)) for link in element.iter("a"))
    return text > 0 and linked > 0.9 * text


def _read_link(page: Page, base: str, element: HtmlElement) -> None:
    rel = (element.get("rel") or "").lower().split()
    if "canonical" in rel:
        found = normalise(element.get("href") or "", base)
        page.canonical = found[0] if found else ""
    elif {"stylesheet", "icon"} & set(rel):
        _add(page, base, element.get("href"), asset=True)


def _add(
    page: Page, base: str, href: str | None, text: str = "", nofollow: bool = False, *,
    asset: bool = False,
) -> None:  # fmt: skip
    if not href or not href.strip():
        return
    found = normalise(href, base)
    if found is not None:
        url, fragment = found
        page.links.append(
            Link(url=url, text=text[:80], fragment=fragment, nofollow=nofollow, asset=asset)
        )
