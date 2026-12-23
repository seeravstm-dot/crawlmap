"""Fingerprints of texts: alike texts have fingerprints that differ in a few bits."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from hashlib import blake2b
from itertools import pairwise

_BITS = 64
_BANDS = 8
# One changed word in a short text turns about five bits; unrelated texts differ in thirty.
CLOSE = 6


def simhash(text: str) -> int:
    words = re.findall(r"\w+", text.lower())
    # Every phrase once: twenty times "add to basket" must not outweigh the products.
    pieces = {" ".join(words[i : i + 3]) for i in range(max(1, len(words) - 2))}
    totals = [0] * _BITS
    for piece in pieces:
        number = int.from_bytes(blake2b(piece.encode(), digest_size=_BITS // 8).digest())
        for bit in range(_BITS):
            totals[bit] += 1 if number >> bit & 1 else -1
    return sum(1 << bit for bit, total in enumerate(totals) if total > 0)


def distance(left: int, right: int) -> int:
    return (left ^ right).bit_count()


def clusters(prints: Mapping[str, int]) -> list[list[str]]:
    """Groups of names whose fingerprints are close.

    Two numbers that differ in six bits agree in at least one of eight bands,
    so only names that share a band are compared.
    """
    width = _BITS // _BANDS
    bands: defaultdict[tuple[int, int], list[str]] = defaultdict(list)
    for name, value in prints.items():
        for band in range(_BANDS):
            bands[band, value >> band * width & (1 << width) - 1].append(name)
    parent = {name: name for name in prints}

    def root(name: str) -> str:
        while parent[name] != name:
            parent[name] = parent[parent[name]]
            name = parent[name]
        return name

    for names in bands.values():
        for left, right in _pairs(names):
            if root(left) != root(right) and distance(prints[left], prints[right]) <= CLOSE:
                parent[root(right)] = root(left)
    groups: defaultdict[str, list[str]] = defaultdict(list)
    for name in prints:
        groups[root(name)].append(name)
    return [group for group in groups.values() if len(group) > 1]


def _pairs(names: list[str]) -> Iterable[tuple[str, str]]:
    # Thousands of equal pages need no comparison of every pair.
    if len(names) > 200:
        return pairwise(names)
    return ((a, b) for i, a in enumerate(names) for b in names[i + 1 :])
