import sqlite3
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from ponto_apoio import create_app
from ponto_apoio.database import SCHEMA
from ponto_apoio.services.weekly_goals import add_contact, ensure_week, monday, week_summary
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

    def test_follow_up_autosave_moves_between_goals_and_keeps_one_per_week(self):
        student = self.db.execute("SELECT id FROM students WHERE full_name='Com Telefone'").fetchone()[0]
        week = monday(date.today())
        url = f'/weekly-outreach/{student}'

        def select(value, expected_status=200):
            response = self.client.post(url, headers={'Accept': 'application/json'}, data={
                '_csrf_token': 'token', 'week': week.isoformat(), 'follow_up_day': value,
            })
            self.assertEqual(response.status_code, expected_status)

        def goal_counts():
            return [goal['completed'] for goal in week_summary(self.db, week)]

        ensure_week(self.db, week)
        self.db.execute("UPDATE weekly_goals SET target=0 WHERE week_start=? AND day=2", (week.isoformat(),))
        self.post(url, outreach_type='ra', week=week.isoformat())
        select('0')
        select('0')
        self.assertEqual(goal_counts(), [1, 0, 0])
        self.assertFalse(add_contact(self.db, week, 0, student))
        self.assertIn(b'value="0" selected', self.client.get('/weekly-outreach').data)

        select('2', expected_status=409)
        self.assertEqual(goal_counts(), [1, 0, 0])
        self.assertEqual(self.db.execute("SELECT follow_up_day FROM weekly_outreach").fetchone()[0], 0)
        self.db.execute("UPDATE weekly_goals SET target=1 WHERE week_start=? AND day=2", (week.isoformat(),))
        select('2')
        select('2')
        self.assertEqual(goal_counts(), [0, 1, 0])
        select('9', expected_status=400)
        self.assertEqual(goal_counts(), [0, 1, 0])
        select('4')
        self.assertEqual(goal_counts(), [0, 0, 0])
        rows = self.db.execute("SELECT outreach_type, follow_up_day FROM weekly_outreach").fetchall()
        self.assertEqual([tuple(row) for row in rows], [('ra', 4)])

        with patch('ponto_apoio.routes.weekly_outreach.date', wraps=date) as calendar:
            calendar.today.return_value = week + timedelta(weeks=1)
            history = self.client.get(f'/weekly-outreach?week={week.isoformat()}')
            self.assertIn('Padrão', history.get_data(as_text=True))
            self.assertNotIn(b'name="follow_up_day"', history.data)
            select('3', expected_status=409)
        select('')
        self.assertIsNone(self.db.execute("SELECT follow_up_day FROM weekly_outreach").fetchone()[0])

    def test_personalized_follow_up_combines_legacy_days_in_one_goal(self):
        week = monday(date.today())
        ensure_week(self.db, week)
        self.db.execute("UPDATE weekly_goals SET target=1 WHERE week_start=? AND day=0", (week.isoformat(),))
        self.db.commit()
        students = self.db.execute("SELECT id FROM students ORDER BY id").fetchall()
        self.db.execute("INSERT INTO weekly_outreach (week_start, student_id, follow_up_day) VALUES (?, ?, 1)",
                        (week.isoformat(), students[0]["id"]))
        self.db.executemany("INSERT INTO weekly_contacts (week_start, day, student_id) VALUES (?, ?, ?)",
                            [(week.isoformat(), day, students[0]["id"]) for day in (0, 1)])
        response = self.client.post(f'/weekly-outreach/{students[1]["id"]}', headers={'Accept': 'application/json'}, data={
            '_csrf_token': 'token', 'week': week.isoformat(), 'follow_up_day': '0',
        })
        self.assertEqual(response.status_code, 200)

        goals = week_summary(self.db, week)
        self.assertEqual([goal['completed'] for goal in goals], [2, 0, 0])
        self.assertEqual(goals[0]['target'], 6)
        self.assertEqual(len(goals[0]['contacts']), 2)
        self.assertFalse(add_contact(self.db, week, 1, students[0]["id"]))
        with patch('ponto_apoio.routes.dashboard.get_db', return_value=self.db):
            page = self.client.get('/').get_data(as_text=True)
            self.assertIn('2 de 6', page)
            self.assertIn('Alunos registrados', page)
            self.assertIn('Com Telefone', page)
            self.assertIn('Sem Telefone', page)
            self.assertIn('Nenhum aluno registrado.', page)
            self.assertIn('Registrar follow-ups em Acompanhamento', page)
            self.assertNotIn('name="student_id"', page)
            self.assertNotIn('Registrar contato', page)
            self.assertNotIn('Segunda-feira', page)
            self.assertNotIn('Terça-feira', page)
            self.assertIn('name="target_0" value="6"', page)
            self.assertNotIn('name="target_1"', page)
            rejected = self.post('/weekly-goals/targets', target_0='1', target_2='3', target_3='5')
            self.assertIn(b'flash error', rejected.data)
            self.assertEqual(week_summary(self.db, week)[0]['target'], 6)
            self.post('/weekly-goals/targets', target_0='12', target_2='3', target_3='5')
        self.assertEqual(week_summary(self.db, week)[0]['target'], 12)

        response = self.client.get('/weekly-outreach')
        html = response.get_data(as_text=True)
        self.assertEqual(html.count('value="0" selected'), 2)
        self.assertEqual(html.count('1 Pillar - Personalizado'), 2)
        self.assertEqual(html.count('2 Pillar - Convite à chamada de vídeo'), 2)
        self.assertEqual(html.count('3 Pillar - Mensagem de parabéns'), 2)
        self.assertNotIn('value="1"', html.split('name="follow_up_day"', 1)[1].split('</select>', 1)[0])

    def test_documentation_autosave_is_independent_by_student_and_week(self):
        student = self.db.execute("SELECT id FROM students WHERE full_name='Com Telefone'").fetchone()[0]
        week = monday(date.today())
        url = f'/weekly-outreach/{student}'

        def save(field, checked, expected_status=200, selected_week=week):
            fields = {'_csrf_token': 'token', 'week': selected_week.isoformat(), 'documentation': field}
            if checked:
                fields['documented'] = '1'
            response = self.client.post(url, data=fields, headers={'Accept': 'application/json'})
            self.assertEqual(response.status_code, expected_status)

        save('doc_initial', True)
        save('doc_final', True)
        save('doc_significant', True)
        save('doc_initial', False)
        save('unknown', True, 400)

        records = self.db.execute(
            "SELECT student_id, doc_initial, doc_significant, doc_final FROM weekly_outreach"
        ).fetchall()
        self.assertEqual([tuple(row) for row in records], [(student, 0, 1, 1)])
        html = self.client.get('/weekly-outreach?q=Com+Telefone').get_data(as_text=True)
        self.assertIn('aria-label="DOC Final de Com Telefone" checked', html)
        self.assertIn('aria-label="DOC Significativa de Com Telefone" checked', html)
        self.assertNotIn('aria-label="DOC Inicial de Com Telefone" checked', html)

        next_week = week + timedelta(weeks=1)
        with patch('ponto_apoio.routes.weekly_outreach.date', wraps=date) as calendar:
            calendar.today.return_value = next_week
            self.assertNotIn('aria-label="DOC Final de Com Telefone" checked',
                             self.client.get('/weekly-outreach').get_data(as_text=True))
            save('doc_final', False, 409)
            save('doc_initial', True, selected_week=next_week)
            history = self.client.get(f'/weekly-outreach?week={week.isoformat()}').get_data(as_text=True)
            self.assertIn('DOC Final · Feita', history)
            self.assertIn('DOC Inicial · Pendente', history)
            self.assertNotIn('name="documented"', history)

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
