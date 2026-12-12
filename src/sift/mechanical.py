"""Find changed files whose change is purely mechanical, with fixed rules and no model.

An author decides what a PR contains, so a model asked "is this just cleanup?" can be talked into yes.
These rules only ever say yes when the code cannot have changed:

- a rename with no line changed;
- a file where every run of changed lines removes and adds the same lines once blank lines and trailing whitespace are
  dropped. Leading whitespace is dropped too, but only in languages where indentation means nothing.
  Whitespace inside a line is compared exactly, so `a b` becoming `ab` is a real change.

Anything the rules cannot read, such as a file GitHub sends without a patch, counts as a real change.
One caveat: in the brace languages below, re-indenting the lines of a multi-line string literal changes
the string, and these rules do not see it. Such a change cannot add code.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import PurePosixPath
from typing import Literal

from sift.domain import ChangedFile

Mechanical = Literal["whitespace", "rename"]

INDENTATION_FREE = frozenset(
    (
        ".c .cc .cjs .cpp .cs .css .cxx .dart .go .h .hpp .java .js .json .jsx .kt .kts "
        ".less .lua .m .mjs .mm .php .rb .rs .scss .sql .swift .ts .tsx"
    ).split()
)


PLAIN_WHITESPACE = " \t\r"  # other characters, such as \f or U+2028, are line breaks in some languages


def mechanical(file: ChangedFile) -> Mechanical | None:
    """Why this file's change is mechanical, or None when it may change behavior."""
    if file.status == "renamed" and file.additions == 0 and file.deletions == 0:
        return "rename"
    if file.status == "modified" and file.patch and _whitespace_only(file.patch, _indentation_free(file.path)):
        return "whitespace"
    return None


def _indentation_free(path: str) -> bool:
    return PurePosixPath(path).suffix.lower() in INDENTATION_FREE


def _blocks(patch: str) -> Iterator[tuple[list[str], list[str]]]:
    """Each run of changed lines between context lines: its removed and added lines, without their `-` or `+`.

    Comparing whole hunks would miss a line moved past an unchanged one, such as a check moved after the call
    it guards."""
    removed: list[str] = []
    added: list[str] = []
    for line in patch.split("\n"):  # splitlines() would also split on \f, U+2028 and others
        if line.startswith("-"):
            removed.append(line[1:])
        elif line.startswith("+"):
            added.append(line[1:])
        elif line.startswith("\\"):
            continue  # "\ No newline at end of file"
        elif removed or added:
            yield removed, added
            removed, added = [], []
    if removed or added:
        yield removed, added


def _normalized(lines: list[str], indentation_free: bool) -> list[str]:
    stripped = (line.strip(PLAIN_WHITESPACE) if indentation_free else line.rstrip(PLAIN_WHITESPACE) for line in lines)
    return [line for line in stripped if line]


def _whitespace_only(patch: str, indentation_free: bool) -> bool:
    blocks = list(_blocks(patch))
    return bool(blocks) and all(
        _normalized(removed, indentation_free) == _normalized(added, indentation_free) for removed, added in blocks
    )
