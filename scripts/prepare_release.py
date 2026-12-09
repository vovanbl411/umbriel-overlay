#!/usr/bin/env python3
"""Prepare a SHA-pinned pair in a disposable checkout of an exact commit."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zlib
from pathlib import Path

from overlay_policy import (PACKAGING_FILES, Package, Pair, PolicyError, SHA, State, UPSTREAM_REPOS,
                            check_release_update, ebuild_path, pair_payload, read_state, state_payload,
                            supported_version, update_readmes, validate_state_ebuilds)
from watch_release import DiscoveryError, GitHubClient


class PrepareError(PolicyError):
    pass


def candidate_pair(payload: object) -> Pair:
    if not isinstance(payload, dict) or not isinstance(payload.get("pair"), dict):
        raise PrepareError("Discovery не передал пару кандидата.")
    try:
        um, portal = payload["pair"]["umbriel"], payload["pair"]["portal"]
        pair = Pair(Package(um["version"], um["sha"]), Package(portal["version"], portal["sha"]))
    except (KeyError, TypeError) as error:
        raise PrepareError("Некорректная пара кандидата.") from error
    for name in ("umbriel", "portal"):
        package = getattr(pair, name)
        if not isinstance(package.version, str) or not supported_version(name, package.version):
            raise PrepareError(f"Некорректная версия кандидата {name}: {package.version!r}.")
        if not isinstance(package.sha, str) or not SHA.fullmatch(package.sha):
            raise PrepareError(f"Некорректный полный SHA кандидата {name}.")
    return pair

def rotate(root: Path, candidate: Pair, *, dry_run: bool = False) -> dict[str, object]:
    """Собрать новую пару, сохранить прошлую current и удалить legacy ebuilds."""
    old = read_state(root)
    validate_state_ebuilds(root)
    if candidate == old.current:
        return {"outcome": "up-to-date", "current": pair_payload(old.current), "previous": None, "removed": None}
    for package in ("umbriel", "portal"):
        new = getattr(candidate, package)
        old_package = getattr(old.current, package)
        previous = getattr(old.previous, package) if old.previous else None
        if not SHA.fullmatch(new.sha):
            raise PrepareError(f"Некорректный полный SHA кандидата {package}.")
        check_release_update(package, old_package, new, previous)
        target = root / ebuild_path(package, new.version)
        if new.version != old_package.version and target.exists():
            raise PrepareError(f"Ebuild кандидата уже существует: {target.name}.")
    if dry_run:
        return {"outcome": "dry-run", "current": pair_payload(candidate),
                "previous": pair_payload(old.current),
                "removed": None if old.previous is None else pair_payload(old.previous),
                "portal_reused": candidate.portal == old.current.portal}

    keep = State(candidate, old.current)
    # Подготовка идёт в отдельной копии workspace; состояние и каталог файлов
    # попадают в handoff только целиком после проверки всех ebuild и ссылок.
    sources = {
        "umbriel": root / ebuild_path("umbriel", old.current.umbriel.version),
        "portal": root / ebuild_path("portal", old.current.portal.version),
    }
    targets = {
        "umbriel": root / ebuild_path("umbriel", candidate.umbriel.version),
        "portal": root / ebuild_path("portal", candidate.portal.version),
    }
    for package in ("umbriel", "portal"):
        if targets[package] == sources[package]:
            continue
        text = sources[package].read_text(encoding="utf-8")
        replaced, count = re.subn(r'MY_COMMIT="[0-9a-f]{40}"', f'MY_COMMIT="{getattr(candidate, package).sha}"', text)
        if count != 1:
            raise PrepareError(f"В {sources[package].name} ожидалось одно поле MY_COMMIT.")
        targets[package].write_text(replaced, encoding="utf-8")
    for package, directory in (("umbriel", root / "gui-wm/umbriel"),
                               ("portal", root / "gui-libs/xdg-desktop-portal-umbriel")):
        keep_versions = {getattr(pair, package).version for pair in (keep.current, keep.previous) if pair}
        for path in directory.glob("*.ebuild"):
            if not any(path.name == Path(ebuild_path(package, version)).name for version in keep_versions):
                path.unlink()
    state_path = root / "automation/accepted-pairs.json"
    state_path.write_text(json.dumps(state_payload(keep), indent=2) + "\n", encoding="utf-8")
    update_readmes(root, keep)
    validate_state_ebuilds(root)
    return {"outcome": "prepared", "current": pair_payload(candidate),
            "previous": pair_payload(old.current),
            "removed": None if old.previous is None else pair_payload(old.previous),
            "portal_reused": candidate.portal == old.current.portal}


# Проверка архива адаптирована из закреплённого эталона Noctalia.
def verify_git_archive(path: Path, commit: str) -> None:
    """Read the whole gzip and tar before accepting Git's early commit-ID result."""
    try:
        with tempfile.TemporaryFile() as tar, gzip.open(path, "rb") as compressed:
            shutil.copyfileobj(compressed, tar)
            tar.seek(0)
            with tarfile.open(fileobj=tar, mode="r:") as archive:
                initial_comment = archive.pax_headers.get("comment")
                for _member in archive:
                    pass
                final_comment = archive.pax_headers.get("comment")
                tar.seek(archive.offset)
                # tarfile может остановиться на ошибке заголовка; требуем конец tar
                # и только нулевое дополнение после последней записи.
                if tar.read(1024) != bytes(1024) or any(
                    any(block) for block in iter(lambda: tar.read(65536), b"")
                ):
                    raise PrepareError("Source tar is incomplete or has invalid trailing data.")
            tar.seek(0)
            # Git читает только начало архива; seekable-файл предотвращает SIGPIPE.
            result = subprocess.run(
                ["git", "get-tar-commit-id"], stdin=tar, capture_output=True, check=False
            )
    except (EOFError, OSError, tarfile.TarError, zlib.error) as error:
        raise PrepareError("Source gzip/tar integrity check failed.") from error
    if (
        result.returncode or result.stdout != (commit + "\n").encode("ascii")
        or initial_comment != commit or final_comment != commit
    ):
        raise PrepareError("Source tar commit ID is missing, malformed or different from discovery.")

def git(root: Path, *args: str) -> bytes:
    return subprocess.run(['git', '-C', str(root), *args], check=True,
                          capture_output=True).stdout


def integrity(path: Path) -> dict:
    with path.open('rb') as stream:
        size = os.fstat(stream.fileno()).st_size
        hashes = {}
        for name in ('blake2b', 'sha512'):
            stream.seek(0)
            hashes[name] = hashlib.file_digest(stream, name).hexdigest()
    return {'size': size, **hashes}


def distfile(name: str, package) -> str:
    if name == 'umbriel':
        return f'umbriel-{package.sha}.tar.gz'
    return f'xdg-desktop-portal-umbriel-{package.version}.tar.gz'


def download_source(name: str, package, path: Path) -> dict:
    repository = UPSTREAM_REPOS[name]
    url = f'https://github.com/{repository}/archive/{package.sha}.tar.gz'
    result = subprocess.run(
        ['curl', '--disable', '--fail', '--silent', '--show-error', '--location',
         '--max-redirs', '3', '--proto', '=https', '--proto-redir', '=https',
         '--max-time', '180', '--output', str(path), '--write-out', '%{url_effective}', url],
        check=True, capture_output=True, text=True,
    )
    if result.stdout not in {url, f'https://codeload.github.com/{repository}/tar.gz/{package.sha}'}:
        raise PrepareError('Unexpected source archive redirect.')
    verify_git_archive(path, package.sha)
    return integrity(path)


def manifest_entries(data: str) -> dict[str, list[str]]:
    result = {}
    for line in data.splitlines():
        fields = line.split()
        if (len(fields) != 7 or fields[0] != 'DIST' or fields[1] in result
                or not fields[2].isdigit() or int(fields[2]) <= 0
                or fields[3] != 'BLAKE2B' or fields[5] != 'SHA512'
                or any(len(fields[i]) != 128 or any(c not in '0123456789abcdef' for c in fields[i]) for i in (4, 6))):
            raise PrepareError('Invalid Manifest entry.')
        result[fields[1]] = fields
    return result


def verify_manifests(workspace: Path, files: dict[str, dict]) -> None:
    state = read_state(workspace)
    for name in UPSTREAM_REPOS:
        directory = Path(ebuild_path(name, getattr(state.current, name).version)).parent
        actual = manifest_entries((workspace / directory / 'Manifest').read_text())
        original = manifest_entries(git(workspace, 'show', f'HEAD:{directory}/Manifest').decode())
        expected = {distfile(name, getattr(pair, name)) for pair in (state.current, state.previous) if pair}
        if set(actual) != expected:
            raise PrepareError(f'Unexpected Manifest distfiles for {name}.')
        for filename, fields in actual.items():
            entry = files[filename]
            if fields != ['DIST', filename, str(entry['size']), 'BLAKE2B', entry['blake2b'], 'SHA512', entry['sha512']]:
                raise PrepareError(f'Manifest differs from verified archive: {filename}.')
            if filename in original and fields != original[filename]:
                raise PrepareError(f'Accepted distfile changed: {filename}.')


def verify_sources(client: GitHubClient, candidate, base_state, tags: dict, changes: object) -> None:
    for name, repo in UPSTREAM_REPOS.items():
        new, old = getattr(candidate, name), getattr(base_state.current, name)
        if new == old:
            continue
        tag = tags.get(name)
        if not isinstance(tag, str) or tag not in (new.version, 'v' + new.version):
            raise PrepareError(f'Missing release tag for {name}.')
        releases = client.release_tags(repo)
        if releases.get(new.version) != tag or client.tag_sha(repo, tag) != new.sha:
            raise PrepareError(f'Release identity changed for {name}.')
        if client.content(repo, 'VERSION', new.sha).strip() != new.version:
            raise PrepareError(f'VERSION differs from release for {name}.')
    expected = {}
    for name, repo in UPSTREAM_REPOS.items():
        old, new = getattr(base_state.current, name), getattr(candidate, name)
        for path in PACKAGING_FILES:
            before = client.file_sha(repo, path, old.sha)
            after = client.file_sha(repo, path, new.sha) if new.sha != old.sha else before
            expected[f'{repo}/{path}'] = {'old': before or 'absent', 'new': after or 'absent'}
    if changes != expected:
        raise PrepareError('Upstream packaging identities differ from discovery.')


def validate_candidate_paths(workspace: Path, before, after) -> None:
    allowed = {'README.md', 'README.en.md', 'automation/accepted-pairs.json'}
    for name in UPSTREAM_REPOS:
        for pair in (before.current, before.previous, after.current, after.previous):
            if pair:
                allowed.add(ebuild_path(name, getattr(pair, name).version))
        directory = Path(ebuild_path(name, getattr(after.current, name).version)).parent
        allowed.add(str(directory / 'Manifest'))
        for pair in (after.current, after.previous):
            if pair is None:
                continue
            package = getattr(pair, name)
            path = workspace / ebuild_path(name, package.version)
            lines = path.read_text().splitlines()
            uri = ('SRC_URI="https://github.com/' + UPSTREAM_REPOS[name]
                   + '/archive/${MY_COMMIT}.tar.gz -> '
                   + ('${PN}-${MY_COMMIT}.tar.gz' if name == 'umbriel' else '${P}.tar.gz') + '"')
            if ([line for line in lines if line.startswith('SRC_URI=')] != [uri]
                    or [line for line in lines if line.startswith('MY_COMMIT=')] != [f'MY_COMMIT="{package.sha}"']):
                raise PrepareError(f'Unexpected SHA-based source in {path.name}.')
    changes = git(workspace, 'status', '--porcelain', '--no-renames', '-z', '--untracked-files=all',
                  '--', '.', ':(exclude)metadata/md5-cache/**').split(b'\0')
    for entry in filter(None, changes):
        if entry[:2] in (b'??', b' M', b'M ', b'MM', b' D', b'D ', b'A ', b' A'):
            path = entry[3:].decode()
            if path in allowed:
                target = workspace / path
                if not target.exists() or (target.is_file() and not target.is_symlink()):
                    continue
        raise PrepareError(f'Unexpected candidate change: {entry!r}.')


def validate_resolver(workspace: Path) -> None:
    """Use the existing pinned Gentoo validation environment without credentials."""
    portage = 'gentoo/portage@sha256:ce69e5b771bfe9404731e846b835346c34f2c82817ac3626f13af198689a1961'
    stage3 = 'gentoo/stage3@sha256:d8536e52677e3efe4caf048ca588bc685bc2d24d7fdfc882de1cdc6d38c81d96'
    # Контейнер получает только проверенный checkout и distfiles; токены не передаются.
    script = r"""
import json, sys
from pathlib import Path
sys.path.insert(0, '/overlay/scripts')
repos = Path('/etc/portage/repos.conf')
repos.mkdir(parents=True, exist_ok=True)
(repos / 'gentoo.conf').write_text('[gentoo]\nlocation = /var/db/repos/gentoo\nauto-sync = no\n')
(repos / 'umbriel-overlay.conf').write_text('[umbriel-overlay]\nlocation = /overlay\nmasters = gentoo\nauto-sync = no\n')
import gentoo_validate as validation
from portage.versions import vercmp
state = json.loads(Path('/overlay/automation/accepted-pairs.json').read_text())
for name in ('umbriel', 'portal'):
    old, new = state['previous'][name], state['current'][name]
    if old != new and vercmp(new['version'], old['version']) <= 0:
        raise SystemExit('Portage version ordering failed for ' + name)
validation.configure_candidate_keywords(state)
import subprocess
subprocess.run(['emerge', '-pv', '=gui-wm/umbriel-' + state['current']['umbriel']['version'],
                '=gui-libs/xdg-desktop-portal-umbriel-' + state['current']['portal']['version']], check=True)
"""
    container = subprocess.run(['docker', 'create', '--pull=never', portage, '/bin/true'],
                               check=True, capture_output=True, text=True).stdout.strip()
    if not container or any(c not in '0123456789abcdef' for c in container):
        raise PrepareError('Invalid temporary Portage container ID.')
    try:
        subprocess.run(['docker', 'run', '--rm', '--pull=never', '--network=none',
                        '--volumes-from', container,
                        '--mount', f'type=bind,src={workspace},dst=/overlay,readonly',
                        stage3, 'python3', '-c', script], check=True)
    finally:
        subprocess.run(['docker', 'rm', container], check=True, capture_output=True)



def prepare(root: Path, base: str, watched: dict, output: Path, *, dry_run: bool) -> dict:
    if not SHA.fullmatch(base) or git(root, 'rev-parse', 'HEAD').decode().strip() != base:
        raise PrepareError('Checkout HEAD does not match the exact base commit.')
    if watched.get('base_commit') != base or watched.get('outcome') != 'candidate':
        raise PrepareError('Discovery result does not identify a candidate for this base.')
    if output.resolve().is_relative_to(root.resolve()):
        raise PrepareError('Output must be outside the source checkout.')
    if output.exists():
        raise PrepareError('Output already exists.')
    pair = candidate_pair(watched)
    tags = watched.get('release_tags')
    if not isinstance(tags, dict):
        raise PrepareError('Missing release tags.')
    client = GitHubClient(os.environ.get('GH_TOKEN'))
    if client.open_automation_pr() is not None:
        raise PrepareError('An automation PR is already open.')
    with tempfile.TemporaryDirectory(prefix='umbriel-prepare-') as tmp:
        temp = Path(tmp)
        workspace = temp / 'workspace'
        subprocess.run(['git', 'clone', '--no-local', '--no-checkout', str(root.resolve()), str(workspace)],
                       check=True, capture_output=True)
        git(workspace, 'remote', 'remove', 'origin')
        git(workspace, 'checkout', '--detach', base)
        if git(workspace, 'rev-parse', 'HEAD').decode().strip() != base or git(workspace, 'status', '--porcelain'):
            raise PrepareError('Cannot establish a clean base checkout.')
        validate_state_ebuilds(workspace, strict=True)
        base_state = read_state(workspace)
        verify_sources(client, pair, base_state, tags, watched.get('packaging_changes'))
        effective_dry_run = dry_run or watched.get('dry_run') is True
        rotation = rotate(workspace, pair, dry_run=effective_dry_run)
        if rotation['outcome'] == 'up-to-date':
            return rotation
        if effective_dry_run:
            return rotation
        validate_candidate_paths(workspace, base_state, read_state(workspace))
        git(workspace, 'add', '-A', '--', '.', ':(exclude)metadata/md5-cache/**')
        rotation_tree = git(workspace, 'write-tree').decode().strip()
        distdir = temp / 'distfiles'
        distdir.mkdir()
        state = read_state(workspace)
        archives = {}
        for name in UPSTREAM_REPOS:
            for accepted in (state.current, state.previous):
                if accepted is None:
                    continue
                package = getattr(accepted, name)
                filename = distfile(name, package)
                if filename not in archives:
                    archives[filename] = download_source(name, package, distdir / filename)
        # Инструменты Gentoo не получают GitHub token.
        env = {key: os.environ[key] for key in ('PATH', 'HOME', 'USER', 'LANG', 'LC_ALL', 'TMPDIR') if key in os.environ}
        subprocess.run(['pmaint', 'sync', '--import-masters', '.'], cwd=workspace, env=env, check=True)
        subprocess.run(['pkgdev', 'manifest', '--distdir', str(distdir),
                        'gui-wm/umbriel', 'gui-libs/xdg-desktop-portal-umbriel'], cwd=workspace, env=env, check=True)
        subprocess.run(['pkgcheck', 'scan', 'gui-wm/umbriel',
                        'gui-libs/xdg-desktop-portal-umbriel', '--exit'], cwd=workspace, env=env, check=True)
        for filename, expected in archives.items():
            if integrity(distdir / filename) != expected:
                raise PrepareError(f'Distfile changed during validation: {filename}.')
        verify_manifests(workspace, archives)
        changes = git(workspace, 'diff', '--name-only', rotation_tree, '--', '.',
                      ':(exclude)gui-wm/umbriel/Manifest', ':(exclude)gui-libs/xdg-desktop-portal-umbriel/Manifest',
                      ':(exclude)metadata/md5-cache/**')
        if changes:
            raise PrepareError('Validation changed files outside the Manifests.')
        validate_state_ebuilds(workspace, strict=True)
        validate_candidate_paths(workspace, base_state, state)
        git(workspace, 'add', '-A', '--', '.', ':(exclude)metadata/md5-cache/**')
        git(workspace, 'diff', '--cached', '--check')
        for entry in git(workspace, 'diff', '--cached', '--no-renames', '--name-only', '-z').split(b'\0'):
            if not entry:
                continue
            path = entry.decode()
            staged = git(workspace, 'ls-files', '--stage', '--', path)
            if staged and not staged.startswith(b'100644 '):
                raise PrepareError(f'Unexpected candidate file mode: {path}.')
        tree = git(workspace, 'write-tree').decode().strip()
        patch = git(workspace, 'diff', '--cached', '--binary', '--full-index', '--no-renames', '--no-ext-diff', '--no-textconv')
        # Без успешного resolver нельзя передавать patch на публикацию.
        validate_resolver(workspace)
        output.mkdir(parents=True)
        (output / 'candidate.patch').write_bytes(patch)
        evidence = {'base': base, 'tree': tree, 'run': os.environ.get('GITHUB_RUN_ID', ''),
                    'attempt': os.environ.get('GITHUB_RUN_ATTEMPT', ''), 'pair': pair_payload(pair),
                    'release_tags': tags, 'packaging_changes': watched.get('packaging_changes'),
                    'archives': archives, 'resolver': 'passed'}
        (output / 'release.json').write_text(json.dumps(evidence, indent=2) + '\n')
        return {'outcome': 'prepared', 'tree': tree, 'resolver': 'passed'}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--repository-root', type=Path, default=Path.cwd())
    parser.add_argument('--base-commit', required=True)
    parser.add_argument('--watch-result', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    try:
        watched = json.loads(args.watch_result.read_text())
        print(json.dumps(prepare(args.repository_root, args.base_commit, watched, args.output, dry_run=args.dry_run)))
        return 0
    except (OSError, ValueError, TypeError, KeyError, PolicyError, DiscoveryError, subprocess.SubprocessError) as error:
        print(f'Prepare failed: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
