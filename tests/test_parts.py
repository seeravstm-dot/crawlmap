from __future__ import annotations

import gzip
import random

from crawlmap import sitemap
from crawlmap.model import Kind, Page
from crawlmap.parse import read
from crawlmap.simhash import CLOSE, clusters, distance, simhash

NS = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'


def parsed(html: str, url: str = "https://a.example/x/") -> Page:
    page = Page(url=url, kind=Kind.page)
    read(page, html)
    return page


def test_a_page_is_read_completely() -> None:
    page = parsed("""
        <html><head><title> Blue  Mug </title><meta name="Description" content="A mug">
        <link rel="canonical" href="/mug"><link rel=stylesheet href="s.css">
        <meta name=robots content="NOINDEX, follow"></head>
        <body><nav>menu menu menu</nav><h1>Mug</h1><p id=size>Ten cm</p>
        <a href="two#part" rel="nofollow">Two</a><a href="mailto:x">mail</a><a>none</a>
        <img src=1.png><img src=2.png alt=""><a name=old></a><script>var x</script></body></html>
    """)
    assert (page.title, page.description, page.headings) == ("Blue Mug", "A mug", ["Mug"])
    assert page.canonical == "https://a.example/mug"
    assert page.noindex
    assert page.images_without_alt == 1
    assert page.anchors == ["size", "old"]
    assert [(link.url, link.asset) for link in page.links] == [
        ("https://a.example/x/s.css", True),
        ("https://a.example/x/two", False),
        ("https://a.example/x/1.png", True),
        ("https://a.example/x/2.png", True),
    ]
    assert page.links[1].fragment == "part"
    assert page.links[1].nofollow
    assert page.words == 6


def test_the_base_element_moves_relative_links() -> None:
    page = parsed('<base href="https://b.example/root/"><a href="x">x</a>')
    assert page.links[0].url == "https://b.example/root/x"


def test_menus_do_not_count_as_text() -> None:
    menu = "<ul>" + "".join(f"<li><a href=/{n}>category {n}</a></li>" for n in range(30)) + "</ul>"
    assert parsed(f"<body>{menu}<p>One two three</p></body>").words == 3


def test_rubbish_is_not_an_error() -> None:
    assert parsed("").links == []
    assert parsed("<!-- -->").title == ""


def test_sitemaps_in_every_form() -> None:
    plain = f"<urlset {NS}><url><loc> https://a.example/1 </loc></url></urlset>".encode()
    assert sitemap.read(plain) == (["https://a.example/1"], [])
    assert sitemap.read(gzip.compress(plain)) == (["https://a.example/1"], [])
    index = f"<sitemapindex {NS}><sitemap><loc>https://a.example/s</loc></sitemap></sitemapindex>"
    assert sitemap.read(index.encode()) == ([], ["https://a.example/s"])
    assert sitemap.read(b"https://a.example/1\nhttps://a.example/2\n")[0] == [
        "https://a.example/1",
        "https://a.example/2",
    ]
    assert sitemap.read(b"") == ([], [])
    assert sitemap.read(b"\x1f\x8bbroken") == ([], [])


def test_an_image_in_a_sitemap_is_not_a_page() -> None:
    text = (
        f'<urlset {NS} xmlns:i="http://www.google.com/schemas/sitemap-image/1.1"><url>'
        "<loc>https://a.example/1</loc><i:image><i:loc>https://a.example/1.png</i:loc></i:image>"
        "</url></urlset>"
    )
    assert sitemap.read(text.encode()) == (["https://a.example/1"], [])


def words(seed: int, count: int = 200) -> list[str]:
    rng = random.Random(seed)
    return [f"w{rng.randrange(900)}" for _ in range(count)]


def test_one_changed_word_keeps_texts_close() -> None:
    for seed in range(30):
        text = words(seed)
        other = [*text[:100], "changed", *text[101:]]
        assert distance(simhash(" ".join(text)), simhash(" ".join(other))) <= CLOSE


def test_unrelated_texts_are_far_apart() -> None:
    prints = [simhash(" ".join(words(seed))) for seed in range(100, 160)]
    assert min(distance(a, b) for i, a in enumerate(prints) for b in prints[i + 1 :]) > 2 * CLOSE


def test_clusters_find_every_close_pair() -> None:
    rng = random.Random(1)
    prints = {f"p{n}": rng.getrandbits(64) for n in range(200)}
    flipped = prints["p7"]
    for bit in rng.sample(range(64), CLOSE):
        flipped ^= 1 << bit
    prints["twin"] = flipped
    assert sorted(map(sorted, clusters(prints))) == [["p7", "twin"]]


def test_repeated_phrases_do_not_make_pages_alike() -> None:
    def shelf(seed: int) -> str:
        return " ".join(f"{word} in stock add to basket" for word in words(seed, 20))

    assert distance(simhash(shelf(1)), simhash(shelf(2))) > CLOSE
