"""Command line."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, NoReturn

import typer
from pydantic import ValidationError
from rich import box
from rich.console import Console
from rich.markup import escape
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TextColumn, TimeElapsedColumn
from rich.table import Table
from rich.text import Text

from crawlmap import __version__, demo, logs, report
from crawlmap.crawl import Crawler
from crawlmap.diff import compare
from crawlmap.errors import CrawlmapError
from crawlmap.graph import Graph
from crawlmap.model import Page, Site
from crawlmap.pace import Pace
from crawlmap.rules import RULES, Finding, Severity, audit
from crawlmap.settings import Settings

app = typer.Typer(
    name="crawlmap",
    help="A polite site crawler that finds what is broken and draws the site.",
    add_completion=False,
    no_args_is_help=True,
    pretty_exceptions_enable=False,
)
_COLOURS = {Severity.error: "red", Severity.warning: "yellow", Severity.notice: "dim"}

ReportFile = Annotated[Path | None, typer.Option("--output", "-o", help="Write the map as HTML")]


def _console(*, stderr: bool = False) -> Console:
    return Console(stderr=stderr, highlight=False)


async def _crawl(start: str, settings: Settings, state: Path | None) -> Site:
    progress = Progress(
        TextColumn("{task.fields[now]}"),
        BarColumn(),
        MofNCompleteColumn(),
        TextColumn("{task.fields[speed]} at once"),
        TimeElapsedColumn(),
        console=_console(stderr=True),
        transient=True,
    )
    with progress:
        task = progress.add_task("", total=None, now="starting", speed=0)

        def show(page: Page, pace: Pace) -> None:
            done = len(crawler.site.pages)
            now = escape(page.url[-60:])
            progress.update(
                task, completed=done, total=max(done, crawler.planned), now=now,
                speed=int(pace.window),
            )  # fmt: skip

        crawler = Crawler(start, settings, state=state, on_page=show)
        return await crawler.run()


def _summary(console: Console, site: Site, findings: Sequence[Finding]) -> None:
    pages = sum(page.kind == "page" and page.ok for page in site.pages.values())
    text = f"{pages} pages, {site.requests} requests, {site.seconds:.1f} s"
    slowed = sum(moment.signal == "overload" for moment in site.speed)
    if slowed:
        text += f", told to slow down: {slowed}"
    if not site.complete:
        text += " (stopped at the limit, raise --max-pages)"
    console.print(text)
    table = Table(box=box.SIMPLE_HEAD, pad_edge=False)
    table.add_column("")
    table.add_column("rule")
    table.add_column("found", justify="right")
    table.add_column("for example", overflow="fold")
    for name, count in Counter(finding.rule for finding in findings).items():
        first = next(f for f in findings if f.rule == name)
        example = Text(_path(first.url, site))
        if first.detail:
            example.append(f"  {first.detail}", "dim")
        severity = Text(first.severity, _COLOURS[first.severity])
        table.add_row(severity, name, str(count), example)
    if findings:
        console.print(table)
    else:
        console.print("Nothing to fix.")


def _path(url: str, site: Site) -> str:
    origin = "/".join(site.start.split("/")[:3])
    return url.removeprefix(origin) or "/"


def _dump(site: Site, findings: Sequence[Finding]) -> str:
    whole = site.model_dump(mode="json", exclude_defaults=True)
    whole["findings"] = [finding.model_dump(mode="json") for finding in findings]
    return json.dumps(whole, ensure_ascii=False, indent=1) + "\n"


def _fails(findings: Sequence[Finding], level: Severity | None) -> bool:
    order = list(Severity)
    return level is not None and any(
        order.index(f.severity) <= order.index(level) for f in findings
    )


@app.command()
def crawl(
    url: Annotated[str, typer.Argument(help="Where to start")],
    output: ReportFile = Path("crawlmap.html"),
    json_file: Annotated[
        Path | None, typer.Option("--json", help="Write everything as JSON")
    ] = None,
    state: Annotated[
        Path | None, typer.Option(help="Remember progress here; run again to go on after a stop")
    ] = None,
    max_pages: Annotated[int | None, typer.Option(min=1, help="Stop after this many pages")] = None,
    external: Annotated[
        bool | None, typer.Option(help="Check links to other sites as well")
    ] = None,
    fail_on: Annotated[
        Severity | None, typer.Option(help="Exit with 1 if something this bad is found")
    ] = None,
) -> None:
    """Visit a whole site, list what is broken and draw the map."""
    settings = Settings()
    if max_pages is not None:
        settings.max_pages = max_pages
    if external is not None:
        settings.external = external
    site = asyncio.run(_crawl(url, settings, state))
    graph = Graph.build(site)
    findings = audit(graph, settings)
    console = _console()
    _summary(console, site, findings)
    if output is not None:
        output.write_text(report.render(graph, findings), encoding="utf-8", newline="\n")
        console.print(f"map: {output}")
    if json_file is not None:
        json_file.write_text(_dump(site, findings), encoding="utf-8", newline="\n")
    if _fails(findings, fail_on):
        raise typer.Exit(1)


def _load(path: Path) -> tuple[Site, list[Finding]]:
    try:
        whole = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(whole, dict):
            raise ValueError("not an object")
        found = [Finding.model_validate(finding) for finding in whole.pop("findings", [])]
        return Site.model_validate(whole), found
    except OSError as error:
        raise CrawlmapError(f"cannot read {path}: {error.strerror}") from error
    except ValueError as error:
        raise CrawlmapError(f"{path} is not a crawl written with --json") from error


@app.command()
def diff(
    old: Annotated[Path, typer.Argument(help="Earlier crawl, written with --json")],
    new: Annotated[Path, typer.Argument(help="Later crawl")],
    fail_on: Annotated[
        Severity | None, typer.Option(help="Exit with 1 if something this bad is new")
    ] = None,
) -> None:
    """Compare two crawls: what broke, what was fixed."""
    before, after = _load(old), _load(new)
    change = compare(before[0], after[0], before[1], after[1])
    console = _console()
    for title, findings, colour in (("new", change.fresh, "red"), ("fixed", change.fixed, "green")):
        console.print(f"[{colour}]{title}: {len(findings)}[/]")
        for finding in findings:
            line = Text(f"  {finding.rule}  {_path(finding.url, after[0])}  ")
            console.print(line.append(finding.detail, "dim"))
    console.print(f"pages: {len(change.appeared)} appeared, {len(change.vanished)} vanished")
    if _fails(change.fresh, fail_on):
        raise typer.Exit(1)


@app.command()
def rules() -> None:
    """List everything that is checked."""
    table = Table(box=box.SIMPLE_HEAD, pad_edge=False)
    for name in ("", "rule", "about"):
        table.add_column(name)
    for entry in RULES.values():
        severity = Text(entry.severity, _COLOURS[entry.severity])
        table.add_row(severity, entry.name, Text(entry.about))
    _console().print(table)


@app.command("demo")
def demo_command(output: ReportFile = None) -> None:
    """Crawl a small shop on this machine that has one flaw of every kind."""
    console = _console()

    async def visit() -> tuple[Site, int]:
        async with demo.serve(demo.other_site) as elsewhere:
            shop = demo.Shop(demo.build(elsewhere))
            async with demo.serve(shop) as address:
                return await Crawler(address, settings).run(), shop.refused

    settings = Settings(slow_ms=500, deep_clicks=5)
    site, refused = asyncio.run(visit())
    graph = Graph.build(site)
    findings = audit(graph, settings)
    console.print("A shop that can serve 10 visitors at once and has 20 planted flaws\n")
    _summary(console, site, findings)
    top = max(moment.window for moment in site.speed)
    console.print(f"speed: from 2 requests at once up to {top:.0f}, refused: {refused}")
    found = {
        (f.rule, _path(f.url, site).rpartition("/gone")[1] or _path(f.url, site)) for f in findings
    }
    missed = [f"{rule} {url}" for rule, url in demo.PLANTED.items() if (rule, url) not in found]
    console.print(f"planted flaws found: {len(demo.PLANTED) - len(missed)} of {len(demo.PLANTED)}")
    if output is not None:
        output.write_text(report.render(graph, findings), encoding="utf-8", newline="\n")
        console.print(f"map: {output.name}")
    if missed:
        raise CrawlmapError(f"missed: {', '.join(missed)}")


def _version(value: bool) -> None:
    if value:
        typer.echo(f"crawlmap {__version__}")
        raise typer.Exit


@app.callback()
def _options(
    _: Annotated[bool, typer.Option("--version", callback=_version, is_eager=True)] = False,
) -> None:
    settings = Settings()
    logs.configure(settings.log_level, json_logs=settings.json_logs)


def _fail(message: str) -> NoReturn:
    text = Text(f"error: {message}", "red")
    Console(stderr=True).print(text, highlight=False, soft_wrap=True)
    sys.exit(2)


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        # A Windows console may still default to a legacy code page.
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        app()
    except CrawlmapError as error:
        _fail(str(error))
    except ValidationError as error:
        first = error.errors()[0]
        field = ".".join(str(part) for part in first["loc"])
        _fail(f"CRAWLMAP_{field.upper()}: {first['msg']}")
    except KeyboardInterrupt:
        sys.stderr.write("stopped; with --state the next run goes on from here\n")
        sys.exit(130)
    except BrokenPipeError:
        os._exit(0)
