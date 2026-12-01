"""Synthetic helper checks only: never invoke the rehearsal or its sandbox runner."""
import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'tools/rehearse_nov08_checkpoint.py'
SPEC = importlib.util.spec_from_file_location('nov08_safety_helpers', SCRIPT)
HELPERS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(HELPERS)


class ManifestSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.tree = Path(self.temp.name)
        (self.tree / 'source.py').write_bytes(b'fixture source\n')
        self.manifest = {'app/source.py': {'sha256': hashlib.sha256(b'fixture source\n').hexdigest()}}

    def verify(self, allow_links=False):
        HELPERS.verify_tree(self.tree, self.manifest, 'app/', allow_links)

    def test_exact_tree_accepted(self):
        self.verify()

    def test_missing_file_rejected(self):
        (self.tree / 'source.py').unlink()
        with self.assertRaises(RuntimeError):
            self.verify()

    def test_unlisted_file_rejected(self):
        (self.tree / 'unlisted.py').write_text('fixture')
        with self.assertRaises(RuntimeError):
            self.verify()

    def test_changed_file_rejected(self):
        (self.tree / 'source.py').write_text('changed')
        with self.assertRaises(RuntimeError):
            self.verify()

    def test_source_symlink_rejected_even_if_listed(self):
        (self.tree / 'alias.py').symlink_to('source.py')
        self.manifest['app/alias.py'] = {'link': 'source.py'}
        with self.assertRaises(RuntimeError):
            self.verify()

    def test_runtime_internal_link_accepted(self):
        (self.tree / 'alias.py').symlink_to('source.py')
        self.manifest['app/alias.py'] = {'link': 'source.py'}
        self.verify(allow_links=True)

    def test_external_link_rejected_even_if_listed(self):
        (self.tree / 'external').symlink_to('/etc/passwd')
        self.manifest['app/external'] = {'link': '/etc/passwd'}
        with self.assertRaises(RuntimeError):
            self.verify(allow_links=True)


if __name__ == '__main__':
    unittest.main()
