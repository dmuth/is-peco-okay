"""Run the shell commands with local transport substitutes, without S3 access."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from api.lib import db, sqlite_lifecycle


ROOT = Path(__file__).resolve().parents[1]


#
# Exercise backup scripts with local AWS and uv substitutes instead of S3.
#
class BackupScriptTests(unittest.TestCase):
    #
    # Create an isolated database fixture and register temporary-directory cleanup.
    #
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        #
        # Copy the real scripts into the isolated fixture directory.
        #
        for name in ('backup-db.sh', 'restore-db.sh'):
            shutil.copyfile(ROOT / 'bin' / name, self.bin / name)
        self.live = self.root / 'live.sqlite'
        db._initialize_database(self.live)
        self.backup = self.root / 'source.gz'
        sqlite_lifecycle.backup(self.live, self.backup)
        self.environment = {
            **os.environ,
            'PATH': f'{self.bin}{os.pathsep}{os.environ["PATH"]}',
            'PYTHONPATH': str(ROOT),
            'UV_PROJECT_ENVIRONMENT': '/app/.venv',
            'SQLITE_DATABASE_PATH': str(self.live),
            'PECO_BACKUPS_S3_PREFIX': 's3://example/backups',
            'LOCAL_BACKUP': str(self.backup),
            'AWS_LOG': str(self.root / 'aws.log'),
        }
        self.executable('uv', '''import os, sys
os.execv(sys.executable, [sys.executable, *sys.argv[3:]])
''')
        self.executable('aws', '''import os, shutil, sys
from pathlib import Path
with open(os.environ['AWS_LOG'], 'a') as log:
    log.write(' '.join(sys.argv[1:]) + '\\n')
if sys.argv[2] == 'ls':
    print('2026-11-29 01:00:00 123 backups/db-20261129T010000.gz')
    print('2026-11-29 02:00:00 123 backups/db-20261129T020000.gz')
    print('2026-11-29 03:00:00 123 backups/nested/db-20261129T030000.gz')
    print('2026-11-29 04:00:00 123 backups/unrelated.gz')
elif sys.argv[2] == 'cp':
    if os.environ.get('FAIL_COPY'):
        sys.exit(1)
    if sys.argv[3].startswith('s3://'):
        shutil.copyfile(os.environ['LOCAL_BACKUP'], sys.argv[4])
''')

    #
    # Create an executable Python transport substitute in the fixture PATH.
    #
    def executable(self, name, code):
        path = self.bin / name
        path.write_text(f'#!{sys.executable}\n{code}')
        path.chmod(0o755)

    #
    # Run the copied shell script with isolated transport and capture its result.
    #
    def run_script(self, name):
        return subprocess.run(
            ['bash', str(self.bin / name)], env=self.environment,
            capture_output=True, text=True, timeout=20,
        )

    #
    # Verify restore ignores nested and unrelated objects and cleans its download.
    #
    def test_restore_selects_latest_recognized_direct_child(self):
        result = self.run_script('restore-db.sh')
        self.assertEqual(result.returncode, 0, result.stderr)
        log = (self.root / 'aws.log').read_text()
        self.assertIn('cp s3://example/backups/db-20261129T020000.gz', log)
        self.assertNotIn('cp s3://example/backups/nested/', log)
        self.assertFalse(list(self.root.glob('*.backup.*')))

    #
    # Verify failed downloads preserve live bytes and report failure without success output.
    #
    def test_download_failure_preserves_database_and_returns_failure(self):
        original = self.live.read_bytes()
        self.environment['FAIL_COPY'] = '1'
        result = self.run_script('restore-db.sh')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.live.read_bytes(), original)
        self.assertFalse(list(self.root.glob('*.backup.*')))
        self.assertNotIn('# OK:', result.stdout)

    #
    # Verify failed uploads retain a usable local snapshot and skip remote pruning.
    #
    def test_upload_failure_retains_snapshot_and_skips_pruning(self):
        self.environment['FAIL_COPY'] = '1'
        result = self.run_script('backup-db.sh')
        self.assertNotEqual(result.returncode, 0)
        snapshots = list(self.root.glob('db-*.gz'))
        self.assertEqual(len(snapshots), 1)
        sqlite_lifecycle.restore(snapshots[0], self.root / 'check.sqlite')
        self.assertNotIn('s3 ls', (self.root / 'aws.log').read_text())
        self.assertNotIn('# OK:', result.stdout)

    #
    # Verify malformed downloads leave the installed database unchanged.
    #
    def test_invalid_download_preserves_database(self):
        original = self.live.read_bytes()
        self.backup.write_bytes(b'not gzip')
        result = self.run_script('restore-db.sh')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.live.read_bytes(), original)
        self.assertFalse(list(self.root.glob('*.backup.*')))
