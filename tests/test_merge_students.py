import json
import sqlite3
import unittest
from datetime import date
from unittest.mock import patch

from ponto_apoio import create_app
from ponto_apoio.database import SCHEMA
from ponto_apoio.services.students import add_student, archive_student, import_students
from ponto_apoio.services.campaigns import create_campaign
from ponto_apoio.services.weekly_goals import ensure_week


class MergeTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.executescript(SCHEMA)
        add_student(self.db, 'Ana Silva', phone='111')
        self.source = self.db.execute('SELECT id FROM students').fetchone()[0]
        self.campaign = create_campaign(self.db, 'Teste', 'Olá')
        week = date(2026, 11, 23)
        ensure_week(self.db, week)
        self.db.execute(
            "INSERT INTO weekly_contacts (week_start, day, student_id) VALUES (?, ?, ?)",
            (week.isoformat(), 0, self.source),
        )
        self.db.execute("UPDATE sends SET status='sent', sent_at='2026-11-23T10:00:00' WHERE student_id=?", (self.source,))
        archive_student(self.db, self.source, '2026-11-24')
        add_student(self.db, 'Ana Silva', phone='222')
        self.target = self.db.execute('SELECT MAX(id) FROM students').fetchone()[0]
        self.db.execute(
            "INSERT INTO weekly_contacts (week_start, day, student_id) VALUES (?, ?, ?)",
            (week.isoformat(), 0, self.target),
        )
        self.db.commit()
        with patch('ponto_apoio.init_database'):
            app = create_app()
        app.config['TESTING'] = True
        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session['_csrf_token'] = 'token'
        self.db_patch = patch('ponto_apoio.routes.students.get_db', return_value=self.db)
        self.db_patch.start()

    def tearDown(self):
        self.db_patch.stop()
        self.db.close()

    def test_merge_requires_confirmation_and_preserves_sent_and_audit(self):
        self.db.executemany(
            "INSERT INTO weekly_outreach (week_start, student_id, outreach_type, response_status) VALUES (?, ?, ?, ?)",
            [
                ('2026-11-16', self.source, 'personalized', 'thanks'),
                ('2026-11-23', self.source, 'weekly', 'moderate'),
                ('2026-11-23', self.target, 'ra', None),
            ],
        )
        self.db.execute("UPDATE weekly_outreach SET doc_initial=1 WHERE student_id=?", (self.source,))
        self.db.execute("UPDATE weekly_outreach SET doc_final=1 WHERE student_id=?", (self.target,))
        self.db.commit()
        url = f'/students/{self.source}/merge'
        self.assertIn(b'222', self.client.get(url).data)
        self.client.post(url, data={'_csrf_token': 'token', 'target_id': self.target})
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM student_merges').fetchone()[0], 0)
        response = self.client.post(url, data={'_csrf_token': 'token', 'target_id': self.target, 'confirm': 'yes'})
        self.assertEqual(response.status_code, 302)
        rows = self.db.execute('SELECT student_id, status, sent_at FROM sends WHERE campaign_id=?', (self.campaign,)).fetchall()
        self.assertEqual([tuple(row) for row in rows], [(self.target, 'sent', '2026-11-23T10:00:00')])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM weekly_contacts').fetchone()[0], 1)
        self.assertEqual(self.db.execute('SELECT merged_into FROM students WHERE id=?', (self.source,)).fetchone()[0], self.target)
        tracking = self.db.execute(
            "SELECT week_start, student_id, outreach_type, response_status FROM weekly_outreach ORDER BY week_start"
        ).fetchall()
        self.assertEqual([tuple(row) for row in tracking], [
            ('2026-11-16', self.target, 'personalized', 'thanks'),
            ('2026-11-23', self.target, 'ra', 'moderate'),
        ])
        snapshot = json.loads(self.db.execute('SELECT snapshot FROM student_merges').fetchone()[0])
        self.assertEqual(snapshot['source']['phone'], '111')
        self.assertEqual(snapshot['target']['phone'], '222')
        self.assertEqual(len(snapshot['source_contacts']), 1)
        self.assertEqual(len(snapshot['source_weekly_outreach']), 2)
        self.assertEqual(len(snapshot['target_weekly_outreach']), 1)
        self.assertEqual(len(snapshot['target_contacts']), 1)
        flags = self.db.execute(
            "SELECT doc_initial, doc_significant, doc_final FROM weekly_outreach WHERE week_start='2026-11-23'"
        ).fetchone()
        self.assertEqual(tuple(flags), (1, 0, 1))
        self.assertEqual(self.db.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_archived_name_import_is_flagged_and_no_duplicate_created(self):
        errors = []
        result = import_students(self.db, [['ana silva']], 0, errors=errors)
        self.assertEqual(result, (0, 1))
        self.assertIn('arquivados', errors[0])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM students').fetchone()[0], 2)

    def test_older_database_gets_migration(self):
        from ponto_apoio.database import init_db
        old_db = sqlite3.connect(':memory:')
        try:
            old_db.execute("CREATE TABLE students (id INTEGER PRIMARY KEY, full_name TEXT, first_name TEXT, active INTEGER, archived_at TEXT)")
            old_db.execute("CREATE TABLE weekly_outreach (week_start TEXT, student_id INTEGER, outreach_type TEXT, response_status TEXT, PRIMARY KEY (week_start, student_id))")
            old_db.execute("INSERT INTO weekly_outreach VALUES ('2026-11-23', 1, 'ra', 'thanks')")
            with patch('ponto_apoio.database.get_db', return_value=old_db):
                init_db()
            self.assertIn('merged_into', [row[1] for row in old_db.execute('PRAGMA table_info(students)')])
            self.assertEqual(old_db.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='student_merges'").fetchone()[0], 1)
            self.assertEqual(old_db.execute("SELECT outreach_type, response_status, follow_up_day, doc_initial, doc_significant, doc_final FROM weekly_outreach").fetchone(), ("ra", "thanks", None, 0, 0, 0))
        finally:
            old_db.close()


if __name__ == '__main__':
    unittest.main()
