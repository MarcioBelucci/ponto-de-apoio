import sqlite3
import unittest
from unittest.mock import patch

from ponto_apoio import create_app
from ponto_apoio.database import SCHEMA


class DropTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(SCHEMA)
        self.student_id = self.db.execute(
            "INSERT INTO students (full_name, first_name) VALUES ('Ana Exemplo', 'Ana')"
        ).lastrowid
        self.db.execute(
            "INSERT INTO weekly_outreach (week_start, student_id, doc_initial) VALUES (?, ?, 1)",
            ("2026-11-23", self.student_id),
        )
        self.db.commit()
        with patch("ponto_apoio.init_database"):
            app = create_app()
        app.testing = True
        self.client = app.test_client()
        self.enterContext(patch("ponto_apoio.routes.drops.get_db", return_value=self.db))
        self.enterContext(patch("ponto_apoio.routes.students.get_db", return_value=self.db))
        with self.client.session_transaction() as session:
            session["_csrf_token"] = "token"

    def record(self, reason="Falta de recurso tecnológico", week="2026-11-25"):
        return self.client.post("/drops", data={
            "_csrf_token": "token",
            "student_id": self.student_id,
            "week": week,
            "reason": reason,
        }, follow_redirects=True)

    def test_drop_archives_student_preserves_history_and_rejects_duplicate(self):
        for reason in (
            "Gathering", "Financeiro", "Problemas emocionais", "Problemas técnicos do portal",
            "Falta de recurso tecnológico", "Dificuldade de adaptação", "Não quis relatar", "Outro",
        ):
            self.assertIn(reason, self.client.get("/drops").get_data(as_text=True))

        response = self.record()
        self.assertEqual(response.status_code, 200)
        self.assertIn("Desistência registrada", response.get_data(as_text=True))
        self.assertNotIn(f'<option value="{self.student_id}">', response.get_data(as_text=True))
        self.assertEqual(tuple(self.db.execute(
            "SELECT week_start, reason FROM student_drops"
        ).fetchone()), ("2026-11-23", "Falta de recurso tecnológico"))
        student = self.db.execute("SELECT active, archived_at FROM students").fetchone()
        self.assertEqual(student["active"], 0)
        self.assertTrue(student["archived_at"])
        self.assertEqual(self.db.execute("SELECT doc_initial FROM weekly_outreach").fetchone()[0], 1)

        history = self.client.get(f"/students/{self.student_id}/history").get_data(as_text=True)
        self.assertIn("Drops registrados", history)
        self.assertIn("Falta de recurso tecnológico", history)
        self.record(reason="Outro")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM student_drops").fetchone()[0], 1)

    def test_invalid_reason_or_week_leaves_student_active(self):
        for reason, week in (("Inválido", "2026-11-25"), ("Outro", "inválida"), ("Outro", "2999-01-01")):
            with self.subTest(reason=reason, week=week):
                self.assertIn("Selecione um aluno", self.record(reason, week).get_data(as_text=True))
                self.assertEqual(self.db.execute("SELECT active FROM students").fetchone()[0], 1)
                self.assertEqual(self.db.execute("SELECT COUNT(*) FROM student_drops").fetchone()[0], 0)

    def test_failed_drop_insert_rolls_back_archiving(self):
        self.db.execute("""
            CREATE TRIGGER reject_drop BEFORE INSERT ON student_drops
            BEGIN SELECT RAISE(ABORT, 'falha simulada'); END
        """)
        with self.assertRaises(sqlite3.IntegrityError):
            self.record()
        self.assertEqual(tuple(self.db.execute(
            "SELECT active, archived_at FROM students"
        ).fetchone()), (1, None))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM student_drops").fetchone()[0], 0)
