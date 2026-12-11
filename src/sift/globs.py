"""Gitignore-style path matching.

A pattern with no slash matches at any depth, a leading slash anchors it to the
repository root, `*` and `?` stay inside one path segment, `**` spans segments,
and a pattern that matches a directory also matches everything beneath it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from functools import lru_cache


@lru_cache(maxsize=512)
def _compile(pattern: str) -> re.Pattern[str]:
    anchored = pattern.startswith("/")
    body = pattern.strip("/")
    if not anchored and "/" not in body:
        body = "**/" + body
    out: list[str] = []
    i = 0
    while i < len(body):
        if body.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif body.startswith("**", i):
            out.append(".*")
            i += 2
        elif body[i] == "*":
            out.append("[^/]*")
            i += 1
        elif body[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(body[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def matches(path: str, patterns: Iterable[str]) -> bool:
    path = path.lstrip("/")
    parts = path.split("/")
    prefixes = ["/".join(parts[: i + 1]) for i in range(len(parts))]
    compiled = [_compile(p) for p in patterns]
    return any(rx.match(prefix) for rx in compiled for prefix in prefixes)
