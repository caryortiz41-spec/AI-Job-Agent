"""Privacy checks fail closed and examine immutable Git index blobs."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from tools import github_publish_audit as audit

class GitHubPublishAuditTests(unittest.TestCase):
    def test_sensitive_paths_blocked(self):
        for path in ['.env','data/jobs.sqlite','resumes/master.pdf',
                     'backups/export.zip','app/.env.production','agent-workspaces/state.py']:
            with self.subTest(path=path):
                self.assertTrue(audit.path_reasons(path))
        self.assertEqual(audit.path_reasons('app/agent.py'),[])
    def test_secrets_blocked_without_exposing_values(self):
        self.assertIn('private-key material',audit.content_reasons(b'-----BEGIN ' + b'PRIVATE KEY-----'))
        self.assertIn('personal email address',audit.content_reasons(b'contact@' + b'example-real.net'))
        self.assertIn('personal name or workstation path',audit.content_reasons(b'/home/or' + b'tiz/'))
        self.assertEqual(audit.content_reasons(b'contact@example.com'),[])
        self.assertEqual(audit.content_reasons(b'candidate@example.invalid'),[])
        self.assertIn('personal email address',audit.content_reasons(b'candidate@' + b'example.invalid.evil.org'))
    def test_uses_staged_blob_not_changed_working_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            def command(*args):return subprocess.check_output(['git','-C',directory,*args])
            command('init','-q'); (root/'safe.py').write_text('message = "hello"\n')
            command('add','safe.py')
            (root/'safe.py').write_text('email = "person@' + 'private-mail.net"\n')
            with patch.object(audit,'git',side_effect=lambda *args:command(*args)):
                count,issues=audit.scan_index()
                self.assertEqual((count,issues),(1,[]))
                command('add','safe.py')
                count,issues=audit.scan_index()
                self.assertEqual(count,1)
                self.assertEqual(issues[0][0],'safe.py')
                self.assertIn('personal email address',issues[0][1])
    def test_index_path_exclusion(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            def command(*args):return subprocess.check_output(['git','-C',directory,*args])
            command('init','-q');(root/'data').mkdir()
            (root/'data'/'record.db').write_text('do not publish')
            command('add','data/record.db')
            with patch.object(audit,'git',side_effect=lambda *args:command(*args)):
                count,issues=audit.scan_index()
            self.assertEqual(count,1)
            self.assertIn('private/local directory or environment file',issues[0][1])

if __name__=='__main__':unittest.main()
