import sqlite3
import unittest
from unittest.mock import patch

from ponto_apoio import create_app
from ponto_apoio.database import SCHEMA
from ponto_apoio.services.students import add_student
from ponto_apoio.services.campaigns import create_campaign


class ListPaginationTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        for number in range(25):
            add_student(self.db, f'Aluno {number:02}')
            campaign = create_campaign(self.db, f'Semana {number:02}', 'Olá')
            self.db.execute("UPDATE campaigns SET status='closed', archived_at='2026-11-27' WHERE id=?", (campaign,))
        self.db.execute("UPDATE students SET active=0, archived_at='2026-11-27'")
        self.db.commit()
        with patch('ponto_apoio.init_database'):
            app = create_app()
        app.config['TESTING'] = True
        self.client = app.test_client()
        self.patches = [patch('ponto_apoio.routes.students.get_db', return_value=self.db),
                        patch('ponto_apoio.routes.campaigns.get_db', return_value=self.db)]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in self.patches:
            item.stop()
        self.db.close()

    def test_archived_students_search_and_pages(self):
        response = self.client.get('/students?view=archived&q=aluno')
        self.assertIn('Exibindo 20 de 25'.encode(), response.data)
        self.assertIn(b'Aluno 19', response.data)
        self.assertNotIn(b'Aluno 20', response.data)
        self.assertIn(b'view=archived', response.data)
        self.assertIn(b'q=aluno', response.data)
        response = self.client.get('/students?view=archived&q=aluno&page=999')
        self.assertIn(b'Aluno 20', response.data)
        self.assertIn('Página 2 de 2'.encode(), response.data)
        self.assertNotIn(b'Aluno 00', response.data)
        self.assertIn('Nenhum aluno encontrado'.encode(), self.client.get('/students?view=archived&q=xyz').data)

    def test_bulk_group_change_updates_open_campaigns_and_keeps_history(self):
        self.db.execute("UPDATE students SET active=1, archived_at=NULL WHERE id<>1")
        self.db.execute("UPDATE students SET student_group='pc' WHERE id IN (22, 23)")
        pc = create_campaign(self.db, "Outreach PC", "Olá", "pc")
        cd = create_campaign(self.db, "Outreach C&D", "Olá", "cd")
        sent_at = "2026-11-27T10:00:00"
        self.db.execute(
            "UPDATE sends SET status='sent', sent_at=? WHERE campaign_id=? AND student_id=22",
            (sent_at, pc),
        )
        self.db.commit()
        with self.client.session_transaction() as session:
            session["_csrf_token"] = "token"

        selection = self.client.get("/students?q=aluno&page=2").get_data(as_text=True)
        self.assertIn('<details class="student-bulk-toggle">', selection)
        self.assertIn("Alterar grupo em lote", selection)
        self.assertIn("Selecionar esta página", selection)
        self.assertIn('value="22" form="student-bulk-group"', selection)
        self.assertNotIn('value="2" form="student-bulk-group"', selection)
        archived = self.client.get("/students?view=archived").get_data(as_text=True)
        self.assertNotIn('id="student-bulk-group"', archived)

        url = "/students/groups?q=aluno&page=2"
        selected = ["22", "23", "23", "1"]
        failed = self.client.post(url, data={
            "_csrf_token": "token", "student_group": "both", "student_ids": selected,
        }, follow_redirects=True)
        self.assertIn("Escolha o grupo que deseja aplicar.", failed.get_data(as_text=True))
        result = self.client.post(url, data={
            "_csrf_token": "token", "student_group": "cd", "student_ids": selected,
        }, follow_redirects=True)
        self.assertEqual(result.request.path, "/students")
        self.assertEqual(result.request.args.to_dict(), {"q": "aluno", "page": "2"})
        self.assertIn("Grupo atualizado para C&amp;D em 2 alunos.", result.get_data(as_text=True))

        def recipients(campaign_id):
            return [tuple(row) for row in self.db.execute(
                "SELECT student_id, status, sent_at FROM sends WHERE campaign_id=? ORDER BY student_id",
                (campaign_id,),
            )]

        self.assertEqual(recipients(pc), [(22, "sent", sent_at)])
        self.assertEqual(recipients(cd), [(22, "pending", None), (23, "pending", None)])
        ungrouped = self.client.post(url, data={
            "_csrf_token": "token", "student_group": "none", "student_ids": ["22", "23"],
        }, follow_redirects=True)
        self.assertIn("Grupo atualizado para Sem grupo em 2 alunos.", ungrouped.get_data(as_text=True))
        self.assertEqual(recipients(pc), [(22, "sent", sent_at)])
        self.assertEqual(recipients(cd), [])
        groups = self.db.execute("SELECT id, student_group FROM students WHERE id IN (1, 22, 23) ORDER BY id")
        self.assertEqual([tuple(row) for row in groups], [(1, ""), (22, ""), (23, "")])

    def test_archived_campaigns_filters_and_pages(self):
        response = self.client.get('/campaigns?view=archived&status=closed&q=semana')
        self.assertIn(b'Exibindo 20 de 25', response.data)
        self.assertIn(b'view=archived', response.data)
        self.assertIn(b'status=closed', response.data)
        self.assertIn(b'q=semana', response.data)
        response = self.client.get('/campaigns?view=archived&status=closed&q=semana&page=2')
        self.assertIn(b'Exibindo 5 de 25', response.data)
        self.assertIn('Página 2 de 2'.encode(), response.data)
        self.assertIn(b'Nenhum outreach encontrado', self.client.get('/campaigns?view=archived&status=open').data)


if __name__ == '__main__':
    unittest.main()
