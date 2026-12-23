"""robots.txt as RFC 9309 defines it.

The parser in the standard library knows no wildcards and takes the first rule
that matches. The standard, and every search engine, takes the longest.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cached_property
from urllib.parse import quote, unquote, urlsplit


def _canonical(path: str) -> str:
    return quote(unquote(path), safe="/:@!$&'()*+,;=-._~?%")


@dataclass(frozen=True, slots=False)
class Rule:
    allow: bool
    path: str

    @cached_property
    def pattern(self) -> re.Pattern[str]:
        path = _canonical(self.path)
        end = path.endswith("$")
        body = ".*".join(re.escape(part) for part in path.removesuffix("$").split("*"))
        return re.compile(body + ("$" if end else ""))


@dataclass
class Group:
    agents: list[str] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)
    delay: float | None = None


class Robots:
    def __init__(self, text: str = "", agent: str = "*") -> None:
        self.sitemaps: list[str] = []
        groups = self._read(text)
        name = re.match(r"[\w-]*", agent)
        product = name[0].lower() if name else ""
        chosen = [g for g in groups if product and product in g.agents]
        chosen = chosen or [g for g in groups if "*" in g.agents]
        # Several groups for one crawler are one group.
        self.rules = [rule for group in chosen for rule in group.rules]
        self.delay = next((g.delay for g in chosen if g.delay is not None), None)

    def _read(self, text: str) -> list[Group]:
        groups: list[Group] = []
        naming = False
        for raw in text.lstrip("\ufeff").splitlines():
            key, colon, value = raw.partition("#")[0].partition(":")
            if not colon:
                continue
            key, value = key.strip().lower(), value.strip()
            if key == "sitemap":
                self.sitemaps.append(value)
            elif key == "user-agent":
                if not naming:
                    groups.append(Group())
                groups[-1].agents.append(value.lower())
                naming = True
                continue
            elif not groups:
                continue
            elif key in ("allow", "disallow"):
                # An empty Disallow forbids nothing.
                if value:
                    groups[-1].rules.append(Rule(key == "allow", value))
            elif key == "crawl-delay" and re.fullmatch(r"\d+(\.\d+)?", value):
                groups[-1].delay = float(value)
            else:
                continue
            naming = False
        return groups

    def allows(self, url: str) -> bool:
        parts = urlsplit(url)
        path = _canonical(parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        if path == "/robots.txt":
            return True
        matching = [rule for rule in self.rules if rule.pattern.match(path)]
        # The longest rule wins, and Allow wins a draw.
        return max(matching, key=lambda r: (len(r.path), r.allow)).allow if matching else True
