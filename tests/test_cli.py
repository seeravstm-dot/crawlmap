from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from crawlmap import demo
from crawlmap.cli import main
from crawlmap.graph import Graph
from crawlmap.model import Kind, Link, Page, Site
from crawlmap.report import render
from crawlmap.rules import RULES, audit
from crawlmap.settings import Settings


def call(monkeypatch: pytest.MonkeyPatch, *arguments: str) -> int:
    monkeypatch.setattr(sys, "argv", ["crawlmap", *arguments])
    try:
        main()
    except SystemExit as stop:
        return int(stop.code or 0)
    return 0


def test_the_demo_finds_every_planted_flaw(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert call(monkeypatch, "demo", "-o", "map.html") == 0
    assert "planted flaws found: 20 of 20" in capsys.readouterr().out
    page = Path("map.html").read_text(encoding="utf-8")
    data = json.loads(re.findall(r'id="data">(.*?)</script>', page, re.S)[0])
    assert len(data["nodes"]) > 140
    # Every page but the start hangs on the tree once, unless there is no way in.
    children = [child for _, child in data["tree"]]
    assert len(children) == len(set(children))
    assert "__" not in page.partition("<script")[0].replace("__proto__", "")


def test_every_rule_but_the_ones_that_need_https_is_in_the_demo() -> None:
    assert set(RULES) - set(demo.PLANTED) == {"soft-404", "mixed-content", "large-page"}


def site_with(*broken: str) -> Site:
    start = "https://a.example/"
    pages = {
        start: Page(url=start, kind=Kind.page, status=200, title="</script><b>", headings=["h"])
    }
    for path in broken:
        pages[start + path] = Page(url=start + path, kind=Kind.page, status=404)
        pages[start].links.append(Link(url=start + path))
    return Site(start=start, pages=pages)


def write(name: str, site: Site) -> None:
    findings = audit(Graph.build(site), Settings())
    whole = site.model_dump(mode="json") | {
        "findings": [f.model_dump(mode="json") for f in findings]
    }
    Path(name).write_text(json.dumps(whole), encoding="utf-8")


def test_two_crawls_are_compared(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write("old.json", site_with("a", "b"))
    write("new.json", site_with("b", "c"))
    assert call(monkeypatch, "diff", "old.json", "new.json") == 0
    text = capsys.readouterr().out
    assert re.search(r"new: 1\s+broken-link\s+/c", text)
    assert re.search(r"fixed: 1\s+broken-link\s+/a", text)
    assert call(monkeypatch, "diff", "old.json", "new.json", "--fail-on", "warning") == 1
    assert call(monkeypatch, "diff", "old.json", "old.json", "--fail-on", "notice") == 0


def test_a_title_cannot_break_out_of_the_report() -> None:
    site = site_with("a")
    graph = Graph.build(site)
    page = render(graph, audit(graph, Settings()))
    assert "</script><b>" not in page
    assert page.count("</script>") == 2


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["crawl", "ftp://a.example"], "not a web address"),
        (["diff", "none.json", "none.json"], "cannot read none.json"),
        (["diff", "bad.json", "bad.json"], "is not a crawl"),
    ],
)
def test_mistakes_exit_with_2(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
    message: str,
) -> None:
    Path("bad.json").write_text("[]", encoding="utf-8")
    assert call(monkeypatch, *arguments) == 2
    assert message in capsys.readouterr().err


def test_a_bad_setting_is_named(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CRAWLMAP_CONCURRENCY", "0")
    assert call(monkeypatch, "rules") == 2
    assert "CRAWLMAP_CONCURRENCY" in capsys.readouterr().err


def test_rules_are_listed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert call(monkeypatch, "rules") == 0
    text = capsys.readouterr().out
    assert all(name in text for name in RULES)
