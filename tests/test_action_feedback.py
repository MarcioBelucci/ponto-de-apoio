import sqlite3
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from ponto_apoio import create_app
from ponto_apoio.database import SCHEMA
from ponto_apoio.services.weekly_goals import monday
from ponto_apoio.services.students import add_student
from ponto_apoio.services.campaigns import create_campaign, archive_campaign


class ActionFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        add_student(self.db, 'Sem Telefone')
        add_student(self.db, 'Com Telefone', phone='5511999999999')
        self.campaign = create_campaign(self.db, 'Teste', 'Olá')
        self.db.commit()
        with patch('ponto_apoio.init_database'):
            self.app = create_app()
        self.app.config['TESTING'] = True
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session['_csrf_token'] = 'token'
        self.patches = [patch('ponto_apoio.routes.students.get_db', return_value=self.db),
                        patch('ponto_apoio.routes.campaigns.get_db', return_value=self.db),
                        patch('ponto_apoio.routes.weekly_outreach.get_db', return_value=self.db)]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in self.patches:
            item.stop()
        self.db.close()

    def post(self, url, **data):
        return self.client.post(url, data={'_csrf_token': 'token', **data}, follow_redirects=True)

    def test_whatsapp_web_only_for_student_with_phone(self):
        response = self.client.get(f'/campaigns/{self.campaign}')
        self.assertEqual(response.data.count(b'Abrir no WhatsApp Web'), 1)
        self.assertIn(b'class="button primary small" data-whatsapp-web target="_blank" rel="noopener" href="https://web.whatsapp.com/send?phone=5511999999999', response.data)
        self.assertIn(b'class="button small" href="whatsapp://send?phone=5511999999999', response.data)

    def test_weekly_outreach_replaces_type_and_preserves_previous_week(self):
        student = self.db.execute("SELECT id FROM students WHERE full_name='Com Telefone'").fetchone()[0]
        week = monday(date.today())
        send_url = f'/campaigns/{self.campaign}/students/{student}/status'
        weekly_url = f'/weekly-outreach/{student}'

        invalid = self.post(send_url, status='sent', outreach_type='invalid', week=week.isoformat())
        self.assertIn(b'flash error', invalid.data)
        self.assertEqual(self.db.execute("SELECT status FROM sends WHERE student_id=?", (student,)).fetchone()[0], 'pending')
        self.post(send_url, status='sent', outreach_type='weekly', week=week.isoformat())
        self.assertEqual(self.db.execute("SELECT status FROM sends WHERE student_id=?", (student,)).fetchone()[0], 'sent')
        saved = self.client.post(weekly_url, headers={'Accept': 'application/json'}, data={
            '_csrf_token': 'token', 'response_status': 'moderate', 'week': week.isoformat(),
        })
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json, {'message': 'Salvo.'})
        self.post(weekly_url, outreach_type='ra', week=week.isoformat())
        response = self.client.get('/weekly-outreach?q=Com+Telefone')
        self.assertIn(b'value="ra" selected', response.data)
        self.assertIn(b'value="moderate" selected', response.data)
        self.assertNotIn(b'Sem Telefone', response.data)
        registers = self.db.execute("SELECT outreach_type, response_status FROM weekly_outreach").fetchall()
        self.assertEqual([tuple(row) for row in registers], [('ra', 'moderate')])

        with patch('ponto_apoio.routes.weekly_outreach.date', wraps=date) as calendar:
            calendar.today.return_value = week + timedelta(weeks=1)
            current = self.client.get('/weekly-outreach')
            self.assertNotIn(b'value="ra" selected', current.data)
            history = self.client.get(f'/weekly-outreach?week={week.isoformat()}')
            self.assertIn(b'Significativa moderada', history.data)
            self.assertIn(b'RA', history.data)
            self.assertNotIn(b'name="response_status"', history.data)
            stale = self.post(weekly_url, outreach_type='personalized', week=week.isoformat())
            self.assertIn(b'flash error', stale.data)
            stale_ajax = self.client.post(weekly_url, headers={'Accept': 'application/json'}, data={
                '_csrf_token': 'token', 'outreach_type': 'personalized', 'week': week.isoformat(),
            })
            self.assertEqual(stale_ajax.status_code, 409)
            self.assertIn('semana mudou', stale_ajax.json['message'])
        self.assertEqual(self.db.execute("SELECT outreach_type FROM weekly_outreach").fetchone()[0], 'ra')

    def test_nonexistent_student_and_campaign_report_error(self):
        for response in (
            self.post('/students/999/edit', full_name='Teste'),
            self.post('/students/999/archive'),
            self.post('/campaigns/999/status', status='closed'),
            self.post('/campaigns/999/archive'),
            self.post(f'/campaigns/{self.campaign}/students/999/status', status='sent'),
        ):
            self.assertIn(b'flash error', response.data)
            self.assertNotIn(b'flash success', response.data)

    def test_archived_campaign_cannot_be_changed(self):
        student = self.db.execute("SELECT id FROM students WHERE full_name='Sem Telefone'").fetchone()[0]
        archive_campaign(self.db, self.campaign, '2026-11-27')
        self.db.commit()
        response = self.post(f'/campaigns/{self.campaign}/students/{student}/status', status='sent')
        self.assertIn(b'flash error', response.data)
        self.assertEqual(self.db.execute('SELECT status FROM sends WHERE campaign_id=? AND student_id=?', (self.campaign, student)).fetchone()[0], 'pending')

    def test_archived_student_has_read_only_history_until_reactivated(self):
        student = self.db.execute("SELECT id FROM students WHERE full_name='Com Telefone'").fetchone()[0]
        self.db.execute("UPDATE sends SET status='sent', sent_at='2026-11-27T10:00:00' WHERE campaign_id=? AND student_id=?", (self.campaign, student))
        self.db.execute("UPDATE students SET active=0, archived_at='2026-11-27' WHERE id=?", (student,))
        self.db.commit()
        response = self.client.get(f'/campaigns/{self.campaign}?q=Com+Telefone')
        self.assertIn(b'Aluno arquivado', response.data)
        self.assertIn(b'Somente hist', response.data)
        self.assertNotIn(b'whatsapp://', response.data)
        self.assertNotIn(b'Abrir no WhatsApp Web', response.data)
        self.assertNotIn(b'Marcar enviado', response.data)
        self.assertNotIn(f'/students/{student}/status'.encode(), response.data)
        response = self.post(f'/campaigns/{self.campaign}/students/{student}/status', status='pending')
        self.assertIn(b'flash error', response.data)
        row = self.db.execute('SELECT status, sent_at FROM sends WHERE campaign_id=? AND student_id=?', (self.campaign, student)).fetchone()
        self.assertEqual(tuple(row), ('sent', '2026-11-27T10:00:00'))
        self.post(f'/students/{student}/restore')
        response = self.client.get(f'/campaigns/{self.campaign}?q=Com+Telefone')
        self.assertNotIn(b'whatsapp://', response.data)
        self.assertNotIn(b'data-whatsapp-web', response.data)
        self.assertIn(b'data-recipient-actions', response.data)
        self.assertNotIn(b'Marcar enviado', response.data)
        self.post(f'/campaigns/{self.campaign}/students/{student}/status', status='sent')
        row = self.db.execute('SELECT status, sent_at FROM sends WHERE campaign_id=? AND student_id=?', (self.campaign, student)).fetchone()
        self.assertEqual(tuple(row), ('sent', '2026-11-27T10:00:00'))
        response = self.post(f'/campaigns/{self.campaign}/students/{student}/status', status='pending')
        self.assertIn(b'flash success', response.data)
        self.assertIn(b'Marcar enviado', response.data)


if __name__ == '__main__':
    unittest.main()
