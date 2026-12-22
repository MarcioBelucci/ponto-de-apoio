import sqlite3
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from ponto_apoio import create_app
from ponto_apoio.database import SCHEMA
from ponto_apoio.services.students import add_student
from ponto_apoio.services.campaigns import create_campaign
from ponto_apoio.services.weekly_goals import monday


class CampaignFilterTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        for number in range(25):
            add_student(self.db, f'Aluno {number:02}')
        add_student(self.db, 'João Silva')
        self.campaign = create_campaign(self.db, 'Campanha', 'Olá, {nome}')
        self.db.commit()
        with patch('ponto_apoio.init_database'):
            self.app = create_app()
        self.app.config['TESTING'] = True
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session['_csrf_token'] = 'token'
        self.db_patch = patch('ponto_apoio.routes.campaigns.get_db', return_value=self.db)
        self.db_patch.start()

    def tearDown(self):
        self.db_patch.stop()
        self.db.close()

    def test_pagination_search_and_filter_preserved_after_status_change(self):
        url = f'/campaigns/{self.campaign}'
        first = self.client.get(url)
        self.assertIn('Página 1 de 2'.encode(), first.data)
        self.assertIn(b'Aluno 19', first.data)
        self.assertNotIn(b'Aluno 20', first.data)
        second = self.client.get(url + '?page=2')
        self.assertIn(b'Aluno 20', second.data)
        filtered = self.client.get(url + '?q=joao&status=pending')
        self.assertIn('João Silva'.encode(), filtered.data)
        self.assertIn(b'0 de 26 enviados', filtered.data)
        student = self.db.execute("SELECT id FROM students WHERE full_name='João Silva'").fetchone()[0]
        response = self.client.post(f'{url}/students/{student}/status?q=joao&filter_status=pending&page=1',
                                    data={'_csrf_token': 'token', 'status': 'sent'}, follow_redirects=True)
        self.assertIn(b'1 de 26 enviados', response.data)
        self.assertIn('Nenhum destinatário encontrado'.encode(), response.data)
        self.assertNotIn('João Silva'.encode(), response.data)

    def test_ajax_sent_refreshes_count_and_refills_pending_page(self):
        url = f"/campaigns/{self.campaign}/students/5/status?q=aluno&filter_status=pending&page=1"
        week = monday(date.today()).isoformat()
        result = self.client.post(url, data={
            "_csrf_token": "token", "week": week, "status": "sent", "outreach_type": "ra",
        }, headers={"Accept": "application/json"})
        self.assertEqual(result.status_code, 200)
        payload = result.json
        self.assertEqual((payload["sent_total"], payload["total"], payload["filtered_total"], payload["page"]),
                         (1, 26, 24, 1))
        rows = payload["recipient_html"]
        self.assertNotIn("Aluno 04</strong>", rows)
        self.assertIn("Aluno 20</strong>", rows)
        self.assertIn("q=aluno&amp;status=pending&amp;page=2", rows)
        with self.client.session_transaction() as session:
            self.assertFalse(session.get("_flashes"))
        record = self.db.execute("SELECT outreach_type FROM weekly_outreach WHERE student_id=5").fetchone()
        self.assertEqual(record["outreach_type"], "ra")

        updated = self.client.post(url.replace("filter_status=pending", "filter_status=all"), data={
            "_csrf_token": "token", "week": week, "status": "sent", "outreach_type": "ra",
        }, headers={"Accept": "application/json"})
        self.assertIn('data-recipient-id="5" data-recipient-status="sent"', updated.json["recipient_html"])
        self.assertEqual(updated.json["sent_total"], 1)

    def test_ajax_stale_week_leaves_recipient_and_counter_unchanged(self):
        stale = monday(date.today()) - timedelta(weeks=1)
        response = self.client.post(f"/campaigns/{self.campaign}/students/1/status", data={
            "_csrf_token": "token", "week": stale.isoformat(), "status": "sent", "outreach_type": "ra",
        }, headers={"Accept": "application/json"})
        self.assertEqual(response.status_code, 409)
        self.assertIn("A semana mudou", response.json["message"])
        self.assertEqual(self.db.execute("SELECT status FROM sends WHERE student_id=1").fetchone()["status"], "pending")

    def test_page_is_clamped_and_status_filter_works(self):
        url = f'/campaigns/{self.campaign}'
        response = self.client.get(url + '?page=999')
        self.assertIn('Página 2 de 2'.encode(), response.data)
        response = self.client.get(url + '?status=sent')
        self.assertIn('Nenhum destinatário encontrado'.encode(), response.data)


if __name__ == '__main__':
    unittest.main()
