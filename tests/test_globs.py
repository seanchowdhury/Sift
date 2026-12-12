import pytest

from sift import globs


@pytest.mark.parametrize(
    "path, patterns, expected",
    [
        ("yarn.lock", ["*.lock"], True),
        ("web/yarn.lock", ["*.lock"], True),
        ("dist/app.js", ["dist/"], True),
        ("pkg/dist/app.js", ["dist/"], True),
        ("src/dist.py", ["dist/"], False),
        ("a/b/c.py", ["a/**"], True),
        ("a/b/c.py", ["/a/*.py"], False),
        ("a/c.py", ["/a/*.py"], True),
        ("x/a/c.py", ["/a/*.py"], False),
        ("a/b/c.py", ["a/*/c.py"], True),
        ("a/b/d/c.py", ["a/*/c.py"], False),
        ("a/b/d/c.py", ["a/**/c.py"], True),
        ("a/c.py", ["a/**/c.py"], True),
        (".github/workflows/ci.yml", [".github/workflows/**"], True),
        ("docs/CODEOWNERS", ["CODEOWNERS"], True),
        ("src/a.py", [], False),
        ("src/a.py", ["*.md", "src/b.py"], False),
        ("src/a.py", ["*.md", "src/a.py"], True),
        ("file1.txt", ["file?.txt"], True),
        ("file12.txt", ["file?.txt"], False),
    ],
)
def test_matches(path, patterns, expected):
    assert globs.matches(path, patterns) is expected
