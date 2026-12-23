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

    def test_edit_campaign_preserves_sent_history_and_updates_pending_preview(self):
        url = f"/campaigns/{self.campaign}"
        edit_url = url + "/edit?q=aluno&status=all&page=2"
        send_url = url + "/students/21/status"
        self.client.post(send_url, data={"_csrf_token": "token", "status": "sent"})
        saved_send = dict(self.db.execute("SELECT * FROM sends WHERE student_id=21").fetchone())
        self.assertIn(b"Editar outreach", self.client.get(url).data)
        form = self.client.get(edit_url).get_data(as_text=True)
        self.assertIn('value="Campanha"', form)
        self.assertIn("Olá, {nome}", form)

        invalid = self.client.post(edit_url, data={
            "_csrf_token": "token", "title": "Rascunho", "message_template": " ",
        })
        self.assertIn('value="Rascunho"', invalid.get_data(as_text=True))
        self.assertEqual(self.db.execute("SELECT title FROM campaigns").fetchone()["title"], "Campanha")
        updated = self.client.post(edit_url, data={
            "_csrf_token": "token", "title": "Campanha revisada", "message_template": "Bem-vindo, {nome}!",
        }, follow_redirects=True)
        self.assertEqual(updated.request.path, url)
        self.assertEqual(updated.request.args.to_dict(), {"q": "aluno", "status": "all", "page": "2"})
        html = updated.get_data(as_text=True)
        self.assertIn("<h1>Campanha revisada</h1>", html)
        self.assertIn("1 de 26 enviados", html)
        self.assertIn("Olá, Aluno</span>", html)
        self.assertIn("Bem-vindo, Aluno!</span>", html)
        self.client.post(send_url, data={"_csrf_token": "token", "status": "sent"})
        self.assertEqual(dict(self.db.execute("SELECT * FROM sends WHERE student_id=21").fetchone()), saved_send)

        self.client.post(url + "/students/22/status", data={"_csrf_token": "token", "status": "sent"})
        new_send = self.db.execute("SELECT * FROM sends WHERE student_id=22").fetchone()
        self.assertEqual(new_send["message_preview_at_send"], "Bem-vindo, Aluno!")

    def test_reopen_includes_missing_active_students_and_preserves_history(self):
        url = f"/campaigns/{self.campaign}"
        self.assertNotIn(b"Adicionar alunos novos", self.client.get(url).data)
        self.client.post(url + "/students/1/status", data={"_csrf_token": "token", "status": "sent"})
        saved_send = dict(self.db.execute("SELECT * FROM sends WHERE student_id=1").fetchone())
        self.client.post(url + "/status", data={"_csrf_token": "token", "status": "closed"})
        add_student(self.db, "Novo ativo")
        add_student(self.db, "Novo arquivado")
        self.db.execute("UPDATE students SET active=0 WHERE full_name='Novo arquivado'")
        self.db.commit()
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM sends").fetchone()[0], 26)

        for _ in range(2):
            response = self.client.post(
                url + "/status", data={"_csrf_token": "token", "status": "open"}, follow_redirects=True,
            )
            self.assertIn(b"1 de 27 enviados", response.data)

        names = self.db.execute(
            "SELECT s.full_name FROM sends se JOIN students s ON s.id=se.student_id WHERE s.full_name LIKE 'Novo %'"
        ).fetchall()
        self.assertEqual([name[0] for name in names], ["Novo ativo"])
        self.assertEqual(dict(self.db.execute("SELECT * FROM sends WHERE student_id=1").fetchone()), saved_send)

    def test_simplified_recipient_menu_preserves_legacy_open_status(self):
        url = f"/campaigns/{self.campaign}"
        self.db.execute(
            "UPDATE sends SET status='opened', opened_at='2026-11-20T15:00:00' WHERE student_id=1"
        )
        self.db.commit()
        legacy = self.client.get(url + "?status=opened").get_data(as_text=True)
        self.assertIn('<span class="badge opened">Aberto</span>', legacy)
        self.assertIn("Mais ações", legacy)
        self.assertIn("Voltar para pendente", legacy)
        self.assertNotIn('<button name="status" value="opened">', legacy)

        rejected = self.client.post(
            url + "/students/1/status", data={"_csrf_token": "token", "status": "opened"},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(rejected.status_code, 400)
        self.client.post(url + "/students/1/status", data={"_csrf_token": "token", "status": "skip"})
        skipped = self.client.get(url + "?status=skip").get_data(as_text=True)
        self.assertIn("Voltar para pendente", skipped)
        self.assertNotIn('data-campaign-mark-sent', skipped)
        self.client.post(url + "/students/1/status", data={"_csrf_token": "token", "status": "pending"})
        row = self.db.execute("SELECT status, opened_at FROM sends WHERE student_id=1").fetchone()
        self.assertEqual(tuple(row), ("pending", "2026-11-20T15:00:00"))

    def test_archived_campaign_cannot_be_edited(self):
        url = f"/campaigns/{self.campaign}"
        self.client.post(url + "/archive", data={"_csrf_token": "token"})
        self.assertNotIn(b"Editar outreach", self.client.get(url + "/archive-view").data)
        self.assertEqual(self.client.get(url + "/edit").status_code, 302)
        response = self.client.post(url + "/edit", data={
            "_csrf_token": "token", "title": "Campanha revisada", "message_template": "Nova mensagem",
        })
        self.assertEqual(response.location, "/campaigns")
        self.assertEqual(self.db.execute("SELECT title FROM campaigns").fetchone()["title"], "Campanha")

    def test_optional_campaign_audience_tracks_classification_and_preserves_history(self):
        csrf = {"_csrf_token": "token"}
        form = self.client.get("/campaigns/new").get_data(as_text=True)
        self.assertIn('<option value="all" selected>Todos · 26 alunos</option>', form)
        self.assertIn('<option value="pc">PC · 0 alunos</option>', form)
        pc = self.client.post("/campaigns/new", data={
            **csrf, "title": "Campanha PC", "message_template": "Olá, {nome}!", "audience": "pc",
        }).location
        cd = self.client.post("/campaigns/new", data={
            **csrf, "title": "Campanha C&D", "message_template": "Olá, {nome}!", "audience": "cd",
        }).location
        pc_id, cd_id = int(pc.rsplit("/", 1)[1]), int(cd.rsplit("/", 1)[1])

        def records(campaign_id):
            return [tuple(row) for row in self.db.execute(
                "SELECT student_id, status FROM sends WHERE campaign_id=? ORDER BY student_id", (campaign_id,)
            )]

        def classify(student_id, group):
            with patch("ponto_apoio.routes.students.get_db", return_value=self.db):
                result = self.client.post(f"/students/{student_id}/edit", data={
                    **csrf, "full_name": f"Aluno {student_id - 1:02}", "student_group": group,
                }, follow_redirects=True)
            self.assertIn("Dados do aluno atualizados.", result.get_data(as_text=True))

        self.assertEqual(records(pc_id), [])
        self.assertEqual(records(cd_id), [])
        classify(1, "pc")
        classify(2, "pc")
        self.assertEqual(records(pc_id), [(1, "pending"), (2, "pending")])
        self.client.post(pc + "/students/1/status", data={**csrf, "status": "sent"})
        sent_at = self.db.execute(
            "SELECT sent_at FROM sends WHERE campaign_id=? AND student_id=1", (pc_id,)
        ).fetchone()[0]
        classify(1, "cd")
        classify(2, "cd")
        self.assertEqual(records(pc_id), [(1, "sent")])
        self.assertEqual(records(cd_id), [(1, "pending"), (2, "pending")])
        self.assertEqual(len(records(self.campaign)), 26)
        self.assertEqual(self.db.execute(
            "SELECT sent_at FROM sends WHERE campaign_id=? AND student_id=1", (pc_id,)
        ).fetchone()[0], sent_at)
        self.assertIn("Aluno fora do público atual.", self.client.get(pc).get_data(as_text=True))
        rejected = self.client.post(pc + "/students/1/status", data={**csrf, "status": "pending"},
                                    headers={"Accept": "application/json"})
        self.assertEqual(rejected.status_code, 404)

        self.client.post(cd + "/status", data={**csrf, "status": "closed"})
        classify(2, "")
        classify(3, "cd")
        self.assertEqual(records(cd_id), [(1, "pending"), (2, "pending")])
        self.client.post(cd + "/status", data={**csrf, "status": "open"})
        self.assertEqual(records(cd_id), [(1, "pending"), (3, "pending")])

    def test_weekly_coverage_and_recipient_notice_use_confirmed_send_dates(self):
        week = monday(date.today())
        before_week = (week - timedelta(days=1)).isoformat()
        next_week = (week + timedelta(days=7)).isoformat()
        archived = create_campaign(self.db, "Outreach antigo", "Olá, {nome}!")
        another = create_campaign(self.db, "Orientação", "Olá, {nome}!")
        self.db.execute("UPDATE campaigns SET created_at=?, archived_at=? WHERE id=?", (before_week, week.isoformat(), archived))
        self.db.execute("UPDATE students SET active=0 WHERE id=6")
        self.db.execute("UPDATE students SET student_group='pc' WHERE id IN (1, 2, 6)")
        self.db.execute("UPDATE students SET student_group='cd' WHERE id IN (3, 4)")
        self.db.executemany(
            "UPDATE sends SET status=?, sent_at=? WHERE campaign_id=? AND student_id=?",
            [
                ("sent", week.isoformat() + "T00:00:00", archived, 1),
                ("sent", week.isoformat() + "T10:00:00", another, 1),
                ("sent", before_week + "T23:59:59", archived, 2),
                ("sent", next_week + "T00:00:00", another, 3),
                ("sent", week.isoformat() + "T12:00:00", self.campaign, 4),
                ("pending", week.isoformat() + "T12:00:00", another, 5),
                ("sent", week.isoformat() + "T12:00:00", archived, 6),
            ],
        )
        self.db.commit()

        url = f"/campaigns/{self.campaign}"
        page = self.client.get(url + "?q=Aluno+00&status=pending").get_data(as_text=True)
        self.assertIn("Já recebeu nesta semana: Orientação · Outreach antigo", page)
        for name in ("01", "02", "03", "04", "05"):
            page = self.client.get(url + f"?q=Aluno+{name}").get_data(as_text=True)
            self.assertNotIn("Já recebeu nesta semana:", page)

        response = self.client.post(
            url + "/students/1/status", headers={"Accept": "application/json"},
            data={"_csrf_token": "token", "status": "sent"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("Já recebeu nesta semana: Orientação · Outreach antigo", response.json["recipient_html"])
        with patch("ponto_apoio.routes.dashboard.get_db", return_value=self.db):
            dashboard = self.client.get("/").get_data(as_text=True)
        self.assertIn("2 de 25 alunos ativos", dashboard)
        self.assertIn("23 sem envio registrado nesta semana.", dashboard)
        self.assertIn('<th scope="row">PC</th><td>1 de 2</td>', dashboard)
        self.assertIn('<th scope="row">C&amp;D</th><td>1 de 2</td>', dashboard)
        self.assertIn('<th scope="row">Sem grupo</th><td>0 de 21</td>', dashboard)
        coverage_start = '<section class="panel weekly-coverage"'
        panel = dashboard.split(coverage_start, 1)[1].split("</section>", 1)[0]
        for query in ("", "?q=sem-correspondencia&status=closed", "?view=archived"):
            campaigns = self.client.get("/campaigns" + query).get_data(as_text=True)
            self.assertIn(coverage_start + panel + "</section>", campaigns)

    def test_page_is_clamped_and_status_filter_works(self):
        url = f'/campaigns/{self.campaign}'
        response = self.client.get(url + '?page=999')
        self.assertIn('Página 2 de 2'.encode(), response.data)
        response = self.client.get(url + '?status=sent')
        self.assertIn('Nenhum destinatário encontrado'.encode(), response.data)


if __name__ == '__main__':
    unittest.main()
