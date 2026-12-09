from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from overlay_policy import PolicyError
from release_handoff import ARCHIVE_LIMIT, read_artifact


class HandoffTests(unittest.TestCase):
    def test_reads_expected_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'release.json').write_text(json.dumps({'base': 'a' * 40}))
            (root / 'candidate.patch').write_bytes(b'patch')
            self.assertEqual(read_artifact(root), ({'base': 'a' * 40}, b'patch'))

    def test_rejects_unexpected_files_and_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'release.json').write_text('{}')
            (root / 'candidate.patch').write_bytes(b'patch')
            (root / 'extra').write_text('unexpected')
            with self.assertRaises(PolicyError):
                read_artifact(root)
            (root / 'extra').unlink()
            (root / 'candidate.patch').unlink()
            (root / 'candidate.patch').symlink_to(root / 'release.json')
            with self.assertRaises(PolicyError):
                read_artifact(root)

    def test_rejects_oversized_patch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'release.json').write_text('{}')
            (root / 'candidate.patch').write_bytes(b'x' * (ARCHIVE_LIMIT + 1))
            with self.assertRaises(PolicyError):
                read_artifact(root)


if __name__ == '__main__':
    unittest.main()
