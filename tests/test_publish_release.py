from __future__ import annotations

import sys
import subprocess
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import publish_release as publish
from overlay_policy import PolicyError


class PublishPreflightTests(unittest.TestCase):
    def setUp(self):
        self.base = 'a' * 40
        self.env = {'GITHUB_REPOSITORY': publish.REPOSITORY, 'GITHUB_REF': publish.MAIN_REF,
                    'GITHUB_WORKFLOW_REF': f'{publish.REPOSITORY}/.github/workflows/release-watcher.yml@{publish.MAIN_REF}',
                    'GITHUB_EVENT_NAME': 'schedule', 'DRY_RUN': 'false', 'PREPARE_RESULT': 'success',
                    'GITHUB_SHA': self.base, 'GITHUB_RUN_ID': '100', 'GITHUB_RUN_ATTEMPT': '2',
                    'PREPARE_ATTEMPT': '1', 'ARTIFACT_ID': '200', 'ARTIFACT_DIGEST': 'b' * 64}
        self.jobs = {'total_count': 1, 'jobs': [{'name': 'Update / Prepare', 'head_sha': self.base,
                                                  'run_id': 100, 'run_attempt': 1, 'conclusion': 'success'}]}
        self.artifact = {'id': 200, 'name': 'release-handoff-100-1', 'digest': 'sha256:' + 'b' * 64,
                         'expired': False, 'workflow_run': {'id': 100, 'head_sha': self.base, 'head_branch': 'main'}}

    @staticmethod
    def update_fixture_manifests(root, before):
        from overlay_policy import ebuild_path, read_state
        from prepare_release import distfile
        after = read_state(root)
        for name in ('umbriel', 'portal'):
            old = {distfile(name, getattr(pair, name)) for pair in (before.current, before.previous) if pair}
            new = {distfile(name, getattr(pair, name)) for pair in (after.current, after.previous) if pair}
            if old != new:
                manifest = root / Path(ebuild_path(name, getattr(after.current, name).version)).parent / 'Manifest'
                with manifest.open('a') as stream:
                    stream.write('# fixture\n')

    def test_fixture_manifest_changes_follow_each_pair_rotation(self):
        from overlay_policy import Package, Pair, State
        current = Pair(Package('1.0.0', '1' * 40), Package('1.0.0', '2' * 40))
        after = State(Pair(Package('2.0.0', '3' * 40), current.portal), current)
        for previous_portal, portal_changed in ((current.portal, False), (Package('0.9.0', '4' * 40), True)):
            before = State(current, Pair(Package('0.9.0', '5' * 40), previous_portal))
            with self.subTest(portal_changed=portal_changed), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                for name in ('gui-wm/umbriel', 'gui-libs/xdg-desktop-portal-umbriel'):
                    (root / name).mkdir(parents=True)
                    (root / name / 'Manifest').write_text('original\n')
                with patch('overlay_policy.read_state', return_value=after):
                    self.update_fixture_manifests(root, before)
                self.assertIn('# fixture', (root / 'gui-wm/umbriel/Manifest').read_text())
                self.assertEqual('# fixture' in (root / 'gui-libs/xdg-desktop-portal-umbriel/Manifest').read_text(), portal_changed)

    def test_artifact_tied_to_successful_original_attempt(self):
        with patch.object(publish, 'verify_checkout'), patch.object(publish, 'verify_origin'), \
             patch.object(publish, 'verify_remote_base'), patch.object(publish, 'gh_api', side_effect=[self.jobs, self.artifact]) as api:
            publish.publication_preflight(Path('/tmp'), self.env, {})
        self.assertIn('/attempts/1/jobs', api.call_args_list[0].args[0])
        for change in ({'expired': True}, {'id': 201}, {'digest': 'sha256:' + 'c' * 64}, {'name': 'wrong'}):
            with self.subTest(change=change), patch.object(publish, 'verify_checkout'), patch.object(publish, 'verify_origin'), \
                 patch.object(publish, 'verify_remote_base'), patch.object(publish, 'gh_api', side_effect=[self.jobs, {**self.artifact, **change}]), \
                 self.assertRaises(PolicyError):
                publish.publication_preflight(Path('/tmp'), self.env, {})

    def test_dry_run_and_untrusted_context_rejected_before_io(self):
        for change in ({'DRY_RUN': 'true'}, {'GITHUB_REF': 'refs/heads/other'}, {'PREPARE_RESULT': 'failure'},
                       {'GITHUB_WORKFLOW_REF': 'untrusted'}):
            with self.subTest(change=change), patch.object(publish, 'gh_api') as api, self.assertRaises(PolicyError):
                publish.publication_preflight(Path('/tmp'), {**self.env, **change}, {})
            api.assert_not_called()

    def test_stale_base_and_open_automation_conflicts(self):
        with patch.object(publish, 'remote_ref', return_value='f' * 40), self.assertRaises(PolicyError):
            publish.verify_remote_base(Path('/tmp'), self.base, {})
        own = {'title': 'other', 'head': {'ref': 'automation/umbriel-old', 'repo': {'full_name': publish.REPOSITORY}}}
        with patch.object(publish, 'gh_api', side_effect=[[[]], [[own]]]) as api:
            exact, conflicts = publish.pull_requests('automation/umbriel-new', 'new title')
        self.assertEqual(exact, [])
        self.assertEqual(conflicts, [own])
        self.assertTrue(all('state=open' in call.args for call in api.call_args_list))

    def test_candidate_patch_tampering_is_rejected(self):
        import prepare_release
        from overlay_policy import Package, Pair, pair_payload, read_state
        from prepare_release import rotate
        root = Path(__file__).resolve().parents[1]
        base = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip()
        current = read_state(root).current
        candidate = Pair(Package(f"{int(current.umbriel.version.split('.')[0]) + 1}.0.0", '1' * 40), current.portal)
        with tempfile.TemporaryDirectory() as temp:
            prepared, target = Path(temp) / 'prepared', Path(temp) / 'target'
            for path in (prepared, target):
                subprocess.run(['git', 'clone', '-q', '--no-local', str(root), str(path)], check=True)
            before = read_state(prepared)
            rotate(prepared, candidate)
            self.update_fixture_manifests(prepared, before)
            subprocess.run(['git', 'add', '-A'], cwd=prepared, check=True)
            tree = subprocess.check_output(['git', 'write-tree'], cwd=prepared, text=True).strip()
            patch_data = subprocess.check_output(['git', 'diff', '--cached', '--binary', '--full-index', '--no-renames'], cwd=prepared)
            evidence = {'base': base, 'tree': tree, 'run': '100', 'attempt': '1', 'pair': pair_payload(candidate),
                        'release_tags': {}, 'packaging_changes': {}, 'archives': {}, 'resolver': 'passed'}
            env = {'GITHUB_SHA': base, 'GITHUB_RUN_ID': '100', 'PREPARE_ATTEMPT': '1'}
            with patch.object(prepare_release, 'verify_sources'), patch.object(prepare_release, 'verify_manifests'):
                observed, result_tree = publish.stage_candidate(target, evidence, patch_data, env)
                self.assertEqual((observed, result_tree), (candidate, tree))
            other = Path(temp) / 'other'
            subprocess.run(['git', 'clone', '-q', '--no-local', str(root), str(other)], check=True)
            with patch.object(prepare_release, 'verify_sources'), patch.object(prepare_release, 'verify_manifests'), \
                 self.assertRaisesRegex(PolicyError, 'Candidate tree differs'):
                publish.stage_candidate(other, {**evidence, 'tree': 'f' * 40}, patch_data, env)

    def test_candidate_rejects_unexpected_paths_modes_and_readme_changes(self):
        import prepare_release
        from overlay_policy import Package, Pair, pair_payload, read_state
        from prepare_release import rotate
        root = Path(__file__).resolve().parents[1]
        base = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip()
        current = read_state(root).current
        candidate = Pair(Package(f"{int(current.umbriel.version.split('.')[0]) + 1}.0.0", '1' * 40), current.portal)
        with tempfile.TemporaryDirectory() as temp:
            prepared = Path(temp) / 'prepared'
            subprocess.run(['git', 'clone', '-q', '--no-local', str(root), str(prepared)], check=True)
            before = read_state(prepared)
            rotate(prepared, candidate)
            self.update_fixture_manifests(prepared, before)
            subprocess.run(['git', 'add', '-A'], cwd=prepared, check=True)
            for change in ('path', 'mode', 'readme'):
                variant, target = Path(temp) / ('variant-' + change), Path(temp) / ('target-' + change)
                shutil.copytree(prepared, variant)
                subprocess.run(['git', 'clone', '-q', '--no-local', str(root), str(target)], check=True)
                if change == 'path':
                    (variant / 'unexpected').write_text('unexpected')
                    subprocess.run(['git', 'add', 'unexpected'], cwd=variant, check=True)
                elif change == 'mode':
                    subprocess.run(['git', 'update-index', '--chmod=+x', 'README.md'], cwd=variant, check=True)
                else:
                    with (variant / 'README.md').open('a') as stream: stream.write('unexpected text\n')
                    subprocess.run(['git', 'add', 'README.md'], cwd=variant, check=True)
                tree = subprocess.check_output(['git', 'write-tree'], cwd=variant, text=True).strip()
                patch_data = subprocess.check_output(['git', 'diff', '--cached', '--binary', '--full-index', '--no-renames'], cwd=variant)
                evidence = {'base': base, 'tree': tree, 'run': '100', 'attempt': '1', 'pair': pair_payload(candidate),
                            'release_tags': {}, 'packaging_changes': {}, 'archives': {}, 'resolver': 'passed'}
                env = {'GITHUB_SHA': base, 'GITHUB_RUN_ID': '100', 'PREPARE_ATTEMPT': '1'}
                with self.subTest(change=change), patch.object(prepare_release, 'verify_sources'), \
                     patch.object(prepare_release, 'verify_manifests'), self.assertRaises(PolicyError):
                    publish.stage_candidate(target, evidence, patch_data, env)

    def test_retry_reuses_matching_branch_and_existing_draft(self):
        from overlay_policy import Package, Pair, read_state
        current = read_state(Path(__file__).resolve().parents[1]).current
        candidate = Pair(Package(f"{int(current.umbriel.version.split('.')[0]) + 1}.0.0", '1' * 40), current.portal)
        head, tree = 'd' * 40, 'c' * 40
        pr = {'state': 'open', 'draft': True, 'head': {'sha': head},
              'base': {'ref': 'main', 'sha': self.base, 'repo': {'full_name': publish.REPOSITORY}},
              'html_url': 'https://github.com/vovanbl411/umbriel-overlay/pull/1'}
        def git(root, *args, **kwargs):
            if args[:3] == ('rev-parse', 'FETCH_HEAD', 'FETCH_HEAD^{tree}'):
                return f'{head}\n{tree}\n'.encode()
            if args[:4] == ('rev-list', '--parents', '-n', '1'):
                return f'{head} {self.base}\n'.encode()
            return b''
        with patch.object(publish, 'verify_remote_base'), patch.object(publish, 'remote_ref', return_value=head), \
             patch.object(publish, 'pull_requests', return_value=([pr], [])), \
             patch.object(publish, 'git', side_effect=git), patch.object(publish.subprocess, 'run') as command:
            self.assertEqual(publish.publish_candidate(Path('/tmp'), candidate, tree, {'base': self.base}, {}), pr['html_url'])
        command.assert_not_called()
        with patch.object(publish, 'verify_remote_base'), patch.object(publish, 'remote_ref', return_value=head), \
             patch.object(publish, 'pull_requests', return_value=([], [])), \
             patch.object(publish, 'git', side_effect=git), self.assertRaisesRegex(PolicyError, 'Existing branch differs'):
            publish.publish_candidate(Path('/tmp'), candidate, 'f' * 40, {'base': self.base}, {})

    def test_partial_publication_reuses_branch_without_push(self):
        from overlay_policy import Package, Pair, read_state
        current = read_state(Path(__file__).resolve().parents[1]).current
        candidate = Pair(Package(f"{int(current.umbriel.version.split('.')[0]) + 1}.0.0", '1' * 40), current.portal)
        head, tree = 'd' * 40, 'c' * 40
        pr = {'state': 'open', 'draft': True, 'head': {'sha': head},
              'base': {'ref': 'main', 'sha': self.base, 'repo': {'full_name': publish.REPOSITORY}},
              'html_url': 'https://github.com/vovanbl411/umbriel-overlay/pull/1'}
        calls = []
        def git(root, *args, **kwargs):
            calls.append(args[0])
            if args[:3] == ('rev-parse', 'FETCH_HEAD', 'FETCH_HEAD^{tree}'):
                return f'{head}\n{tree}\n'.encode()
            if args[:4] == ('rev-list', '--parents', '-n', '1'):
                return f'{head} {self.base}\n'.encode()
            return b''
        evidence = {'base': self.base, 'run': '100', 'attempt': '1', 'release_tags': {}, 'packaging_changes': {}}
        with patch.object(publish, 'verify_remote_base'), patch.object(publish, 'remote_ref', return_value=head), \
             patch.object(publish, 'pull_requests', side_effect=[([], []), ([], []), ([pr], [])]), \
             patch.object(publish, 'git', side_effect=git), patch.object(publish.subprocess, 'run') as command, \
             patch('overlay_policy.read_state', return_value=SimpleNamespace(previous=current)):
            self.assertEqual(publish.publish_candidate(Path('/tmp'), candidate, tree, evidence, {}), pr['html_url'])
        self.assertNotIn('push', calls)
        self.assertNotIn('commit', calls)
        self.assertIn('--draft', command.call_args.args[0])

    def test_publishes_one_and_both_components_using_verified_candidate(self):
        from overlay_policy import Package, Pair, read_state
        current = read_state(Path(__file__).resolve().parents[1]).current
        newer_um = Package(f'{int(current.umbriel.version.split('.')[0]) + 1}.0.0', '1' * 40)
        newer_portal = Package(f'{int(current.portal.version.split('.')[0]) + 1}.0.0', '2' * 40)
        for candidate in (Pair(newer_um, current.portal), Pair(current.umbriel, newer_portal), Pair(newer_um, newer_portal)):
            with self.subTest(candidate=candidate):
                tree, commit = 'c' * 40, 'd' * 40
                branch = f'automation/umbriel-release-{candidate.umbriel.sha[:12]}-{candidate.portal.sha[:12]}'
                ref = 'refs/heads/' + branch
                pr = {'state': 'open', 'draft': True, 'head': {'sha': commit},
                      'base': {'ref': 'main', 'sha': self.base, 'repo': {'full_name': publish.REPOSITORY}},
                      'html_url': 'https://github.com/vovanbl411/umbriel-overlay/pull/1'}
                evidence = {'base': self.base, 'run': '100', 'attempt': '1', 'release_tags': {}, 'packaging_changes': {}}
                def git(root, *args, **kwargs):
                    if args[:2] == ('rev-parse', 'HEAD'):
                        return (commit + '\n').encode()
                    if args[:3] == ('rev-parse', 'HEAD^{tree}', 'HEAD^'):
                        return f'{tree}\n{self.base}\n'.encode()
                    if args[0] == 'push':
                        return f'*\tHEAD:{ref}\t[new branch]\n'.encode()
                    return b''
                with patch.object(publish, 'verify_remote_base'), patch.object(publish, 'remote_ref', side_effect=[None, commit]), \
                     patch.object(publish, 'pull_requests', side_effect=[([], []), ([], []), ([], []), ([pr], [])]), \
                     patch.object(publish, 'git', side_effect=git), patch.object(publish.subprocess, 'run') as command, \
                     patch('overlay_policy.read_state', return_value=SimpleNamespace(previous=current)):
                    self.assertEqual(publish.publish_candidate(Path('/tmp'), candidate, tree, evidence, {}), pr['html_url'])
                self.assertIn('--draft', command.call_args.args[0])
                self.assertIn(branch, command.call_args.args[0])
                body = command.call_args.args[0][command.call_args.args[0].index('--body') + 1]
                for name in ('umbriel', 'portal'):
                    old, new = getattr(current, name), getattr(candidate, name)
                    self.assertIn(old.sha, body)
                    self.assertIn(new.sha, body)
                    if old != new:
                        self.assertIn(f'{old.sha}...{new.sha}', body)


if __name__ == '__main__':
    unittest.main()
