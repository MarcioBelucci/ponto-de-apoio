import os
import socket
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from ponto_apoio.database import SCHEMA
from ponto_apoio.restore_backup import reserve_port, restore_backup


def make_db(path, name):
    with closing(sqlite3.connect(path)) as db:
        db.executescript(SCHEMA)
        db.execute("INSERT INTO students (full_name, first_name) VALUES (?, ?)", (name, name))
        db.commit()


def student_name(path):
    with closing(sqlite3.connect(path)) as db:
        return db.execute("SELECT full_name FROM students").fetchone()[0]


class RestoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.current = self.folder / 'outreaches.db'
        self.selected = self.folder / 'backup.db'
        make_db(self.current, 'Atual')
        make_db(self.selected, 'Anterior')

    def tearDown(self):
        self.temp.cleanup()

    def test_restore_preserves_previous_database_and_can_be_reversed(self):
        previous = restore_backup(self.selected, self.current)
        self.assertEqual(student_name(self.current), 'Anterior')
        self.assertEqual(student_name(previous), 'Atual')
        second = restore_backup(previous, self.current)
        self.assertEqual(student_name(self.current), 'Atual')
        self.assertEqual(student_name(second), 'Anterior')
        self.assertNotEqual(previous, second)

    def test_invalid_and_same_file_leave_current_unchanged(self):
        invalid = self.folder / 'invalid.db'
        invalid.write_bytes(b'not sqlite')
        with self.assertRaises(sqlite3.DatabaseError):
            restore_backup(invalid, self.current)
        with self.assertRaises(ValueError):
            restore_backup(self.current, self.current)
        self.assertEqual(student_name(self.current), 'Atual')
        self.assertFalse(list(self.folder.glob('antes-da-restauracao-*.db')))

    def test_incompatible_database_is_rejected(self):
        incompatible = self.folder / 'other.db'
        with closing(sqlite3.connect(incompatible)) as db:
            db.execute('CREATE TABLE something (id INTEGER)')
            db.commit()
        with self.assertRaises(ValueError):
            restore_backup(incompatible, self.current)
        self.assertEqual(student_name(self.current), 'Atual')

    def test_failed_replace_keeps_original_and_pre_restore_copy(self):
        with patch('ponto_apoio.restore_backup.os.replace', side_effect=PermissionError('blocked')):
            with self.assertRaises(OSError):
                restore_backup(self.selected, self.current)
        self.assertEqual(student_name(self.current), 'Atual')
        backups = list(self.folder.glob('antes-da-restauracao-*.db'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(student_name(backups[0]), 'Atual')
        self.assertFalse(list(self.folder.glob('restauracao-*.db')))

    def test_current_wal_blocks_restore(self):
        sidecar = Path(str(self.current) + '-wal')
        sidecar.write_bytes(b'')
        with self.assertRaises(ValueError):
            restore_backup(self.selected, self.current)
        sidecar.unlink()
        self.assertEqual(student_name(self.current), 'Atual')

    def test_port_in_use_is_reported(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            try:
                listener.bind(('127.0.0.1', 5000))
                listener.listen(1)
            except OSError:
                self.skipTest('Porta 5000 já está ocupada por outro processo')
            with self.assertRaises(ValueError):
                with reserve_port():
                    pass


if __name__ == '__main__':
    unittest.main()
