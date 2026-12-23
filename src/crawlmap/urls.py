"""One spelling for every address, so that no page is visited twice."""

from __future__ import annotations

import re
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit

_PORTS = {"http": 80, "https": 443}
_KEEP = "/:@!$&'()*+,;=-._~"


def _path(path: str) -> str:
    """Percent signs only where they are needed, dots resolved."""
    parts: list[str] = []
    for part in path.split("/"):
        # An encoded slash is data, not a separator.
        clean = "%2F".join(quote(unquote(p), safe=_KEEP) for p in re.split("%2[fF]", part))
        if clean == "..":
            if len(parts) > 1:
                parts.pop()
        elif clean != ".":
            parts.append(clean)
    if path.endswith(("/.", "/..")):
        parts.append("")
    return "/".join(parts) or "/"


def normalise(url: str, base: str = "") -> tuple[str, str] | None:
    """(address, fragment), or None for anything that is not a web page."""
    try:
        parts = urlsplit(urljoin(base, url.strip()))
        port = parts.port
        host = (parts.hostname or "").rstrip(".").encode("idna").decode("ascii")
    except ValueError:
        return None
    if parts.scheme not in _PORTS or not host:
        return None
    if ":" in host:
        host = f"[{host}]"
    if port is not None and port != _PORTS[parts.scheme]:
        host = f"{host}:{port}"
    query = quote(parts.query, safe=_KEEP + "?%")
    path = _path(parts.path) if parts.path.startswith("/") else "/"
    return urlunsplit((parts.scheme, host, path, query, "")), unquote(parts.fragment)


def host_of(url: str) -> str:
    return urlsplit(url).netloc


def origin_of(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def section_of(url: str) -> str:
    """`/blog/2024/post` belongs to `blog`; pages at the top belong to `/`."""
    parts = urlsplit(url).path.strip("/").split("/")
    return parts[0] if len(parts) > 1 else "/"


def runs_in_circles(url: str) -> bool:
    """`/a/b/a/b/a/b`: a relative link without its slash makes endless addresses."""
    parts = [p for p in urlsplit(url).path.split("/") if p]
    return any(parts.count(part) >= 4 for part in set(parts)) or len(url) > 2000
