from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import umbriel_handoff as handoff
import gentoo_validate as gentoo_validation
import watch_umbriel as watcher
from overlay_policy import (
    README_FILES, Package, Pair, PolicyError, ebuild_path, pair_payload, read_state, state_payload,
    update_readme_text, validate_state_ebuilds,
)
from prepare_umbriel import main as prepare_main, rotate

OLD_UM = "366739955d3905d7600638eb637941b2782c0c68"
OLD_PORTAL = "e69d6f72122a99aa3668e182a4df8755ada81c17"
FIXTURE_UM_VERSION = "0.1.0_pre20261026184522"
FIXTURE_PORTAL_VERSION = "0.1.0_p20261024195939"
NEW_UM = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
NEW_PORTAL = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
BASE = "cccccccccccccccccccccccccccccccccccccccc"

FIXTURE_STATE = {
    "schema_version": 1,
    "current": {
        "umbriel": {"version": FIXTURE_UM_VERSION, "sha": OLD_UM},
        "portal": {"version": FIXTURE_PORTAL_VERSION, "sha": OLD_PORTAL},
    },
    "previous": None,
}


class FakeClient:
    def __init__(self, *, umbriel: Package | None = None, portal: Package | None = None) -> None:
        self.releases = {repo: package for repo, package in zip(watcher.UPSTREAM_REPOS.values(), (umbriel, portal))
                         if package is not None}
        self.reads = []

    def open_automation_pr(self):
        return None

    def release_tags(self, repository: str) -> dict[str, str]:
        package = self.releases.get(repository)
        return {package.version: f"v{package.version}"} if package else {}

    def tag_sha(self, repository: str, tag: str) -> str:
        package = self.releases[repository]
        assert tag == f"v{package.version}"
        return package.sha

    def content(self, repository: str, path: str, ref: str) -> str:
        package = self.releases[repository]
        assert path == "VERSION" and ref == package.sha
        self.reads.append((repository, path, ref))
        return f"{package.version}\n"

    def file_sha(self, repository: str, path: str, ref: str) -> str | None:
        self.reads.append((repository, path, ref))
        return "d" * 40 if path != "PACKAGING.md" else None


class AutomationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self._fixture()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _fixture(self) -> None:
        (self.root / "automation").mkdir()
        (self.root / "automation/accepted-pairs.json").write_text(json.dumps(FIXTURE_STATE, indent=2) + "\n")
        dirs = ("gui-wm/umbriel", "gui-libs/xdg-desktop-portal-umbriel")
        for directory in dirs:
            (self.root / directory).mkdir(parents=True)
        (self.root / "gui-wm/umbriel/Manifest").write_text(
            f"DIST umbriel-{OLD_UM}.tar.gz 1 BLAKE2B a SHA512 b\n"
        )
        (self.root / "gui-libs/xdg-desktop-portal-umbriel/Manifest").write_text(
            f"DIST xdg-desktop-portal-umbriel-{FIXTURE_PORTAL_VERSION}.tar.gz 1 BLAKE2B a SHA512 b\n"
        )
        (self.root / f"gui-wm/umbriel/umbriel-{FIXTURE_UM_VERSION}.ebuild").write_text(
            f'EAPI=8\nMY_COMMIT="{OLD_UM}"\n'
            'SRC_URI="https://example.invalid/umbriel/archive/${MY_COMMIT}.tar.gz -> ${PN}-${MY_COMMIT}.tar.gz"\n',
            encoding="utf-8",
        )
        (self.root / f"gui-libs/xdg-desktop-portal-umbriel/xdg-desktop-portal-umbriel-{FIXTURE_PORTAL_VERSION}.ebuild").write_text(
            f'EAPI=8\nMY_COMMIT="{OLD_PORTAL}"\n'
            'SRC_URI="https://example.invalid/portal/archive/${MY_COMMIT}.tar.gz -> ${P}.tar.gz"\n',
            encoding="utf-8",
        )
        (self.root / "gui-wm/umbriel/umbriel-0.0.0_pre20261008.ebuild").write_text(f'MY_COMMIT="{"1" * 40}"\n')
        (self.root / "gui-libs/xdg-desktop-portal-umbriel/xdg-desktop-portal-umbriel-0.1.0_p20260926.ebuild").write_text(f'MY_COMMIT="{"2" * 40}"\n')
        self._write_readme()

    def _write_readme(self) -> None:
        state = read_state(self.root)
        (self.root / "README.md").write_text("# Test\n\n" + watcher_readme_block(state, "ru") + "\n", encoding="utf-8")
        (self.root / "README.en.md").write_text("# Test\n\n" + watcher_readme_block(state, "en") + "\n", encoding="utf-8")

    def _candidate(self, portal_sha: str = OLD_PORTAL) -> Pair:
        portal_version = FIXTURE_PORTAL_VERSION if portal_sha == OLD_PORTAL else "1.0.0"
        return Pair(Package("1.0.0", NEW_UM), Package(portal_version, portal_sha))

    @staticmethod
    def _packaging_changes() -> dict[str, dict[str, str]]:
        return {f"{repository}/{path}": {"old": "a"*40, "new": "b"*40}
                for repository in ("noctalia-dev/umbriel", "noctalia-dev/xdg-desktop-portal-umbriel")
                for path in watcher.PACKAGING_FILES}

    def test_reads_explicit_accepted_pair(self) -> None:
        state = read_state(self.root)
        self.assertEqual(state.current.umbriel.sha, OLD_UM)
        self.assertEqual(state.current.portal.sha, OLD_PORTAL)
        self.assertIsNone(state.previous)

    def test_checked_in_accepted_state_matches_ebuilds(self) -> None:
        validate_state_ebuilds(ROOT)

    def test_checked_in_readme_tables_and_language_links_match_state(self) -> None:
        state = read_state(ROOT)
        for filename, language in README_FILES.items():
            text = (ROOT / filename).read_text(encoding="utf-8")
            self.assertEqual(update_readme_text(text, state, language, filename), text)
        self.assertIn("[English](README.en.md)", (ROOT / "README.md").read_text(encoding="utf-8"))
        self.assertIn("[Русский](README.md)", (ROOT / "README.en.md").read_text(encoding="utf-8"))

    def test_thin_manifest_contains_only_src_uri_distfiles(self) -> None:
        state = json.loads((self.root / "automation/accepted-pairs.json").read_text())
        gentoo_validation.verify_thin_manifests(self.root, state)
        manifest = self.root / "gui-wm/umbriel/Manifest"
        manifest.write_text("AUX unrelated.patch 1 BLAKE2B a SHA512 b\n")
        with self.assertRaisesRegex(SystemExit, "non-DIST"):
            gentoo_validation.verify_thin_manifests(self.root, state)

    def test_keyword_override_is_exact_and_only_when_stage3_needs_it(self) -> None:
        state = json.loads((self.root / "automation/accepted-pairs.json").read_text())
        override = gentoo_validation.candidate_keyword_overrides(state, "amd64", {"amd64"})
        self.assertEqual(
            override.splitlines(),
            [
                f"=gui-wm/umbriel-{FIXTURE_UM_VERSION} ~amd64",
                f"=gui-libs/xdg-desktop-portal-umbriel-{FIXTURE_PORTAL_VERSION} ~amd64",
                "=dev-cpp/sdbus-c++-2.3.1 ~amd64",
            ],
        )
        self.assertEqual(gentoo_validation.candidate_keyword_overrides(state, "amd64", {"amd64", "~amd64"}), "")
        with self.assertRaisesRegex(SystemExit, "invalid ARCH"):
            gentoo_validation.candidate_keyword_overrides(state, "amd64!", {"amd64"})
        self.assertEqual(
            gentoo_validation.RESOLVER_USE_OVERRIDES,
            (
                ">=x11-libs/cairo-1.18.4-r1 X",
                ">=media-libs/libglvnd-1.7.0 X",
                ">=media-libs/freetype-2.14.3 harfbuzz",
                ">=gui-libs/wlroots-0.20.2 X",
                ">=media-libs/mesa-26.1.8 wayland",
            ),
        )

    def test_rotation_does_not_break_suite_after_two_rotations(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            rotated_root = Path(temp) / "overlay"
            rotated_root.mkdir()
            # Копируем только исходники пакетов и автоматизации, не .git или скрытые конфиги.
            for name in ("README.md", "README.en.md", "automation", "scripts", "tests", "gui-wm", "gui-libs", "metadata", "profiles"):
                source = ROOT / name
                target = rotated_root / name
                if source.is_dir():
                    shutil.copytree(source, target)
                else:
                    shutil.copyfile(source, target)
            initial = read_state(rotated_root).current
            major = int(initial.umbriel.version.split(".", maxsplit=1)[0]) + 1
            first = Pair(Package(f"{major}.0.0", "1" * 40), initial.portal)
            second = Pair(Package(f"{major}.0.1", "2" * 40), initial.portal)
            rotate(rotated_root, first)
            self._run_offline_suite(rotated_root)
            rotate(rotated_root, second)
            self._run_offline_suite(rotated_root)

    def _run_offline_suite(self, root: Path) -> None:
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        completed = subprocess.run(
            [sys.executable, str(root / "tests/run_after_rotation.py")],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)

    def _discover(self, client, *, dry_run=False):
        return watcher.discover(client, base_commit=BASE, repository_root=self.root, dry_run=dry_run)

    def test_no_update_does_not_prepare(self) -> None:
        self.assertEqual(self._discover(FakeClient()).outcome, "up-to-date")
        current = self._candidate(NEW_PORTAL)
        rotate(self.root, current)
        result = self._discover(FakeClient(umbriel=current.umbriel, portal=current.portal))
        self.assertEqual(result.outcome, "up-to-date")
        self.assertIsNone(result.pair)

    def test_open_pr_stops_before_upstream_discovery(self) -> None:
        for branch in ("automation/umbriel-dc7e8a940a90-62bb04560bd8",
                       "automation/umbriel-release-aaaaaaaaaaaa-bbbbbbbbbbbb"):
            with self.subTest(branch=branch):
                client = watcher.GitHubClient()
                pull = {"number": 44, "head": {"ref": branch}}
                with patch.object(client, "_json", return_value=[pull]) as api:
                    result = self._discover(client)
                self.assertEqual(result.outcome, "open-pr")
                self.assertEqual(result.open_pr["branch"], branch)
                api.assert_called_once_with(f"{watcher.API}/repos/{watcher.OVERLAY}/pulls?state=open&per_page=100&page=1")

    def test_independent_release_discovery(self) -> None:
        snapshot = read_state(self.root).current
        releases = self._candidate(NEW_PORTAL)
        for expected in (Pair(releases.umbriel, snapshot.portal), Pair(snapshot.umbriel, releases.portal), releases):
            with self.subTest(pair=expected):
                changed = {key: getattr(expected, key) for key in watcher.UPSTREAM_REPOS
                           if getattr(expected, key) != getattr(snapshot, key)}
                client = FakeClient(**changed)
                result = self._discover(client, dry_run=True)
                self.assertTrue(result.dry_run)
                self.assertEqual(result.outcome, "candidate")
                self.assertEqual(result.pair, pair_payload(expected))
                self.assertEqual(set(result.release_tags), set(changed))
                for key, repo in watcher.UPSTREAM_REPOS.items():
                    refs = {ref for project, _, ref in client.reads if project == repo}
                    self.assertEqual(refs, {getattr(expected, key).sha, getattr(snapshot, key).sha})
                    self.assertEqual({path for project, path, _ in client.reads if project == repo},
                                     set(watcher.PACKAGING_FILES))

    @staticmethod
    def _release(tag: str, **fields):
        return {"tag_name": tag, "draft": False, "prerelease": False,
                "published_at": "2026-12-08T13:38:38Z", **fields}

    def test_release_api_ignores_drafts_prereleases_and_rc(self) -> None:
        client = watcher.GitHubClient()
        releases = [self._release("v5.0.0", draft=True, published_at=None),
                    self._release("v4.0.0", prerelease=True),
                    self._release("v3.0.0-rc.2+ci.1"), self._release("v1.0.0"), self._release("1.10.0")]
        with patch.object(client, "_json", return_value=releases):
            self.assertEqual(client.release_tags(watcher.UPSTREAM_REPOS["umbriel"]),
                             {"1.0.0": "v1.0.0", "1.10.0": "1.10.0"})

    def test_release_api_rejects_malformed_metadata_and_transport_errors(self) -> None:
        client = watcher.GitHubClient()
        for releases in ({}, [None], [self._release("v1.0.0", prerelease="false")],
                         [self._release("v1.0.0", published_at=None)], [self._release("main")],
                         [self._release("v1.0.0"), self._release("1.0.0")]):
            with self.subTest(releases=releases), patch.object(client, "_json", return_value=releases):
                with self.assertRaises(watcher.DiscoveryError):
                    client.release_tags(watcher.UPSTREAM_REPOS["portal"])
        with patch.object(client, "_json", side_effect=[[], watcher.DiscoveryError("HTTP 503")]):
            with self.assertRaisesRegex(watcher.DiscoveryError, "503"):
                self._discover(client)

    def test_annotated_tags_are_peeled_to_commit(self) -> None:
        client = watcher.GitHubClient()
        repository = watcher.UPSTREAM_REPOS["portal"]
        tag_ref = {"ref": "refs/tags/v1.0.0", "object": {"type": "tag", "sha": "1" * 40}}
        first = {"sha": "1" * 40, "object": {"type": "tag", "sha": "2" * 40}}
        second = {"sha": "2" * 40, "object": {"type": "commit", "sha": NEW_PORTAL}}
        with patch.object(client, "_json", side_effect=[tag_ref, first, second]) as api:
            self.assertEqual(client.tag_sha(repository, "v1.0.0"), NEW_PORTAL)
            self.assertEqual([call.args[0].rsplit("/", 1)[-1] for call in api.call_args_list],
                             ["v1.0.0", "1" * 40, "2" * 40])
        for obj in ({"type": "commit", "sha": "short"}, {"type": "tree", "sha": NEW_PORTAL}, first["object"]):
            with patch.object(client, "_json", side_effect=[tag_ref, {"sha": "1" * 40, "object": obj},
                                                           {"sha": "2" * 40, "object": obj}]):
                with self.assertRaisesRegex(watcher.DiscoveryError, "commit SHA"):
                    client.tag_sha(repository, "v1.0.0")

    def test_invalid_sha_and_source_version_mismatch_fail_discovery(self) -> None:
        with self.assertRaisesRegex(watcher.DiscoveryError, "commit SHA"):
            self._discover(FakeClient(portal=Package("1.0.0", "short")))
        client = FakeClient(umbriel=self._candidate().umbriel)
        with patch.object(client, "content", return_value="0.9.9"):
            with self.assertRaisesRegex(watcher.DiscoveryError, "не совпадает"):
                self._discover(client)

    def test_latest_release_selected_by_version_and_old_tag_conflicts_fail(self) -> None:
        current = self._candidate(NEW_PORTAL)
        rotate(self.root, current)
        newer = Package("1.10.0", "d" * 40)
        client = FakeClient(umbriel=newer)
        with patch.object(client, "release_tags", side_effect=[{"1.9.0": "v1.9.0", "1.10.0": "v1.10.0"}, {}]):
            self.assertEqual(self._discover(client).pair["umbriel"]["version"], newer.version)
        with patch.object(client, "release_tags", side_effect=[{"1.0.0": "v1.0.0", "1.10.0": "v1.10.0"}, {}]), \
                patch.object(client, "tag_sha", side_effect=["e" * 40, newer.sha]):
            with self.assertRaisesRegex(watcher.DiscoveryError, "Конфликт"):
                self._discover(client)

    def test_no_downgrade_and_other_package_still_updates(self) -> None:
        lower = Package("0.1.0", "e" * 40)
        candidate = self._candidate()
        result = self._discover(FakeClient(umbriel=candidate.umbriel, portal=lower))
        self.assertEqual(result.pair, pair_payload(candidate))  # Gentoo _p выше обычной версии.
        before = tree_snapshot(self.root)
        for bad in (lower, Package("0.1.0_p20261231000000", "f" * 40)):
            with self.assertRaises(PolicyError):
                rotate(self.root, Pair(candidate.umbriel, bad))
            self.assertEqual(tree_snapshot(self.root), before)

    def test_portal_only_rotation_reuses_umbriel_ebuild(self) -> None:
        snapshot = read_state(self.root).current
        ebuild = self.root / ebuild_path("umbriel", snapshot.umbriel.version)
        original = ebuild.read_bytes()
        candidate = Pair(snapshot.umbriel, Package("1.0.0", NEW_PORTAL))
        rotate(self.root, candidate)
        self.assertEqual(read_state(self.root).previous, snapshot)
        self.assertEqual(list(ebuild.parent.glob("*.ebuild")), [ebuild])
        self.assertEqual(ebuild.read_bytes(), original)

    def test_umbriel_only_rotation_reuses_single_portal_ebuild(self) -> None:
        result = rotate(self.root, self._candidate())
        self.assertTrue(result["portal_reused"])
        self.assertEqual(len(list((self.root / "gui-libs/xdg-desktop-portal-umbriel").glob("*.ebuild"))), 1)
        self.assertTrue((self.root / "gui-wm/umbriel/umbriel-0.1.0_pre20261026184522.ebuild").exists())
        self.assertEqual(read_state(self.root).previous.umbriel.sha, OLD_UM)

    def test_rotation_updates_localized_tables_from_the_same_state(self) -> None:
        rotate(self.root, self._candidate())
        russian = (self.root / "README.md").read_text(encoding="utf-8")
        english = (self.root / "README.en.md").read_text(encoding="utf-8")
        for sha in (NEW_UM, OLD_PORTAL):
            self.assertIn(sha, russian)
            self.assertIn(sha, english)
        self.assertIn("| Статус | Версии Umbriel / portal | SHA Umbriel / portal |", russian)
        self.assertIn("| Status | Umbriel / portal versions | Umbriel / portal SHAs |", english)
        self.assertIn("| Принятая текущая пара |", russian)
        self.assertIn("| Current accepted pair |", english)

    def test_both_projects_rotate_together(self) -> None:
        result = rotate(self.root, self._candidate(NEW_PORTAL))
        self.assertFalse(result["portal_reused"])
        self.assertTrue((self.root / "gui-libs/xdg-desktop-portal-umbriel/xdg-desktop-portal-umbriel-1.0.0.ebuild").exists())
        self.assertEqual(read_state(self.root).current.portal.sha, NEW_PORTAL)

    def test_second_rotation_keeps_two_pairs_and_removes_older_fallback(self) -> None:
        first = self._candidate()
        rotate(self.root, first)
        second = Pair(Package("1.0.1", "c"*40), first.portal)
        result = rotate(self.root, second)
        state = read_state(self.root)
        self.assertEqual(state.current.umbriel.sha, second.umbriel.sha)
        self.assertEqual(state.previous.umbriel.sha, first.umbriel.sha)
        self.assertEqual(result["removed"]["umbriel"]["sha"], OLD_UM)
        self.assertFalse((self.root / "gui-wm/umbriel/umbriel-0.1.0_pre20261026184522.ebuild").exists())
        self.assertEqual(len(list((self.root / "gui-libs/xdg-desktop-portal-umbriel").glob("*.ebuild"))), 1)

    def test_pr_request_reports_pair_shas_upstream_changes_and_removed_fallback(self) -> None:
        first = self._candidate()
        rotate(self.root, first)
        second = Pair(Package("1.0.1", "c"*40), first.portal)
        result = rotate(self.root, second)
        artifact = self.root.parent / (self.root.name + "-pr-artifact")
        handoff.create(self.root, artifact, base_commit=BASE,
                       packaging_changes=self._packaging_changes(), release_tags={"umbriel": "v1.0.1"},
                       removed_pair=result["removed"])
        request = self.root.parent / (self.root.name + "-request.json")
        branch = f"automation/umbriel-release-{second.umbriel.sha[:12]}-{second.portal.sha[:12]}"
        handoff.write_pr_request(artifact, request, branch)
        payload = json.loads(request.read_text())
        self.assertEqual(payload["title"], "[release-update] Umbriel 1.0.1")
        body = payload["body"]
        self.assertIn("/releases/tag/v1.0.1", body)
        self.assertIn(second.umbriel.sha, body)
        self.assertIn(OLD_UM, body)
        self.assertIn("удаляется прежняя fallback-пара", body)
        self.assertIn("noctalia-dev/xdg-desktop-portal-umbriel/meson.build", body)

    def test_pr_title_names_portal_only_or_both_packages(self) -> None:
        snapshot = read_state(self.root).current
        releases = self._candidate(NEW_PORTAL)
        for candidate, title in (
            (Pair(snapshot.umbriel, releases.portal), "Portal 1.0.0"),
            (releases, "Umbriel 1.0.0 + Portal 1.0.0"),
        ):
            with self.subTest(candidate=candidate), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                prepared = root / "prepared"
                shutil.copytree(self.root, prepared)
                rotate(prepared, candidate)
                artifact = root / "artifact"
                tags = {key: "v1.0.0" for key in watcher.UPSTREAM_REPOS
                        if getattr(snapshot, key) != getattr(candidate, key)}
                handoff.create(prepared, artifact, base_commit=BASE,
                               packaging_changes=self._packaging_changes(), release_tags=tags)
                request = root / "request.json"
                branch = f"automation/umbriel-release-{candidate.umbriel.sha[:12]}-{candidate.portal.sha[:12]}"
                handoff.write_pr_request(artifact, request, branch)
                self.assertEqual(json.loads(request.read_text())["title"], f"[release-update] {title}")

    def test_existing_ebuild_is_never_overwritten(self) -> None:
        candidate = self._candidate()
        target = self.root / ebuild_path("umbriel", candidate.umbriel.version)
        target.write_text(f'MY_COMMIT="{"9" * 40}"\n')
        before = tree_snapshot(self.root)
        with self.assertRaisesRegex(PolicyError, "уже существует"):
            rotate(self.root, candidate)
        self.assertEqual(tree_snapshot(self.root), before)

    def test_dry_run_has_no_repository_or_artifact_writes(self) -> None:
        before = tree_snapshot(self.root)
        result = rotate(self.root, self._candidate(), dry_run=True)
        self.assertEqual(result["outcome"], "dry-run")
        self.assertEqual(tree_snapshot(self.root), before)

    def test_prepare_honors_watcher_dry_run_without_cli_flag(self) -> None:
        before = tree_snapshot(self.root)
        with tempfile.TemporaryDirectory() as temp:
            watched = Path(temp) / "watched.json"
            result = Path(temp) / "result.json"
            watched.write_text(json.dumps({"outcome": "candidate", "dry_run": True,
                                           "pair": pair_payload(self._candidate())}))
            with patch.object(sys, "argv", ["prepare_umbriel.py", "--watch-result", str(watched),
                                            "--repository-root", str(self.root), "--result-json", str(result)]):
                self.assertEqual(prepare_main(), 0)
            self.assertEqual(json.loads(result.read_text())["outcome"], "dry-run")
        self.assertEqual(tree_snapshot(self.root), before)

    def test_snapshot_and_release_can_share_pinned_source(self) -> None:
        snapshot = read_state(self.root).current
        release = Package("0.1.0", snapshot.umbriel.sha)
        rotate(self.root, Pair(release, snapshot.portal))
        result = read_state(self.root)
        self.assertEqual(result.current.umbriel, release)
        self.assertEqual(result.previous, snapshot)
        self.assertEqual(
            gentoo_validation.expected_distfiles(self.root, state_payload(result), "umbriel"),
            {f"umbriel-{snapshot.umbriel.sha}.tar.gz"},
        )

    def test_invalid_state_pair_is_rejected(self) -> None:
        path = self.root / "automation/accepted-pairs.json"
        payload = json.loads(path.read_text())
        payload["current"]["portal"]["sha"] = "short"
        path.write_text(json.dumps(payload))
        with self.assertRaises(PolicyError):
            read_state(self.root)

    def test_handoff_rejects_extra_file_and_conflicting_base(self) -> None:
        rotate(self.root, self._candidate())
        for directory in ("gui-wm/umbriel", "gui-libs/xdg-desktop-portal-umbriel"):
            (self.root / directory / "Manifest").write_text("DIST generated.tar.gz 4 BLAKE2B c SHA512 d\n")
        prep_result = self.root / "preparation.json"
        prep_result.write_text(json.dumps({"outcome": "prepared", "packaging_changes": self._packaging_changes()}))
        artifact = self.root / "artifact"
        handoff.create(self.root, artifact, base_commit=BASE, packaging_changes=json.loads(prep_result.read_text())["packaging_changes"],
                       release_tags={"umbriel": "v1.0.0"})
        extra = artifact / "overlay/README.extra"
        extra.write_text("unexpected")
        with self.assertRaises(handoff.HandoffError):
            handoff.validate(artifact)
        extra.unlink()
        receipt = artifact / "handoff.json"
        original = receipt.read_text()
        payload = json.loads(original)
        payload["release_tags"]["umbriel"] = "v1.0.0)https://invalid.example"
        receipt.write_text(json.dumps(payload))
        with self.assertRaisesRegex(handoff.HandoffError, "тег релиза"):
            handoff.validate(artifact)
        receipt.write_text(original)
        with self.assertRaises(handoff.HandoffError):
            handoff.apply(artifact, self.root, expected_base=BASE, actual_base="e"*40)

    def test_download_checks_digest_and_archive_entries_before_extraction(self) -> None:
        rotate(self.root, self._candidate())
        artifact = self.root.parent / (self.root.name + "-archive-source")
        handoff.create(self.root, artifact, base_commit=BASE, packaging_changes=self._packaging_changes(),
                       release_tags={"umbriel": "v1.0.0"})
        with tempfile.TemporaryDirectory() as temp:
            download = Path(temp) / "download"
            download.mkdir()
            archive = download / "handoff.zip"
            destination = Path(temp) / "unpacked"
            with ZipFile(archive, "w") as bundle:
                for path in artifact.rglob("*"):
                    if path.is_file():
                        bundle.write(path, path.relative_to(artifact).as_posix())
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            with self.assertRaisesRegex(handoff.HandoffError, "SHA-256"):
                handoff.unpack(download, destination, "0" * 64)
            self.assertFalse(destination.exists())
            handoff.unpack(download, destination, digest)
            self.assertEqual(tree_snapshot(destination), tree_snapshot(artifact))
            shutil.rmtree(destination)

            link = ZipInfo("overlay/README.md")
            link.create_system = 3
            link.external_attr = (stat.S_IFLNK | 0o777) << 16
            for entry in ("overlay/../../escape", "/overlay/README.md", link):
                with self.subTest(entry=entry):
                    with ZipFile(archive, "w") as bundle:
                        bundle.writestr(entry, "unexpected")
                    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
                    with self.assertRaisesRegex(handoff.HandoffError, "Недопустимая запись"):
                        handoff.unpack(download, destination, digest)
                    self.assertFalse(destination.exists())
        readme = self.root / "README.md"
        readme.unlink()
        readme.symlink_to("README.en.md")
        with self.assertRaisesRegex(handoff.HandoffError, "обычный файл кандидата"):
            handoff.create(self.root, artifact, base_commit=BASE, packaging_changes=self._packaging_changes(),
                           release_tags={"umbriel": "v1.0.0"})

    def test_allowlisted_diff_passes_and_unrelated_change_fails(self) -> None:
        base = BASE
        base_readmes = {
            filename: (self.root / filename).read_text(encoding="utf-8")
            for filename in ("README.md", "README.en.md")
        }
        prepared = self.root.parent / (self.root.name + "-prepared")
        shutil.copytree(self.root, prepared)
        rotate(prepared, self._candidate())
        for directory in ("gui-wm/umbriel", "gui-libs/xdg-desktop-portal-umbriel"):
            (prepared / directory / "Manifest").write_text("DIST generated.tar.gz 4 BLAKE2B c SHA512 d\n")
        packaging = self._packaging_changes()
        artifact = self.root.parent / (self.root.name + "-handoff")
        handoff.create(prepared, artifact, base_commit=base, packaging_changes=packaging, release_tags={"umbriel": "v1.0.0"})
        handoff.apply(artifact, self.root, expected_base=base, actual_base=base)
        outputs = iter((
            "README.md\nREADME.en.md\nautomation/accepted-pairs.json\ngui-wm/umbriel/Manifest\n"
            "gui-wm/umbriel/umbriel-1.0.0.ebuild\n",
            "",
            base_readmes["README.md"],
            base_readmes["README.en.md"],
        ))
        with patch("subprocess.run", side_effect=lambda *args, **kwargs: SimpleNamespace(stdout=next(outputs))):
            handoff.verify_diff(artifact, self.root)
        outputs = iter(("README.md\nREADME.en.md\nautomation/accepted-pairs.json\ngui-wm/umbriel/Manifest\n",
                        "unrelated.txt\n"))
        with patch("subprocess.run", side_effect=lambda *args, **kwargs: SimpleNamespace(stdout=next(outputs))):
            with self.assertRaises(handoff.HandoffError):
                handoff.verify_diff(artifact, self.root)

    @unittest.skipUnless((ROOT / ".git").exists(), "Для проверки Git diff нужна ревизия checkout")
    def test_handoff_applies_and_verifies_on_separate_base_copy(self) -> None:
        base_copy = self.root.parent / (self.root.name + "-base-copy")
        base_commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                     check=True, capture_output=True, text=True).stdout.strip()
        subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(ROOT), str(base_copy)],
                       check=True)
        subprocess.run(["git", "checkout", "-q", "--detach", base_commit], cwd=base_copy, check=True)

        prepared = self.root.parent / (self.root.name + "-prepared-copy")
        shutil.copytree(base_copy, prepared, ignore=shutil.ignore_patterns(".git"))
        candidate = Pair(Package("9999.0.0", NEW_UM), read_state(prepared).current.portal)
        result = rotate(prepared, candidate)
        for directory in ("gui-wm/umbriel", "gui-libs/xdg-desktop-portal-umbriel"):
            (prepared / directory / "Manifest").write_text("DIST generated.tar.gz 4 BLAKE2B c SHA512 d\n")
        artifact = self.root.parent / (self.root.name + "-separate-base-artifact")
        handoff.create(prepared, artifact, base_commit=base_commit,
                       packaging_changes=self._packaging_changes(), release_tags={"umbriel": "v9999.0.0"},
                       removed_pair=result["removed"])
        artifact_readme = artifact / "overlay/README.en.md"
        original_artifact_readme = artifact_readme.read_text(encoding="utf-8")
        artifact_readme.write_text("Extra prose\n" + original_artifact_readme, encoding="utf-8")

        applied_copy = self.root.parent / (self.root.name + "-applied-copy")
        shutil.copytree(base_copy, applied_copy)
        self.assertTrue((artifact / "overlay/README.md").is_file())
        self.assertTrue(artifact_readme.is_file())
        with self.assertRaisesRegex(handoff.HandoffError, "README.en.md.*вне выделенного блока"):
            handoff.apply(artifact, applied_copy, expected_base=base_commit, actual_base=base_commit)
        artifact_readme.write_text(original_artifact_readme, encoding="utf-8")
        handoff.apply(artifact, applied_copy, expected_base=base_commit, actual_base=base_commit)
        handoff.verify_diff(artifact, applied_copy)
        manifest = applied_copy / "gui-wm/umbriel/Manifest"
        original_manifest = manifest.read_bytes()
        manifest.write_bytes(original_manifest + b"# unexpected\n")
        with self.assertRaisesRegex(handoff.HandoffError, "Manifest отличается от artifact"):
            handoff.verify_diff(artifact, applied_copy)
        manifest.write_bytes(original_manifest)
        applied_readme = applied_copy / "README.en.md"
        original_applied_readme = applied_readme.read_text(encoding="utf-8")
        applied_readme.write_text("Extra prose\n" + original_applied_readme, encoding="utf-8")
        with self.assertRaisesRegex(handoff.HandoffError, "README.en.md.*вне выделенного блока"):
            handoff.verify_diff(artifact, applied_copy)
        applied_readme.write_text(original_applied_readme, encoding="utf-8")
        unexpected = applied_copy / "gui-wm/umbriel/umbriel-9.9.9_pre99991231235959.ebuild"
        unexpected.write_text('EAPI=8\n', encoding="utf-8")
        with self.assertRaisesRegex(handoff.HandoffError, "вне allowlist"):
            handoff.verify_diff(artifact, applied_copy)


def watcher_readme_block(state, language: str) -> str:
    from overlay_policy import version_block
    return version_block(state, language)


def tree_snapshot(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()}


if __name__ == "__main__":
    unittest.main()
