from __future__ import annotations

import pytest

from crawlmap.urls import normalise, runs_in_circles, section_of

BASE = "https://a.example/shop/mugs/"


@pytest.mark.parametrize(
    ("written", "address"),
    [
        ("blue", "https://a.example/shop/mugs/blue"),
        ("../bowls/./1", "https://a.example/shop/bowls/1"),
        ("/../../x", "https://a.example/x"),
        ("//b.example", "https://b.example/"),
        ("HTTPS://A.Example:443/X", "https://a.example/X"),
        ("http://a.example:8080", "http://a.example:8080/"),
        ("/%7Euser/%63afe", "https://a.example/~user/cafe"),
        ("/a%2Fb/c%2fd", "https://a.example/a%2Fb/c%2Fd"),
        ("/caf\u00e9?q=\u00e9", "https://a.example/caf%C3%A9?q=%C3%A9"),
        ("/s?q=a%26b&x=1", "https://a.example/s?q=a%26b&x=1"),
        ("  /trim\n", "https://a.example/trim"),
        ("https://b\u00fccher.example/", "https://xn--bcher-kva.example/"),
        ("/a/b/..", "https://a.example/a/"),
        ("?page=2", "https://a.example/shop/mugs/?page=2"),
        ("http://[::1]:8000/x", "http://[::1]:8000/x"),
    ],
)
def test_every_address_has_one_spelling(written: str, address: str) -> None:
    found = normalise(written, BASE)
    assert found is not None
    assert found[0] == address
    # Doing it twice changes nothing.
    assert normalise(found[0]) == (address, "")


@pytest.mark.parametrize(
    "written",
    ["mailto:a@b.example", "javascript:void(0)", "tel:+1", "http://", "http://a:x/", "data:,"],
)
def test_other_things_are_not_pages(written: str) -> None:
    assert normalise(written, BASE) is None


def test_the_fragment_is_kept_apart() -> None:
    assert normalise("#caf%C3%A9", BASE) == (BASE, "caf\u00e9")


def test_sections() -> None:
    assert section_of("https://a.example/blog/2024/post") == "blog"
    assert section_of("https://a.example/blog/") == "/"
    assert section_of("https://a.example/") == "/"


def test_circles() -> None:
    assert runs_in_circles("https://a.example/en/shop/en/shop/en/shop/en/shop/")
    assert not runs_in_circles("https://a.example/2024/01/01/01")
