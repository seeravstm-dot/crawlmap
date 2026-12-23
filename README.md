# crawlmap

**A polite site crawler that finds broken links, redirect chains and orphans, and draws the site as a map.**

[![CI](https://github.com/seeravstm-dot/crawlmap/actions/workflows/ci.yml/badge.svg)](https://github.com/seeravstm-dot/crawlmap/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776ab)](pyproject.toml)
[![Ruff](https://img.shields.io/badge/lint-ruff-d7ff64)](https://github.com/astral-sh/ruff)
[![Typed: mypy strict](https://img.shields.io/badge/typed-mypy%20strict-2a6db2)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

![The map of the demo shop: sections, broken pages, an orphan and a calendar that never ends](docs/map.png)

## Why this exists

Most crawlers print a list of a thousand problems and leave you to guess which matter. And
most of them have one speed setting: too fast for a small server, too slow for a large one.

crawlmap finds the right speed by itself, the way TCP does. It starts with two requests at
once, adds one more per round while the server answers quickly, and halves the number when
it hears 429 or 503 or the answers get slow. Then it checks 23 rules, tells you **which page
to edit** for every finding, and draws the site so that you see its shape: what is one click
away, what is buried, what nobody can reach.

The long tail on the left of the picture is a calendar where every month links to the next
one. In a list that is a line. On a map it is hard to miss.

## Quick start

```bash
uv tool install git+https://github.com/seeravstm-dot/crawlmap
crawlmap demo --output map.html
crawlmap crawl https://books.toscrape.com/ --max-pages 200
```

Open `map.html` in a browser. It is one file that needs nothing from the network: zoom,
drag, search, click a finding to light up its pages, click a page for its details.

## Demo

![One flaw of every kind, found on a local shop](docs/demo.svg)

`crawlmap demo` serves a shop of 150 pages on your machine. The shop can take ten visitors
at once and answers 429 to the eleventh. It has twenty planted flaws, one of every kind, and
the demo fails if a single one is missed.

On a real site, the public sandbox `books.toscrape.com`: 600 pages and 1,853 requests in 41
seconds. It found a script loaded over plain HTTP on every page, one list that lives at four
addresses, and two different books with the same title. All three are true.

## Commands

| Command | What it does |
|---|---|
| `crawlmap crawl URL` | Visits the site, prints a summary, writes the map |
| `--json crawl.json` | Everything that was seen, for scripts and for `diff` |
| `--state crawl.jsonl` | Remembers every page. After Ctrl+C or a crash, run the same command again |
| `--fail-on error` | Exit code 1 for CI |
| `crawlmap diff old.json new.json` | What broke, what was fixed, which pages appeared and vanished |
| `crawlmap rules` | Everything that is checked |

A check for every deploy, which complains only about what is new:

```bash
crawlmap crawl https://staging.example.com --json new.json
crawlmap diff last.json new.json --fail-on error
```

## What it checks

| | |
|---|---|
| **Links** | broken links, assets and links to other sites; redirect loops and chains; anchors that are not there; links that could skip a redirect |
| **Search** | canonical addresses that lead nowhere; sitemap entries that should not be there; orphans; missing pages that say 200; equal titles; nearly equal texts; missing titles, descriptions and headings |
| **Visitors** | plain HTTP on secure pages; slow and large pages; pages too many clicks away; images without a text |
| **Robots** | pages that are linked but forbidden; paths that make endless addresses |

Some details that decide whether such a list can be trusted:

- An error counts once, with the pages that cause it, and not once per page.
- `403` from another site is a closed door for robots, not a broken link.
- "Missing" is learned: crawlmap asks for an address that cannot exist and remembers the
  answer. Pages that look the same are missing too, even if they say 200.
- Nearly equal texts are found with 64-bit simhash fingerprints, without menus, headers and
  repeated phrases. One changed word in a page is a duplicate, two product lists are not.
- `robots.txt` is read as RFC 9309 says, with wildcards and the longest rule first. The parser
  in the standard library does neither.
- If `robots.txt` answers 5xx, nothing is crawled, because nobody knows what is allowed.

## How it works

```mermaid
flowchart LR
    U[URL] --> P["crawl.py<br/>robots, sitemap,<br/>frontier, retries"]
    P <-->|"window of requests"| A["pace.py<br/>add one, cut in half"]
    P --> H["parse.py + simhash.py<br/>links, anchors,<br/>fingerprints"]
    H --> G["graph.py<br/>routes, clicks,<br/>importance"]
    G --> R["rules.py<br/>23 checks"]
    R --> M["report.py<br/>map.html"]
    R --> D["diff.py"]
```

*Importance* is PageRank inside the site: the share of time a visitor who clicks at random
spends on a page. *Clicks* is the shortest way from the start, and a redirect is not a click.
The map draws the shortest way to every page, because all links at once are a ball of wool.
Hover a page to see all its links.

## Settings

Environment variables or a `.env` file, see [.env.example](.env.example): the ceiling for
parallel requests, limits for slow, large and deep pages, the user agent. `Crawl-delay` and
`Retry-After` are respected and cannot be switched off.

## Limits

- It reads HTML and runs no scripts. Links that a script adds later are not seen.
- One host per crawl. Other hosts are checked with a single request per link, one at a time.

## Roadmap

- [x] Speed that adapts to the server
- [x] Resume after a stop, compare two crawls
- [x] Map with search, details and a table of all pages
- [ ] `hreflang` pairs
- [ ] Subdomains as one site

## Development

```bash
uv sync
uv run pytest -n auto
uv run ruff check . && uv run mypy
docker build -t crawlmap . && docker run --rm crawlmap demo
```

## License

[MIT](LICENSE)
