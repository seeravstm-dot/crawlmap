from __future__ import annotations

import pytest

from crawlmap.robots import Robots


def allows(text: str, path: str, agent: str = "crawlmap/0.1") -> bool:
    return Robots(text, agent).allows(f"https://a.example{path}")


# The table of section 5.2 of RFC 9309 and of the documentation of Google.
@pytest.mark.parametrize(
    ("rules", "path", "allowed"),
    [
        ("Allow: /p\nDisallow: /", "/page", True),
        ("Allow: /folder\nDisallow: /folder", "/folder/page", True),
        ("Allow: /page\nDisallow: /*.htm", "/page.htm", False),
        ("Allow: /page\nDisallow: /*.ph", "/page.php5", True),
        ("Allow: /$\nDisallow: /", "/", True),
        ("Allow: /$\nDisallow: /", "/page.htm", False),
        ("Disallow: /fish*", "/fishheads/yummy.html", False),
        ("Disallow: /fish/", "/fish", True),
        ("Disallow: /*.php$", "/folder/filename.php", False),
        ("Disallow: /*.php$", "/filename.php?parameters", True),
        ("Disallow: /fish*.php", "/fishheads/catfish.php?id=2", False),
        ("Disallow: /*?sort=", "/list?a=1&sort=x", True),
        ("Disallow: /*sort=", "/list?a=1&sort=x", False),
        ("Disallow:", "/anything", True),
        ("Disallow: /", "/robots.txt", True),
        ("Disallow: /caf%C3%A9", "/caf\u00e9/menu", False),
        ("Disallow: /%7Ejoe", "/~joe/x", False),
    ],
)
def test_the_longest_rule_wins(rules: str, path: str, allowed: bool) -> None:
    assert allows(f"User-agent: *\n{rules}", path) is allowed


def test_a_group_of_its_own_replaces_the_general_one() -> None:
    text = "User-agent: *\nDisallow: /\n\nUser-agent: CrawlMap\nDisallow: /private\n"
    assert allows(text, "/x")
    assert not allows(text, "/private")
    assert not allows(text, "/x", agent="other")


def test_several_names_may_share_a_group() -> None:
    text = "User-agent: one\nUser-agent: crawlmap\nDisallow: /x\nUser-agent: two\nDisallow: /y"
    assert not allows(text, "/x")
    assert allows(text, "/y")


def test_groups_with_the_same_name_are_one() -> None:
    text = "User-agent: *\nDisallow: /a\nUser-agent: b\nDisallow: /c\nUser-agent: *\nDisallow: /d"
    assert not allows(text, "/a")
    assert not allows(text, "/d")
    assert allows(text, "/c")


def test_the_rest_of_the_file() -> None:
    robots = Robots(
        "\ufeffSitemap: https://a.example/s.xml\nDisallow: /early\nUser-Agent : * # all\n"
        "crawl-delay: 1.5\nnonsense\nDisallow : /late # why\n"
    )
    assert robots.sitemaps == ["https://a.example/s.xml"]
    assert robots.delay == 1.5
    assert robots.allows("https://a.example/early")
    assert not robots.allows("https://a.example/late")


def test_an_empty_file_allows_everything() -> None:
    assert allows("", "/x")
