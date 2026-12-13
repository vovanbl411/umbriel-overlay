#!/usr/bin/env python3
"""Найти стабильные релизы и подготовить проверяемое описание кандидата."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import subprocess
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol
from urllib.error import HTTPError
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_policy import (  # noqa: E402
    PACKAGING_FILES, RELEASE_TAG, ROOT, SHA, UPSTREAM_REPOS, VERSION_BASE,
    Package, PolicyError, check_release_update, read_state, validate_state_ebuilds, version_order,
)

API = "https://api.github.com"
OVERLAY = "vovanbl411/umbriel-overlay"
RC_TAG = re.compile(rf"v?{VERSION_BASE}[-._]?rc[0-9]*(?:[-._][0-9A-Za-z]+)*(?:\+[0-9A-Za-z.-]+)?", re.IGNORECASE)


class DiscoveryError(RuntimeError):
    """Ошибка discovery или некорректные upstream данные."""


class Client(Protocol):
    def open_automation_pr(self) -> dict[str, str] | None: ...
    def release_tags(self, repository: str) -> dict[str, str]: ...
    def tag_sha(self, repository: str, tag: str) -> str: ...
    def content(self, repository: str, path: str, ref: str) -> str: ...
    def file_sha(self, repository: str, path: str, ref: str) -> str | None: ...


class GitHubClient:
    """Минимальный read-only клиент GitHub REST; токен повышает лимит запросов."""

    def __init__(self, token: str | None = None) -> None:
        self.token = token

    def _json(self, url: str) -> Any:
        if not url.startswith(API + "/"):
            raise DiscoveryError("Недопустимый адрес GitHub API.")
        env = dict(os.environ)
        if self.token:
            env["GH_TOKEN"] = self.token
        try:
            result = subprocess.run(
                ["gh", "api", "--method", "GET", url[len(API) + 1:]],
                env=env, check=True, capture_output=True, text=True, timeout=30,
            )
            return json.loads(result.stdout)
        except subprocess.CalledProcessError as error:
            if "HTTP 404" in error.stderr:
                raise DiscoveryError("GitHub API: HTTP 404.") from HTTPError(url, 404, "Not Found", {}, None)
            raise DiscoveryError("GitHub API запрос не выполнен.") from error
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as error:
            raise DiscoveryError("GitHub API запрос не выполнен или вернул некорректный JSON.") from error

    def open_automation_pr(self) -> dict[str, str] | None:
        for page in range(1, 11):
            pulls = self._json(f"{API}/repos/{OVERLAY}/pulls?state=open&per_page=100&page={page}")
            if not isinstance(pulls, list):
                raise DiscoveryError("GitHub API вернул некорректный список PR.")
            for pr in pulls:
                head = pr.get("head", {}) if isinstance(pr, dict) else {}
                ref = head.get("ref") if isinstance(head, dict) else None
                if not isinstance(ref, str) or not ref:
                    raise DiscoveryError("GitHub API вернул PR без корректного head ref.")
                if ref.startswith("automation/umbriel-"):
                    return {"number": str(pr.get("number", "")), "url": str(pr.get("html_url", "")), "branch": ref}
            if len(pulls) < 100:
                break
        else:
            raise DiscoveryError("Слишком много открытых PR; нельзя надёжно проверить единственный automation PR.")
        return None

    def release_tags(self, repository: str) -> dict[str, str]:
        tags = {}
        for page in range(1, 11):
            releases = self._json(f"{API}/repos/{repository}/releases?per_page=100&page={page}")
            if not isinstance(releases, list):
                raise DiscoveryError(f"{repository}: API вернул некорректный список релизов.")
            for release in releases:
                parsed = stable_release_tag(repository, release)
                if parsed is None:
                    continue
                version, tag = parsed
                if version in tags:
                    raise DiscoveryError(f"{repository}: несколько релизов для версии {version}.")
                tags[version] = tag
            if len(releases) < 100:
                return tags
        raise DiscoveryError(f"{repository}: превышен лимит страниц релизов.")

    def tag_sha(self, repository: str, tag: str) -> str:
        ref = quote(tag, safe="")
        data = self._json(f"{API}/repos/{repository}/git/ref/tags/{ref}")
        if not isinstance(data, dict) or data.get("ref") != f"refs/tags/{tag}":
            raise DiscoveryError(f"{repository}: API вернул неверный ref для {tag}.")
        seen = set()
        for _ in range(10):
            obj = data.get("object") if isinstance(data, dict) else None
            sha = obj.get("sha") if isinstance(obj, dict) else None
            if not isinstance(sha, str) or not SHA.fullmatch(sha):
                break
            if obj.get("type") == "commit":
                return sha
            if obj.get("type") != "tag" or sha in seen:
                break
            seen.add(sha)
            data = self._json(f"{API}/repos/{repository}/git/tags/{sha}")
            if not isinstance(data, dict) or data.get("sha") != sha:
                break
        raise DiscoveryError(f"{repository}: тег {tag} не разрешился в полный commit SHA.")

    def content(self, repository: str, path: str, ref: str) -> str:
        data = self._json(f"{API}/repos/{repository}/contents/{quote(path, safe='/')}?ref={quote(ref)}")
        import base64
        import binascii
        if not isinstance(data, dict) or data.get("encoding") != "base64" or not isinstance(data.get("content"), str):
            raise DiscoveryError(f"Не удалось прочитать {repository}/{path} по закреплённому SHA.")
        try:
            encoded = re.sub(r"\s+", "", data["content"])
            return base64.b64decode(encoded, validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError) as error:
            raise DiscoveryError(f"Некорректное содержимое {repository}/{path}.") from error

    def file_sha(self, repository: str, path: str, ref: str) -> str | None:
        try:
            data = self._json(f"{API}/repos/{repository}/contents/{quote(path, safe='/')}?ref={quote(ref)}")
        except DiscoveryError as error:
            if isinstance(error.__cause__, HTTPError) and error.__cause__.code == 404:
                return None
            raise
        value = data.get("sha") if isinstance(data, dict) else None
        if not isinstance(value, str) or not SHA.fullmatch(value):
            raise DiscoveryError(f"GitHub API вернул некорректный blob SHA для {repository}/{path}.")
        return value


@dataclass(frozen=True)
class Candidate:
    outcome: str
    base_commit: str
    pair: dict[str, dict[str, str]] | None = None
    packaging_changes: dict[str, dict[str, str]] | None = None
    release_tags: dict[str, str] | None = None
    open_pr: dict[str, str] | None = None
    dry_run: bool = False


def stable_release_tag(repository: str, release: object) -> tuple[str, str] | None:
    if not isinstance(release, dict) or any(type(release.get(key)) is not bool for key in ("draft", "prerelease")):
        raise DiscoveryError(f"{repository}: некорректные флаги релиза.")
    if release["draft"] or release["prerelease"]:
        return None
    tag = release.get("tag_name")
    if not isinstance(tag, str) or len(tag) > 128:
        raise DiscoveryError(f"{repository}: некорректный тег релиза.")
    if RC_TAG.fullmatch(tag):
        return None
    match = RELEASE_TAG.fullmatch(tag)
    published = release.get("published_at")
    try:
        if not isinstance(published, str) or datetime.fromisoformat(published.replace("Z", "+00:00")).tzinfo is None:
            raise ValueError
    except ValueError as error:
        raise DiscoveryError(f"{repository}: релиз не содержит корректную дату публикации.") from error
    if not match:
        raise DiscoveryError(f"{repository}: некорректный тег стабильного релиза {tag!r}.")
    return match.group(1), tag


def discover(client: Client, *, base_commit: str, dry_run: bool = False,
             repository_root: Path = ROOT) -> Candidate:
    if not isinstance(base_commit, str) or not SHA.fullmatch(base_commit):
        raise DiscoveryError("Base commit должен быть полным Git SHA.")
    validate_state_ebuilds(repository_root)
    open_pr = client.open_automation_pr()
    if open_pr is not None:
        return Candidate("open-pr", base_commit, open_pr=open_pr, dry_run=dry_run)
    state = read_state(repository_root)
    pair, tags, changes = {}, {}, {}
    for package, repository in UPSTREAM_REPOS.items():
        old = getattr(state.current, package)
        previous = getattr(state.previous, package) if state.previous else None
        releases = client.release_tags(repository)
        new = old
        if releases:
            latest = max(releases, key=version_order)
            # Проверяем и хранимые версии: новый релиз не должен скрыть перенос старого тега.
            relevant = {latest, old.version}
            if previous:
                relevant.add(previous.version)
            for version in sorted(relevant & releases.keys(), key=version_order):
                tag = releases[version]
                sha = client.tag_sha(repository, tag)
                if not isinstance(sha, str) or not SHA.fullmatch(sha):
                    raise DiscoveryError(f"{repository}: {tag} не разрешился в полный commit SHA.")
                for accepted in (old, previous):
                    if accepted and accepted.version == version and accepted.sha != sha:
                        raise DiscoveryError(f"Конфликт {repository} {version}: принятый SHA {accepted.sha}, новый SHA {sha}.")
                if version == latest:
                    source = client.content(repository, "VERSION", sha).strip()
                    if source != version:
                        raise DiscoveryError(f"{repository}: тег {tag} не совпадает с версией исходников {source!r} ({sha}).")
                    if version_order(version) > version_order(old.version):
                        new = Package(version, sha)
            if new.version in releases:
                tags[package] = releases[new.version]
        check_release_update(package, old, new, previous)
        pair[package] = asdict(new)
    if pair == asdict(state.current):
        return Candidate("up-to-date", base_commit, dry_run=dry_run)
    for package, repository in UPSTREAM_REPOS.items():
        old_sha = getattr(state.current, package).sha
        new_sha = pair[package]["sha"]
        for path in PACKAGING_FILES:
            old_blob = client.file_sha(repository, path, old_sha)
            new_blob = client.file_sha(repository, path, new_sha) if new_sha != old_sha else old_blob
            changes[f"{repository}/{path}"] = {"old": old_blob or "absent", "new": new_blob or "absent"}
    return Candidate("candidate", base_commit, pair, changes, tags, dry_run=dry_run)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-commit")
    parser.add_argument("--result-json", type=Path)
    parser.add_argument("--summary", type=Path)
    parser.add_argument("--github-output", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--assert-no-open-pr", action="store_true")
    args = parser.parse_args()
    try:
        client = GitHubClient(os.environ.get("GH_TOKEN"))
        if args.assert_no_open_pr:
            if client.open_automation_pr() is not None:
                raise DiscoveryError("Открыт automation PR; публикация отменена.")
            return 0
        if not args.base_commit or args.result_json is None:
            parser.error("--base-commit и --result-json необходимы для discovery.")
        result = discover(client, base_commit=args.base_commit, dry_run=args.dry_run)
        payload = asdict(result)
        args.result_json.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        if args.summary:
            lines = ["## Umbriel release discovery", "", f"- Результат: `{result.outcome}`"]
            if result.dry_run:
                lines.append("- Режим: `dry_run`.")
            if result.pair:
                for name, package in result.pair.items():
                    lines.append(f"- {name}: `{package['version']}` / `{package['sha']}`")
            args.summary.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if args.github_output:
            args.github_output.write_text(
                f"outcome={result.outcome}\nhas_candidate={'true' if result.pair else 'false'}\n"
                f"discovery={json.dumps(payload, separators=(',', ':'))}\n", encoding="utf-8")
        print(f"Watcher result: {result.outcome}.")
        return 0
    except (DiscoveryError, PolicyError) as error:
        print(f"Watcher error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
