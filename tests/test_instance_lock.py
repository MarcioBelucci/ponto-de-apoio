import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ponto_apoio.instance_lock import InstanceBusyError, instance_lock


class InstanceLockTests(unittest.TestCase):
    def test_cross_process_lock_and_release_after_error(self):
        with tempfile.TemporaryDirectory() as folder:
            lock_path = Path(folder) / 'data' / '.ponto-apoio.lock'
            command = [
                sys.executable, '-c',
                'import sys; from ponto_apoio.instance_lock import instance_lock; '
                'lock=instance_lock(sys.argv[1]); lock.__enter__(); lock.__exit__(None,None,None)',
                str(lock_path),
            ]
            with instance_lock(lock_path):
                busy = subprocess.run(command, capture_output=True, text=True, timeout=10)
                self.assertNotEqual(busy.returncode, 0)
                self.assertIn('InstanceBusyError', busy.stderr)
            free = subprocess.run(command, capture_output=True, text=True, timeout=10)
            self.assertEqual(free.returncode, 0, free.stderr)
            with self.assertRaisesRegex(RuntimeError, 'test'):
                with instance_lock(lock_path):
                    raise RuntimeError('test')
            free_again = subprocess.run(command, capture_output=True, text=True, timeout=10)
            self.assertEqual(free_again.returncode, 0, free_again.stderr)
