#!/usr/bin/env python3
"""Shared checks for release candidates and their handoff."""

from __future__ import annotations

import json
import re
import stat
import subprocess
from pathlib import Path

from overlay_policy import PolicyError

ARCHIVE_LIMIT = 1024 * 1024
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"[0-9a-f]{64}")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise PolicyError(message)


def git(root: Path, *args: str, env: dict | None = None, input: bytes | None = None) -> bytes:
    result = subprocess.run(["git", "-C", str(root), *args], env=env, input=input, capture_output=True)
    if result.returncode:
        message = f"Git {args[0]} failed (exit {result.returncode})"
        if env is None and args[0] not in {"fetch", "push", "ls-remote", "clone", "pull", "remote", "config"}:
            output = (result.stdout + b"\n" + result.stderr).decode("utf-8", errors="replace").strip()
            if output:
                message += f": {output}"
        else:
            message += ": authenticated or remote operation; output suppressed"
        raise PolicyError(message)
    return result.stdout


def verify_checkout(root: Path, sha: str) -> None:
    require(bool(SHA.fullmatch(sha)), "Invalid base SHA.")
    require(git(root, "rev-parse", "HEAD").decode().strip() == sha, "Checkout differs from base.")
    require(not git(root, "status", "--porcelain", "--untracked-files=all"), "Checkout is not clean.")


def read_artifact(download: Path) -> tuple[dict, bytes]:
    require(stat.S_ISDIR(download.lstat().st_mode), "Artifact download is not a regular directory.")
    paths = {path.name: path for path in download.iterdir()}
    require(set(paths) == {"release.json", "candidate.patch"}, "Unexpected artifact paths.")
    for path in paths.values():
        require(stat.S_ISREG(path.lstat().st_mode) and path.stat().st_size <= ARCHIVE_LIMIT,
                "Invalid artifact file.")
    return json.loads(paths["release.json"].read_bytes()), paths["candidate.patch"].read_bytes()


def verify_candidate_index(root: Path, before, after) -> str:
    from overlay_policy import UPSTREAM_REPOS, ebuild_path
    from prepare_release import distfile

    expected = {(b'M', b'README.md'), (b'M', b'README.en.md'),
                (b'M', b'automation/accepted-pairs.json')}
    for name in UPSTREAM_REPOS:
        old = {getattr(pair, name) for pair in (before.current, before.previous) if pair}
        new = {getattr(pair, name) for pair in (after.current, after.previous) if pair}
        old_paths = {ebuild_path(name, package.version) for package in old}
        new_paths = {ebuild_path(name, package.version) for package in new}
        expected.update((b'A', path.encode()) for path in new_paths - old_paths)
        expected.update((b'D', path.encode()) for path in old_paths - new_paths)
        if {distfile(name, package) for package in old} != {distfile(name, package) for package in new}:
            manifest = Path(ebuild_path(name, getattr(after.current, name).version)).parent / 'Manifest'
            expected.add((b'M', str(manifest).encode()))
    entries = git(root, 'diff', '--cached', '--no-renames', '--name-status', '-z').split(b'\0')
    actual = set(zip(entries[::2], entries[1::2]))
    require(entries[-1] == b'' and len(entries) == 2 * len(expected) + 1 and actual == expected,
            f'Unexpected staged candidate changes: missing {sorted(expected - actual)!r}; unexpected {sorted(actual - expected)!r}.')
    git(root, 'diff', '--cached', '--check')
    for status, name in expected:
        path = name.decode()
        if status == b'D':
            mode = git(root, 'ls-tree', 'HEAD', '--', path)
            require(mode.startswith(b'100644 blob '), f'Unexpected base file mode: {path}.')
        else:
            mode = git(root, 'ls-files', '--stage', '--', path)
            require(mode.startswith(b'100644 '), f'Unexpected staged file mode: {path}.')
    return git(root, 'write-tree').decode().strip()
