import pytest

from sift.domain import ChangedFile
from sift.mechanical import mechanical


def changed(path: str, patch: str | None, *, status: str = "modified", additions: int = 1, deletions: int = 1):
    return ChangedFile(path, status, additions, deletions, patch)


def test_a_rename_with_no_line_changed_is_mechanical():
    renamed = ChangedFile("new/name.py", "renamed", 0, 0, None, previous_path="old/name.py")
    assert mechanical(renamed) == "rename"


def test_a_rename_that_also_edits_the_file_is_not():
    renamed = ChangedFile("new/name.py", "renamed", 1, 1, "@@ -1 +1 @@\n-a = 1\n+a = 2", previous_path="old/name.py")
    assert mechanical(renamed) is None


@pytest.mark.parametrize(
    "path, patch",
    [
        ("app.py", "@@ -1,2 +1,2 @@\n-x = 1   \n+x = 1\n y = 2"),  # trailing whitespace
        ("app.py", "@@ -1,2 +1,2 @@\n-x = 1\r\n+x = 1\n y = 2"),  # CRLF to LF
        ("app.py", "@@ -1,2 +1,4 @@\n x = 1\n+\n+\n y = 2"),  # blank lines
        ("app.js", "@@ -1,3 +1,3 @@\n if (a) {\n-  go();\n+    go();\n }"),  # indentation, where it means nothing
        ("app.js", "@@ -1 +1 @@\n-\tgo();\n+    go();"),  # tabs to spaces
        ("data.json", '@@ -1 +1 @@\n-{"a": 1}  \n+{"a": 1}\n@@ -9 +9 @@\n-  "b": 2\n+    "b": 2'),
    ],
)
def test_a_file_whose_hunks_differ_only_in_whitespace_is_mechanical(path, patch):
    assert mechanical(changed(path, patch)) == "whitespace"


@pytest.mark.parametrize(
    "path, patch",
    [
        # Indentation is code in Python and YAML.
        ("app.py", "@@ -1,3 +1,3 @@\n if ready:\n     start()\n-stop()\n+    stop()"),
        ("deploy.yml", "@@ -1,2 +1,2 @@\n env:\n-DEBUG: 1\n+  DEBUG: 1"),
        # Whitespace inside a line is compared exactly.
        ("app.js", '@@ -1 +1 @@\n-run("rm -rf /tmp/x");\n+run("rm -rf /tmp /x");'),
        ("app.js", "@@ -1 +1 @@\n-const total = a +b;\n+const total = a+b;"),
        # A line that moved from one hunk to another changed the code.
        ("app.js", "@@ -1,2 +1,1 @@\n-check();\n run();\n@@ -9,1 +8,2 @@\n end();\n+check();"),
        # One hunk real, one cosmetic.
        ("app.js", "@@ -1 +1 @@\n-a();  \n+a();\n@@ -9 +9 @@\n-b();\n+c();"),
        # A line moved past an unchanged line in the same hunk.
        ("app.js", "@@ -1,3 +1,3 @@\n-check();\n run();\n+check();"),
        # Characters some languages read as a line break hide code from a split on any line boundary.
        ("app.js", "@@ -1 +1 @@\n-x = 1;\n+x = 1;\u2028evil();"),
        ("app.js", "@@ -1 +1 @@\n-x = 1;\n+x = 1;\x0cevil();"),
        ("app.js", "@@ -1 +1 @@\n-go();\n+\u2028go();"),
        # Scala 3 indentation is code.
        ("App.scala", "@@ -1,3 +1,3 @@\n if ready then\n   start()\n-stop()\n+  stop()"),
        # Lines reordered inside one hunk.
        ("app.js", "@@ -1,2 +1,2 @@\n-auth();\n-serve();\n+serve();\n+auth();"),
    ],
)
def test_anything_more_than_whitespace_is_a_real_change(path, patch):
    assert mechanical(changed(path, patch)) is None


def test_a_file_sent_without_a_patch_is_a_real_change():
    assert mechanical(changed("huge.js", None, additions=5000)) is None


@pytest.mark.parametrize("status", ["added", "removed", "copied"])
def test_only_modified_files_can_be_whitespace_only(status):
    assert mechanical(changed("app.py", "@@ -0,0 +1 @@\n+", status=status)) is None
