import sqlite3
import unittest
from datetime import date
from html import unescape
from unittest.mock import patch

from ponto_apoio import create_app
from ponto_apoio.database import SCHEMA
from ponto_apoio.services.students import add_student, archive_student
from ponto_apoio.services.campaigns import create_campaign, archive_campaign, set_campaign_status
from ponto_apoio.services.weekly_goals import ensure_week, monday


class StudentHistoryTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        add_student(self.db, 'João Silva')
        self.student = self.db.execute('SELECT id FROM students').fetchone()[0]
        with patch('ponto_apoio.init_database'):
            self.app = create_app()
        self.app.config['TESTING'] = True
        self.client = self.app.test_client()
        self.db_patch = patch('ponto_apoio.routes.students.get_db', return_value=self.db)
        self.db_patch.start()
        self.campaign_db_patch = patch('ponto_apoio.routes.campaigns.get_db', return_value=self.db)
        self.campaign_db_patch.start()
        with self.client.session_transaction() as session:
            session['_csrf_token'] = 'token'

    def tearDown(self):
        self.campaign_db_patch.stop()
        self.db_patch.stop()
        self.db.close()

    def test_history_includes_archived_records_and_excludes_other_students(self):
        campaign = create_campaign(self.db, 'Outreach antigo', 'Olá')
        self.db.execute("UPDATE sends SET status='sent', sent_at='2026-11-25T10:00:00' WHERE campaign_id=? AND student_id=?", (campaign, self.student))
        archive_campaign(self.db, campaign, '2026-11-26')
        week = date(2026, 11, 23)
        ensure_week(self.db, week)
        self.db.execute(
            "INSERT INTO weekly_contacts (week_start, day, student_id) VALUES (?, ?, ?)",
            (week.isoformat(), 2, self.student),
        )
        archive_student(self.db, self.student, '2026-11-26')
        add_student(self.db, 'Outra Pessoa')
        other = self.db.execute("SELECT id FROM students WHERE full_name='Outra Pessoa'").fetchone()[0]
        self.db.execute(
            "INSERT INTO weekly_contacts (week_start, day, student_id) VALUES (?, ?, ?)",
            (week.isoformat(), 3, other),
        )
        response = self.client.get(f'/students/{self.student}/history')
        self.assertEqual(response.status_code, 200)
        self.assertIn('João Silva'.encode(), response.data)
        self.assertIn(b'Outreach antigo', response.data)
        self.assertIn(b'Convites para reuni', response.data)
        self.assertIn(b'2026-11-25T10:00:00', response.data)
        self.assertIn(f'/campaigns/{campaign}/archive-view'.encode(), response.data)
        self.assertNotIn(b'Mensagens de parab', response.data)
        self.assertNotIn(b'Enviar outreach', response.data)

    def test_student_can_review_and_confirm_only_their_open_campaigns(self):
        self.db.execute("UPDATE students SET phone='12025550101' WHERE id=?", (self.student,))
        pending = create_campaign(self.db, "Pendências abertas", "Olá, {nome}! Nova mensagem.")
        sent = create_campaign(self.db, "Boas-vindas abertas", "Mensagem revisada")
        closed = create_campaign(self.db, "Campanha encerrada", "Prévia encerrada")
        set_campaign_status(self.db, closed, "closed")
        unrelated = create_campaign(self.db, "Outra atribuição", "Prévia de outra carteira")
        self.db.execute("DELETE FROM sends WHERE campaign_id=? AND student_id=?", (unrelated, self.student))
        self.db.execute(
            "UPDATE sends SET status='sent', sent_at='2026-11-25T10:00:00', message_preview_at_send=? WHERE campaign_id=?",
            ("Olá, João! Prévia original.", sent),
        )
        self.db.commit()
        url = f"/students/{self.student}/history"
        html = self.client.get(url).get_data(as_text=True)
        self.assertIn("Enviar outreach", html)
        self.assertNotIn("Enviar outreach", self.client.get("/students").get_data(as_text=True))
        open_outreaches = html.split('id="enviar-outreach"', 1)[1].split('aria-labelledby="contacts-title"')[0]
        for expected in ("Pendências abertas", "Olá, João! Nova mensagem.", "Boas-vindas abertas",
                         "Olá, João! Prévia original.", "Pendente", "Enviado"):
            self.assertIn(expected, open_outreaches)
        self.assertNotIn("Campanha encerrada", open_outreaches)
        self.assertNotIn("Outra atribuição", html)
        self.assertIn("Campanha encerrada", html)
        self.assertEqual(html.count("Marcar enviado"), 1)
        self.assertIn("phone=12025550101&text=Ol%C3%A1%2C%20Jo%C3%A3o", unescape(html))

        form = {"_csrf_token": "token", "status": "sent", "return_to": "student",
                "week": monday(date.today()).isoformat(), "outreach_type": "weekly"}
        self.client.post(f"/campaigns/{closed}/students/{self.student}/status", data=form)
        self.client.post(f"/campaigns/{unrelated}/students/{self.student}/status", data=form)
        self.assertEqual(self.db.execute("SELECT status FROM sends WHERE campaign_id=?", (closed,)).fetchone()[0], "pending")
        self.assertIsNone(self.db.execute("SELECT * FROM weekly_outreach").fetchone())
        response = self.client.post(f"/campaigns/{pending}/students/{self.student}/status", data=form, follow_redirects=True)
        self.assertEqual(response.request.path, url)
        self.assertIn("Envio registrado.".encode(), response.data)
        self.assertNotIn(b"Marcar enviado", response.data)
        record = self.db.execute("SELECT status, message_preview_at_send FROM sends WHERE campaign_id=?", (pending,)).fetchone()
        self.assertEqual(tuple(record), ("sent", "Olá, João! Nova mensagem."))
        self.assertEqual(self.db.execute("SELECT outreach_type FROM weekly_outreach").fetchone()[0], "weekly")
        campaign = self.client.get(f"/campaigns/{pending}").get_data(as_text=True)
        self.assertIn("1 de 1 enviados", campaign)

    def test_empty_and_missing_student(self):
        response = self.client.get(f'/students/{self.student}/history')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Nenhum contato identificado', response.data)
        self.assertEqual(self.client.get('/students/9999/history').status_code, 404)
        self.assertIn(f'/students/{self.student}/history'.encode(), self.client.get('/students').data)


if __name__ == '__main__':
    unittest.main()
