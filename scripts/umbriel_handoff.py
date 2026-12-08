#!/usr/bin/env python3
"""Собрать, проверить и применить ограниченный artifact для Draft PR."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import stat
import sys
from pathlib import Path
from zipfile import BadZipFile, ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_policy import (  # noqa: E402
    PACKAGING_FILES, README_FILES, RELEASE_TAG, SHA, UPSTREAM_REPOS,
    PolicyError, State, check_release_update, ebuild_path, pair_payload, read_state,
    supported_version, update_readme_text, validate_state_ebuilds,
)

SCHEMA = 2
MAX_SIZE = 5 * 1024 * 1024
MANIFESTS = ("gui-wm/umbriel/Manifest", "gui-libs/xdg-desktop-portal-umbriel/Manifest")
PACKAGING_PATHS = frozenset(f"{repo}/{path}" for repo in UPSTREAM_REPOS.values() for path in PACKAGING_FILES)


class HandoffError(PolicyError):
    """Artifact не соответствует allowlist или ожидаемому base commit."""


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise HandoffError(f"handoff содержит повторяющееся поле {key!r}.")
        result[key] = value
    return result


def _allowed_overlay_files(state_root: Path) -> set[str]:
    state = read_state(state_root)
    paths = {*README_FILES, "automation/accepted-pairs.json", *MANIFESTS}
    for pair in (state.current, state.previous):
        if pair:
            paths.update((ebuild_path("umbriel", pair.umbriel.version), ebuild_path("portal", pair.portal.version)))
    return paths


def _validate_tree(root: Path) -> set[str]:
    if not root.is_dir() or root.is_symlink():
        raise HandoffError("Artifact overlay должен быть обычным каталогом.")
    actual: set[str] = set()
    for path in root.rglob("*"):
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            continue
        if not stat.S_ISREG(mode) or path.is_symlink() or path.stat().st_size > MAX_SIZE:
            raise HandoffError(f"Artifact содержит небезопасный файл: {path.relative_to(root)}.")
        actual.add(path.relative_to(root).as_posix())
    return actual


def unpack(download: Path, destination: Path, expected_digest: str) -> None:
    files = list(download.iterdir())
    if len(files) != 1 or files[0].is_symlink() or not files[0].is_file():
        raise HandoffError("Ожидался один обычный файл artifact.")
    with files[0].open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected_digest:
            raise HandoffError("SHA-256 скачанного artifact не совпадает с результатом prepare.")
        stream.seek(0)
        try:
            with ZipFile(stream) as archive:
                entries = archive.infolist()
                if len(entries) > 20:
                    raise HandoffError("Artifact содержит слишком много записей.")
                names: set[str] = set()
                for entry in entries:
                    name = entry.orig_filename
                    parts = name.split("/")
                    mode = stat.S_IFMT(entry.external_attr >> 16)
                    if (name in names or "\\" in name or "\0" in name
                            or any(part in {"", ".", ".."} for part in parts)
                            or mode not in {0, stat.S_IFREG} or entry.file_size > MAX_SIZE
                            or (name != "handoff.json" and parts[0] != "overlay")):
                        raise HandoffError(f"Недопустимая запись в artifact: {name!r}.")
                    names.add(name)
                # Извлекаем только обычные файлы в новый каталог вне checkout.
                destination.mkdir()
                for entry in entries:
                    path = destination / entry.filename
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(entry) as source, path.open("xb") as target:
                        shutil.copyfileobj(source, target)
        except BadZipFile as error:
            raise HandoffError("Не удалось прочитать ZIP artifact.") from error
    validate(destination)


def create(repository_root: Path, destination: Path, *, base_commit: str,
           packaging_changes: dict[str, dict[str, str]], release_tags: dict[str, str],
           removed_pair: object = None) -> None:
    repository_root = repository_root.resolve()
    validate_state_ebuilds(repository_root)
    if not SHA.fullmatch(base_commit):
        raise HandoffError("base commit должен быть полным Git SHA.")
    allowed = _allowed_overlay_files(repository_root)
    if destination.exists():
        shutil.rmtree(destination)
    overlay = destination / "overlay"
    for relative in sorted(allowed):
        source = repository_root / relative
        if source.resolve() != source or not source.is_file():
            raise HandoffError(f"Ожидался обычный файл кандидата: {relative}.")
        target = overlay / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    metadata = {"schema_version": SCHEMA, "base_commit": base_commit,
                "packaging_changes": packaging_changes, "release_tags": release_tags, "removed_pair": removed_pair}
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "handoff.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    validate(destination)


def validate(artifact: Path) -> tuple[Path, dict[str, object]]:
    if artifact.is_symlink() or not artifact.is_dir():
        raise HandoffError("Корень artifact должен быть обычным каталогом.")
    if {item.name for item in artifact.iterdir()} != {"handoff.json", "overlay"}:
        raise HandoffError("Artifact содержит неожиданные корневые файлы.")
    metadata_path = artifact / "handoff.json"
    if metadata_path.is_symlink() or not metadata_path.is_file() or metadata_path.stat().st_size > MAX_SIZE:
        raise HandoffError("В artifact отсутствует корректный handoff.json.")
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise HandoffError("Не удалось прочитать handoff.json.") from error
    if not isinstance(metadata, dict) or set(metadata) != {"schema_version", "base_commit", "packaging_changes", "release_tags", "removed_pair"}:
        raise HandoffError("handoff.json содержит неожиданные поля.")
    if type(metadata["schema_version"]) is not int or metadata["schema_version"] != SCHEMA:
        raise HandoffError("Неподдерживаемая схема handoff artifact.")
    if not isinstance(metadata["base_commit"], str) or not SHA.fullmatch(metadata["base_commit"]):
        raise HandoffError("base_commit в artifact некорректен.")
    changes = metadata["packaging_changes"]
    if not isinstance(changes, dict) or set(changes) != PACKAGING_PATHS or any(
        not isinstance(values, dict) or set(values) != {"old", "new"}
        or any(not isinstance(value, str) or value not in {"absent"} and not SHA.fullmatch(value) for value in values.values())
        for path, values in changes.items()
    ):
        raise HandoffError("Список изменений upstream packaging files некорректен.")
    removed_pair = metadata["removed_pair"]
    if removed_pair is not None:
        if not isinstance(removed_pair, dict) or set(removed_pair) != {"umbriel", "portal"}:
            raise HandoffError("Удаляемая fallback-пара в handoff некорректна.")
        for package in UPSTREAM_REPOS:
            item = removed_pair[package]
            if (not isinstance(item, dict) or set(item) != {"version", "sha"}
                    or not isinstance(item["version"], str) or not supported_version(package, item["version"])
                    or not isinstance(item["sha"], str) or not SHA.fullmatch(item["sha"])):
                raise HandoffError("Удаляемая fallback-пара содержит неверную версию или SHA.")
    overlay = artifact / "overlay"
    actual = _validate_tree(overlay)
    expected = _allowed_overlay_files(overlay)
    if actual != expected:
        raise HandoffError("Состав artifact не совпадает с allowlist принятой пары.")
    validate_state_ebuilds(overlay)
    state = read_state(overlay)
    tags = metadata["release_tags"]
    if state.previous is None or not isinstance(tags, dict) or set(tags) - UPSTREAM_REPOS.keys():
        raise HandoffError("Некорректная ротация или список тегов релизов в artifact.")
    for package in UPSTREAM_REPOS:
        old, new = getattr(state.previous, package), getattr(state.current, package)
        check_release_update(package, old, new, None)
        if package not in tags and old == new:
            continue
        tag = tags.get(package)
        match = RELEASE_TAG.fullmatch(tag) if isinstance(tag, str) else None
        if not match or match.group(1) != new.version:
            raise HandoffError(f"В artifact отсутствует корректный тег релиза {package} {new.version}.")
    return overlay, metadata


def expected_diff(repository_root: Path, overlay_root: Path) -> set[str]:
    expected = _allowed_overlay_files(overlay_root)
    # В diff входят также удаления старых или исторических ebuilds. Любые
    # прочие файлы пакетов и репозитория остаются вне допустимой зоны записи.
    package_dirs = ("gui-wm/umbriel", "gui-libs/xdg-desktop-portal-umbriel")
    import subprocess

    for directory in package_dirs:
        current = repository_root / directory
        keep = {Path(path).name for path in expected if path.startswith(directory + "/") and path.endswith(".ebuild")}
        if (repository_root / ".git").exists():
            # Только base index подтверждает, что ebuild должен удалиться; новые посторонние файлы не разрешаем.
            tracked = subprocess.run(["git", "ls-files", "--", directory], cwd=repository_root,
                                     check=True, capture_output=True, text=True).stdout.splitlines()
            expected.update(path for path in tracked
                            if path.endswith(".ebuild") and Path(path).name not in keep)
        elif current.exists():
            # Fixture-копии без Git index используют доступные файлы как приближение base tree.
            for path in current.glob("*.ebuild"):
                if path.name not in keep:
                    expected.add(path.relative_to(repository_root).as_posix())
    return expected


def _check_readme_blocks(base_readmes: dict[str, str], overlay_root: Path,
                         state: State) -> None:
    """Разрешить в обоих README только таблицу, полученную из state."""
    # Сравнение полного текста с base защищает allowlist от превращения в
    # разрешение произвольно редактировать пользовательскую документацию.
    for filename, language in README_FILES.items():
        try:
            expected = update_readme_text(base_readmes[filename], state, language, filename)
            actual = (overlay_root / filename).read_text(encoding="utf-8")
        except (KeyError, OSError, PolicyError) as error:
            raise HandoffError(f"Не удалось проверить блок таблицы в {filename}.") from error
        if actual != expected:
            raise HandoffError(f"{filename} содержит изменения вне выделенного блока таблицы.")


def apply(artifact: Path, repository_root: Path, *, expected_base: str,
          actual_base: str) -> set[str]:
    overlay, metadata = validate(artifact)
    if not SHA.fullmatch(expected_base) or not SHA.fullmatch(actual_base) or expected_base != actual_base:
        raise HandoffError("Base commit изменился; publication остановлена, нужен новый prepare run.")
    if metadata["base_commit"] != expected_base:
        raise HandoffError("Artifact подготовлен от другого base commit.")
    source_state = read_state(repository_root)
    target_state = read_state(overlay)
    if target_state.previous != source_state.current:
        raise HandoffError("Пара artifact не является ротацией текущего состояния base commit.")
    expected_removed = None if source_state.previous is None else pair_payload(source_state.previous)
    if metadata["removed_pair"] != expected_removed:
        raise HandoffError("Удаляемая fallback-пара не совпадает с состоянием base commit.")
    for package in ("umbriel", "portal"):
        previous_path = ebuild_path(package, getattr(target_state.previous, package).version)
        if (overlay / previous_path).read_bytes() != (repository_root / previous_path).read_bytes():
            raise HandoffError(f"Fallback ebuild изменён в artifact: {Path(previous_path).name}.")
    # Publish не доверяет изменённым контейнером ebuild: новый вариант обязан
    # совпадать с принятой заготовкой, где заменён ровно один закреплённый SHA.
    for package in ("umbriel", "portal"):
        old = getattr(source_state.current, package)
        new = getattr(target_state.current, package)
        previous = getattr(source_state.previous, package) if source_state.previous else None
        check_release_update(package, old, new, previous)
        if new == old:
            continue
        if (repository_root / ebuild_path(package, new.version)).exists():
            raise HandoffError(f"Ebuild кандидата уже существует: {package} {new.version}.")
        source_path = repository_root / ebuild_path(package, old.version)
        target_path = overlay / ebuild_path(package, new.version)
        source_text = source_path.read_text(encoding="utf-8")
        replacement, count = re.subn(r'MY_COMMIT="[0-9a-f]{40}"',
                                     f'MY_COMMIT="{new.sha}"', source_text)
        if count != 1 or replacement != target_path.read_text(encoding="utf-8"):
            raise HandoffError(f"Кандидатный ebuild {target_path.name} отличается от разрешённой SHA-замены.")
    original_readmes = {
        filename: (repository_root / filename).read_text(encoding="utf-8")
        for filename in README_FILES
    }
    _check_readme_blocks(original_readmes, overlay, target_state)
    allow = expected_diff(repository_root, overlay)
    for directory in (repository_root / "gui-wm/umbriel", repository_root / "gui-libs/xdg-desktop-portal-umbriel"):
        for path in directory.glob("*.ebuild"):
            if path.relative_to(repository_root).as_posix() in allow and path.name not in {
                Path(item).name for item in _allowed_overlay_files(overlay) if item.startswith(path.parent.relative_to(repository_root).as_posix() + "/")
            }:
                path.unlink()
    for relative in sorted(_allowed_overlay_files(overlay)):
        source, target = overlay / relative, repository_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    validate_state_ebuilds(repository_root)
    return allow


def verify_diff(artifact: Path, repository_root: Path) -> None:
    overlay, _ = validate(artifact)
    target_state = read_state(overlay)
    allowed = expected_diff(repository_root, overlay)
    import subprocess
    tracked = subprocess.run(["git", "diff", "HEAD", "--name-only"], cwd=repository_root,
                             check=True, capture_output=True, text=True).stdout.splitlines()
    untracked = subprocess.run(["git", "ls-files", "--others", "--exclude-standard"],
                               cwd=repository_root, check=True, capture_output=True, text=True).stdout.splitlines()
    actual = set(tracked) | set(untracked)
    unexpected = actual - allowed
    if unexpected:
        raise HandoffError("Diff содержит файлы вне allowlist: " + ", ".join(sorted(unexpected)))
    candidate_files = _allowed_overlay_files(overlay)
    base_readmes = {}
    for filename in README_FILES:
        try:
            base_readmes[filename] = subprocess.run(
                ["git", "show", f"HEAD:{filename}"], cwd=repository_root,
                check=True, capture_output=True, text=True,
            ).stdout
        except subprocess.CalledProcessError as error:
            raise HandoffError(f"Не удалось прочитать {filename} из base commit.") from error
    _check_readme_blocks(base_readmes, overlay, target_state)
    _check_readme_blocks(base_readmes, repository_root, target_state)
    for relative in candidate_files:
        target = repository_root / relative
        if target.is_symlink() or not target.is_file() or target.read_bytes() != (overlay / relative).read_bytes():
            raise HandoffError(f"Итоговый файл {relative} отличается от artifact.")
    if any((repository_root / relative).exists() or (repository_root / relative).is_symlink()
           for relative in allowed - candidate_files):
        raise HandoffError("В рабочей копии остались ebuild вне двух пар кандидата.")
    required = {*README_FILES, "automation/accepted-pairs.json"}
    for package, manifest in zip(UPSTREAM_REPOS, MANIFESTS):
        old, new = getattr(target_state.previous, package), getattr(target_state.current, package)
        if new != old:
            required.add(ebuild_path(package, new.version))
            # Umbriel именует архив по SHA; при совпадении SHA DIST может не меняться.
            if package == "portal" or new.sha != old.sha:
                required.add(manifest)
    if not required.issubset(actual):
        raise HandoffError("В diff отсутствуют обязательные README, state или Manifest.")


def write_pr_request(artifact: Path, request_path: Path, branch: str, *, run_url: str | None = None) -> None:
    overlay, metadata = validate(artifact)
    state = read_state(overlay)
    current, previous = state.current, state.previous
    if previous is None:
        raise HandoffError("Draft PR требует предыдущую пару в состоянии ротации.")
    expected_branch = f"automation/umbriel-release-{current.umbriel.sha[:12]}-{current.portal.sha[:12]}"
    if branch != expected_branch:
        raise HandoffError("Branch PR не соответствует SHA подготовленного кандидата.")
    labels = {"umbriel": "Umbriel", "portal": "Portal"}
    updates = []
    lines = [
        "## Обновление стабильных релизов",
        "",
        "| Пакет | Прежняя принятая версия / SHA | Кандидат / SHA | Релиз | Upstream compare |",
        "| --- | --- | --- | --- | --- |",
    ]
    tags = metadata["release_tags"]
    for package, repository in UPSTREAM_REPOS.items():
        old, new = getattr(previous, package), getattr(current, package)
        label = labels[package]
        url = f"https://github.com/{repository}"
        tag = tags.get(package)
        release = f"[{tag}]({url}/releases/tag/{tag})" if tag else "—"
        compare = "Без изменений"
        if new != old:
            updates.append(f"{label} {new.version}")
            compare = f"[compare]({url}/compare/{old.sha}...{new.sha})"
        lines.append(f"| {label} | `{old.version}` / `{old.sha}` | `{new.version}` / `{new.sha}` | {release} | {compare} |")
    lines.extend((
        "",
        "Проверьте оба пакета в одной сессии Umbriel перед merge. После merge комбинация станет принятой.",
        "",
        "## Изменения packaging-файлов upstream",
        "",
        "SHA в колонках — blob SHA из старого и закреплённого нового commit; `absent` означает отсутствие файла.",
        "",
        "| Файл | Было | Стало |",
        "| --- | --- | --- |",
    ))
    changes = metadata["packaging_changes"]
    assert isinstance(changes, dict)
    for path, value in sorted(changes.items()):
        lines.append(f"| `{path}` | `{value['old']}` | `{value['new']}` |")
    removed = metadata["removed_pair"]
    if isinstance(removed, dict):
        lines.extend((
            "", "При ротации удаляется прежняя fallback-пара:", "",
            f"- Umbriel: `{removed['umbriel']['version']}` / `{removed['umbriel']['sha']}`",
            f"- Portal: `{removed['portal']['version']}` / `{removed['portal']['sha']}`",
        ))
    lines.extend((
        "", "## Автоматические проверки", "",
        f"- База кандидата: `{metadata['base_commit']}`.",
    ))
    if run_url:
        lines.append(f"- [Запуск и попытка GitHub Actions]({run_url}).")
    lines.extend((
        "- Офлайн-тесты автоматизации прошли.",
        "- Теги стабильных релизов разрешены в полные commit SHA, версии сверены с `VERSION`.",
        "- Portage подтвердил увеличение изменившихся версий.",
        "- Manifest сформирован по загруженным distfile архивам.",
        "- `pkgcheck scan --exit` прошёл для обоих пакетов.",
        "- `emerge -pv` разрешил точные версии кандидатов.",
        "- Artifact и allowlist diff проверены; base commit совпал.",
        "", "`pkgcheck` и `emerge -pv` не являются сборкой или проверкой работающей сессии.",
        "На целевой системе пакеты не устанавливались. Сборка Umbriel/portal и ручные функциональные проверки сессии не выполнялись.",
    ))
    payload = {"base": "main", "body": "\n".join(lines), "draft": True,
               "head": branch, "title": "[release-update] " + " + ".join(updates)}
    request_path.write_text(json.dumps(payload) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    create_parser = sub.add_parser("create")
    create_parser.add_argument("--repository-root", type=Path, required=True)
    create_parser.add_argument("--destination", type=Path, required=True)
    create_parser.add_argument("--base-commit", required=True)
    create_parser.add_argument("--prepare-result", type=Path, required=True)
    unpack_parser = sub.add_parser("unpack")
    unpack_parser.add_argument("--download", type=Path, required=True)
    unpack_parser.add_argument("--destination", type=Path, required=True)
    unpack_parser.add_argument("--expected-digest", required=True)
    apply_parser = sub.add_parser("apply")
    apply_parser.add_argument("--artifact", type=Path, required=True)
    apply_parser.add_argument("--repository-root", type=Path, required=True)
    apply_parser.add_argument("--expected-base", required=True)
    apply_parser.add_argument("--actual-base", required=True)
    verify_parser = sub.add_parser("verify-diff")
    verify_parser.add_argument("--artifact", type=Path, required=True)
    verify_parser.add_argument("--repository-root", type=Path, required=True)
    pr_parser = sub.add_parser("write-pr")
    pr_parser.add_argument("--artifact", type=Path, required=True)
    pr_parser.add_argument("--request", type=Path, required=True)
    pr_parser.add_argument("--branch", required=True)
    pr_parser.add_argument("--run-url")
    args = parser.parse_args()
    try:
        if args.command == "create":
            result = json.loads(args.prepare_result.read_text(encoding="utf-8"))
            changes = result.get("packaging_changes") if isinstance(result, dict) else None
            if not isinstance(result, dict) or result.get("outcome") != "prepared" or not isinstance(changes, dict):
                raise HandoffError("Нет успешно подготовленного кандидата для artifact.")
            create(args.repository_root, args.destination, base_commit=args.base_commit,
                   packaging_changes=changes, release_tags=result.get("release_tags"),
                   removed_pair=result.get("removed"))
        elif args.command == "unpack":
            unpack(args.download, args.destination, args.expected_digest)
        elif args.command == "apply":
            allow = apply(args.artifact, args.repository_root, expected_base=args.expected_base, actual_base=args.actual_base)
            print("\n".join(sorted(allow)))
        elif args.command == "verify-diff":
            verify_diff(args.artifact, args.repository_root)
        else:
            write_pr_request(args.artifact, args.request, args.branch, run_url=args.run_url)
        return 0
    except (HandoffError, PolicyError, OSError, json.JSONDecodeError) as error:
        print(f"Umbriel handoff error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
