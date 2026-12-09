from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import watch_release as watcher
import prepare_release as prepare
import publish_release as publish
from prepare_release import rotate
from overlay_policy import Package, Pair, PolicyError, pair_payload, read_state, validate_state_ebuilds


class ReleaseStageTests(unittest.TestCase):
    @staticmethod
    def next_release(package, sha):
        return Package(f'{int(package.version.split(".", 1)[0]) + 1}.0.0', sha)

    @staticmethod
    def packaging_changes():
        return {f'{repo}/{path}': {'old': 'd' * 40, 'new': 'd' * 40}
                for repo in watcher.UPSTREAM_REPOS.values() for path in watcher.PACKAGING_FILES}

    def test_gh_client_uses_read_only_api(self):
        with patch.object(watcher.subprocess, 'run', return_value=SimpleNamespace(stdout='{"ok": true}')) as run:
            self.assertEqual(watcher.GitHubClient()._json('https://api.github.com/repos/a/b'), {'ok': True})
        self.assertEqual(run.call_args.args[0], ['gh', 'api', '--method', 'GET', 'repos/a/b'])
        with self.assertRaises(watcher.DiscoveryError):
            watcher.GitHubClient()._json('https://evil.invalid/repos/a/b')

    def test_discovery_independently_selects_each_release(self):
        base = 'c' * 40
        current = read_state(ROOT).current
        newer_um = self.next_release(current.umbriel, 'a' * 40)
        newer_portal = self.next_release(current.portal, 'b' * 40)
        class Client:
            def __init__(self, um, portal): self.packages = {'umbriel': um, 'portal': portal}
            def open_automation_pr(self): return None
            def release_tags(self, repo):
                package = self.packages['umbriel' if repo.endswith('/umbriel') else 'portal']
                return {package.version: 'v' + package.version} if package else {}
            def tag_sha(self, repo, tag):
                return self.packages['umbriel' if repo.endswith('/umbriel') else 'portal'].sha
            def content(self, repo, path, sha):
                return self.packages['umbriel' if repo.endswith('/umbriel') else 'portal'].version
            def file_sha(self, repo, path, sha): return 'd' * 40
        for um, portal in ((None, None), (newer_um, None), (None, newer_portal), (newer_um, newer_portal)):
            with self.subTest(umbriel=um, portal=portal):
                result = watcher.discover(Client(um, portal), base_commit=base, repository_root=ROOT)
                self.assertEqual(result.outcome, 'candidate' if um or portal else 'up-to-date')
                if result.pair:
                    self.assertEqual(result.pair, pair_payload(Pair(um or current.umbriel, portal or current.portal)))
        with self.assertRaises(watcher.DiscoveryError):
            watcher.discover(Client(None, None), base_commit='bad', repository_root=ROOT)

    def test_independent_updates_and_dry_run_do_not_change_checkout(self):
        base = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
        current = read_state(ROOT).current
        newer_um = self.next_release(current.umbriel, 'a' * 40)
        newer_portal = self.next_release(current.portal, 'b' * 40)
        for candidate in (Pair(newer_um, current.portal), Pair(current.umbriel, newer_portal),
                          Pair(newer_um, newer_portal)):
            tags = {name: 'v' + getattr(candidate, name).version for name in ('umbriel', 'portal')
                    if getattr(candidate, name) != getattr(current, name)}
            watched = {'outcome': 'candidate', 'base_commit': base, 'pair': pair_payload(candidate),
                       'release_tags': tags, 'packaging_changes': self.packaging_changes()}
            class Client:
                def __init__(self, token): pass
                def open_automation_pr(self): return None
                def release_tags(self, repo):
                    name = 'umbriel' if repo.endswith('/umbriel') else 'portal'
                    package = getattr(candidate, name)
                    return {package.version: tags[name]}
                def tag_sha(self, repo, tag):
                    return getattr(candidate, 'umbriel' if repo.endswith('/umbriel') else 'portal').sha
                def content(self, repo, path, sha):
                    return getattr(candidate, 'umbriel' if repo.endswith('/umbriel') else 'portal').version
                def file_sha(self, repo, path, sha): return 'd' * 40
            with self.subTest(candidate=candidate), tempfile.TemporaryDirectory() as tmp:
                output = Path(tmp) / 'candidate'
                with patch.object(prepare, 'GitHubClient', Client):
                    result = prepare.prepare(ROOT, base, watched, output, dry_run=True)
                self.assertEqual(result['outcome'], 'dry-run')
                self.assertFalse(output.exists())
                self.assertEqual(read_state(ROOT).current, current)

    def test_rejects_stale_base_and_checkout_output(self):
        base = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
        with self.assertRaises(prepare.PrepareError):
            prepare.prepare(ROOT, 'a' * 40, {}, Path('/tmp/unused-umbriel'), dry_run=True)
        with self.assertRaises(prepare.PrepareError):
            prepare.prepare(ROOT, base, {'base_commit': base, 'outcome': 'candidate'}, ROOT / 'output', dry_run=True)

    def test_candidate_patch_for_each_rotation(self):
        base = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
        current = read_state(ROOT).current
        newer_um = self.next_release(current.umbriel, 'a' * 40)
        newer_portal = self.next_release(current.portal, 'b' * 40)
        candidates = (Pair(newer_um, current.portal), Pair(current.umbriel, newer_portal), Pair(newer_um, newer_portal))
        original_run = subprocess.run
        for candidate in candidates:
            with self.subTest(candidate=candidate), tempfile.TemporaryDirectory() as tmp:
                entries = {}
                for name in ('umbriel', 'portal'):
                    directory = Path(prepare.ebuild_path(name, getattr(current, name).version)).parent
                    entries.update(prepare.manifest_entries((ROOT / directory / 'Manifest').read_text()))
                archive_data = {}
                tags = {name: 'v' + getattr(candidate, name).version for name in ('umbriel', 'portal')
                        if getattr(candidate, name) != getattr(current, name)}
                watched = {'outcome': 'candidate', 'base_commit': base, 'pair': pair_payload(candidate),
                           'release_tags': tags, 'packaging_changes': self.packaging_changes()}
                class Client:
                    def __init__(self, token): pass
                    def open_automation_pr(self): return None
                    def release_tags(self, repo):
                        name = 'umbriel' if repo.endswith('/umbriel') else 'portal'
                        return {getattr(candidate, name).version: tags[name]}
                    def tag_sha(self, repo, tag):
                        return getattr(candidate, 'umbriel' if repo.endswith('/umbriel') else 'portal').sha
                    def content(self, repo, path, sha):
                        return getattr(candidate, 'umbriel' if repo.endswith('/umbriel') else 'portal').version
                    def file_sha(self, repo, path, sha): return 'd' * 40
                def download(name, package, path):
                    fields = entries.get(path.name)
                    value = ({'size': int(fields[2]), 'blake2b': fields[4], 'sha512': fields[6]}
                             if fields else {'size': 1, 'blake2b': 'c' * 128, 'sha512': 'd' * 128})
                    path.write_bytes(b'x')
                    archive_data[path.name] = value
                    return value
                def run(args, **kwargs):
                    if args[0] in ('pmaint', 'pkgdev', 'pkgcheck'):
                        if args[:2] == ['pmaint', 'sync']:
                            cache = kwargs['cwd'] / 'metadata/md5-cache/gui-wm/umbriel-1.0.0'
                            cache.parent.mkdir(parents=True, exist_ok=True)
                            cache.write_text('generated cache')
                        if args[:2] == ['pkgdev', 'manifest']:
                            workspace = kwargs['cwd']
                            state = read_state(workspace)
                            for name in ('umbriel', 'portal'):
                                directory = Path(prepare.ebuild_path(name, getattr(state.current, name).version)).parent
                                names = {prepare.distfile(name, getattr(pair, name)) for pair in (state.current, state.previous)}
                                lines = []
                                for filename in sorted(names):
                                    value = archive_data[filename]
                                    lines.append(f"DIST {filename} {value['size']} BLAKE2B {value['blake2b']} SHA512 {value['sha512']}\n")
                                (workspace / directory / 'Manifest').write_text(''.join(lines))
                        return SimpleNamespace(stdout='')
                    return original_run(args, **kwargs)
                output = Path(tmp) / 'candidate'
                with patch.object(prepare, 'GitHubClient', Client), patch.object(prepare, 'download_source', download), \
                     patch.object(prepare, 'integrity', lambda path: archive_data[path.name]), \
                     patch.object(prepare, 'validate_resolver'), patch.object(subprocess, 'run', run):
                    result = prepare.prepare(ROOT, base, watched, output, dry_run=False)
                self.assertEqual(result['outcome'], 'prepared')
                self.assertTrue((output / 'candidate.patch').stat().st_size)
                self.assertNotIn(b'metadata/md5-cache/', (output / 'candidate.patch').read_bytes())
                self.assertEqual(json.loads((output / 'release.json').read_text())['pair'], pair_payload(candidate))
                copy = Path(tmp) / 'apply'
                subprocess.run(['git', 'clone', '-q', '--no-local', str(ROOT), str(copy)], check=True)
                subprocess.run(['git', 'apply', '--index', str(output / 'candidate.patch')], cwd=copy, check=True)
                self.assertEqual(read_state(copy).current, candidate)
                tree = subprocess.check_output(['git', 'write-tree'], cwd=copy, text=True).strip()
                self.assertEqual(tree, result['tree'])
                self.assertEqual(read_state(ROOT).current, current)
                staged = Path(tmp) / 'publisher'
                subprocess.run(['git', 'clone', '-q', '--no-local', str(ROOT), str(staged)], check=True)
                evidence = json.loads((output / 'release.json').read_text())
                evidence.update(run='100', attempt='1')
                env = {'GITHUB_SHA': base, 'GITHUB_RUN_ID': '100', 'PREPARE_ATTEMPT': '1'}
                with patch.object(prepare, 'verify_sources'):
                    staged_pair, staged_tree = publish.stage_candidate(staged, evidence, (output / 'candidate.patch').read_bytes(), env)
                self.assertEqual((staged_pair, staged_tree), (candidate, result['tree']))

    def test_discovery_after_two_rotations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ('automation', 'gui-wm/umbriel', 'gui-libs/xdg-desktop-portal-umbriel'):
                shutil.copytree(ROOT / name, root / name)
            for name in ('README.md', 'README.en.md'):
                shutil.copyfile(ROOT / name, root / name)
            for sha in ('1' * 40, '2' * 40):
                current = read_state(root).current
                rotate(root, Pair(self.next_release(current.umbriel, sha), current.portal))
                current = read_state(root).current
                candidate = self.next_release(current.umbriel, '3' * 40)
                class Client:
                    def open_automation_pr(self): return None
                    def release_tags(self, repo):
                        return {candidate.version: 'v' + candidate.version} if repo.endswith('/umbriel') else {}
                    def tag_sha(self, repo, tag): return candidate.sha
                    def content(self, repo, path, sha): return candidate.version
                    def file_sha(self, repo, path, sha): return 'd' * 40
                result = watcher.discover(Client(), base_commit='c' * 40, repository_root=root)
                self.assertEqual(result.outcome, 'candidate')
                self.assertEqual(result.pair['umbriel']['version'], candidate.version)

    def test_cache_exclusion_does_not_allow_other_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp) / 'copy'
            subprocess.run(['git', 'clone', '-q', '--no-local', str(ROOT), str(workspace)], check=True)
            state = read_state(workspace)
            cache = workspace / 'metadata/md5-cache/gui-wm/umbriel-1.0.0'
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text('generated cache')
            prepare.validate_candidate_paths(workspace, state, state)
            (workspace / 'metadata/unexpected').write_text('unexpected')
            with self.assertRaises(prepare.PrepareError):
                prepare.validate_candidate_paths(workspace, state, state)

    def test_strict_policy_rejects_unaccepted_ebuild(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ('automation', 'gui-wm/umbriel', 'gui-libs/xdg-desktop-portal-umbriel'):
                shutil.copytree(ROOT / name, root / name)
            validate_state_ebuilds(root, strict=True)
            (root / 'gui-wm/umbriel/umbriel-9.9.9.ebuild').write_text('EAPI=8\n')
            with self.assertRaises(PolicyError):
                validate_state_ebuilds(root, strict=True)

    def test_git_archive_verifies_commit_and_truncation(self):
        base = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'source.tar.gz'
            path.write_bytes(subprocess.check_output(['git', 'archive', '--format=tar.gz', 'HEAD'], cwd=ROOT))
            prepare.verify_git_archive(path, base)
            with self.assertRaises(prepare.PrepareError):
                prepare.verify_git_archive(path, 'f' * 40)
            data = path.read_bytes()
            path.write_bytes(data[:-20])
            with self.assertRaises(prepare.PrepareError):
                prepare.verify_git_archive(path, base)

    def test_manifest_validation_rejects_malformed_entries(self):
        with self.assertRaises(prepare.PrepareError):
            prepare.manifest_entries('DIST bad 1 BLAKE2B a SHA512 b\n')
        fields = ['DIST', 'example.tar.gz', '1', 'BLAKE2B', 'a' * 128, 'SHA512', 'b' * 128]
        line = ' '.join(fields) + '\n'
        self.assertEqual(prepare.manifest_entries(line)['example.tar.gz'], fields)
        with self.assertRaises(prepare.PrepareError):
            prepare.manifest_entries(line + line)


if __name__ == '__main__':
    unittest.main()
