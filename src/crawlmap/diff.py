"""What got better and what got worse between two crawls."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from crawlmap.model import Site
from crawlmap.rules import Finding


@dataclass(frozen=True, slots=True)
class Change:
    fresh: list[Finding]
    fixed: list[Finding]
    appeared: list[str]
    vanished: list[str]


def compare(
    old: Site, new: Site, old_findings: Sequence[Finding], new_findings: Sequence[Finding]
) -> Change:
    before = {finding.key for finding in old_findings}
    after = {finding.key for finding in new_findings}
    here = {url for url, page in new.pages.items() if page.ok}
    there = {url for url, page in old.pages.items() if page.ok}
    return Change(
        fresh=[f for f in new_findings if f.key not in before],
        # A problem on a page nobody visited this time is not solved.
        fixed=[f for f in old_findings if f.key not in after and (new.complete or f.url in here)],
        appeared=sorted(here - there),
        vanished=sorted(there - here) if new.complete else [],
    )
