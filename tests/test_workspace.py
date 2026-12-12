from __future__ import annotations

import base64

import pytest

from sift.workspace import CheckoutError, checkout


def test_a_checkout_fetches_one_commit_detached_and_keeps_the_token_out_of_argv():
    calls = []

    def git(argv, cwd, env):
        calls.append((argv, cwd, dict(env)))

    with checkout("acme/widgets", "e" * 40, "ghs_secret", git=git, base_env={"PATH": "/bin"}) as root:
        assert root.is_dir()
    assert not root.exists()
    assert [argv[:2] for argv, _, _ in calls] == [["git", "init"], ["git", "fetch"], ["git", "checkout"]]
    fetch = calls[1][0]
    assert "https://github.com/acme/widgets.git" in fetch and "e" * 40 in fetch and "--depth" in fetch
    assert all("ghs_secret" not in " ".join(argv) for argv, _, _ in calls)
    env = calls[1][2]
    assert env["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraheader" and env["GIT_CONFIG_COUNT"] == "1"
    basic = env["GIT_CONFIG_VALUE_0"].removeprefix("AUTHORIZATION: basic ")
    assert base64.b64decode(basic).decode() == "x-access-token:ghs_secret"
    assert env["GIT_TERMINAL_PROMPT"] == "0" and env["PATH"] == "/bin"


def test_a_failed_fetch_raises_and_still_removes_the_directory():
    seen = []

    def git(argv, cwd, env):
        seen.append(cwd)
        if argv[1] == "fetch":
            raise CheckoutError("not found")

    with pytest.raises(CheckoutError), checkout("acme/widgets", "e" * 40, "t", git=git, base_env={}):
        pass
    assert not seen[0].exists()
