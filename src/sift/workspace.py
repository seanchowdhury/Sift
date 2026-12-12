"""A throwaway checkout of one commit, for a coding agent to explore.

The token reaches git only through env-only config (`GIT_CONFIG_*`), so it never appears in argv,
in the checkout's `.git/config`, or in a process listing.
"""

from __future__ import annotations

import base64
import os
import subprocess
import tempfile
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

GitRunner = Callable[[list[str], Path, Mapping[str, str]], None]


class CheckoutError(RuntimeError):
    pass


def run_git(argv: list[str], cwd: Path, env: Mapping[str, str]) -> None:
    done = subprocess.run(argv, cwd=cwd, env=dict(env), capture_output=True, text=True, timeout=600)
    if done.returncode != 0:
        raise CheckoutError(f"`{' '.join(argv[:3])}` failed: {done.stderr.strip()[-500:]}")


def git_env(token: str, base: Mapping[str, str]) -> dict[str, str]:
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return {
        **base,
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
        "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_LFS_SKIP_SMUDGE": "1",
    }


@contextmanager
def checkout(repository: str, sha: str, token: str, *, git: GitRunner = run_git,
             base_env: Mapping[str, str] | None = None) -> Iterator[Path]:
    """Check out `sha` of github.com/<repository> into a temp dir, detached, and delete it afterwards."""
    env = git_env(token, os.environ if base_env is None else base_env)
    with tempfile.TemporaryDirectory(prefix="sift-checkout-") as tmp:
        root = Path(tmp)
        git(["git", "init", "-q"], root, env)
        git(["git", "fetch", "-q", "--depth", "1", "--no-tags", f"https://github.com/{repository}.git", sha],
            root, env)
        git(["git", "checkout", "-q", "--detach", "FETCH_HEAD"], root, env)
        yield root
