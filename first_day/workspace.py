"""Prepare a throwaway copy of the target repository for the agent to work in."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

_URL = re.compile(r"^(https?://|git@|ssh://)")
_GH_SHORT = re.compile(r"^[\w.-]+/[\w.-]+$")


class WorkspaceError(RuntimeError):
    pass


def normalize_target(target: str) -> str:
    """Accept a URL, an `owner/repo` shorthand for GitHub, or a local path."""
    if _URL.match(target):
        return target
    if _GH_SHORT.match(target) and not Path(target).exists():
        return f"https://github.com/{target}.git"
    return target


def prepare(target: str, ref: str | None = None) -> Path:
    """Clone or copy `target` into a fresh temp directory and return its path.

    The agent never touches the original: local paths are copied, remote repos
    are shallow-cloned.
    """
    root = Path(tempfile.mkdtemp(prefix="first-day-"))
    dest = root / "repo"
    source = normalize_target(target)

    if _URL.match(source):
        cmd = ["git", "clone", "--depth", "1"]
        if ref:
            cmd += ["--branch", ref]
        cmd += [source, str(dest)]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            raise WorkspaceError(f"git clone failed: {result.stderr.strip()}")
    else:
        src = Path(source).expanduser().resolve()
        if not src.is_dir():
            raise WorkspaceError(f"Not a directory or recognizable repo URL: {target}")
        shutil.copytree(
            src, dest, symlinks=True, ignore=shutil.ignore_patterns(".venv", "node_modules")
        )
    return dest
