from contextlib import closing
from datetime import timedelta
import io
from html import unescape
import json
import sqlite3
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from openpyxl import Workbook

from ponto_apoio.pilot import create_pilot
from ponto_apoio.pilot_auth import SupabaseEmailAuth
from ponto_apoio.pilot_weekly import current_week


class TestEmailAuth:
    def __init__(self):
        self.pending = set()

    def send_code(self, email):
        self.pending.add(email)

    def verify_code(self, email, code):
        if email in self.pending and code == "123456":
            self.pending.remove(email)
            return email


def csrf(response):
    return re.search(rb'name="_csrf" value="([^"]+)"', response.data)[1].decode()


class SharedPilotTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.emails = ("supervisora@example.org", "mentor1@example.org", "mentor2@example.org")
        self.auth = TestEmailAuth()
        self.app = create_pilot({
            "TESTING": True,
            "PILOT_DATABASE_URL": "",
            "SECRET_KEY": "test-" * 10,
            "PILOT_DATABASE": Path(directory) / "pilot.db",
            "PILOT_SUPERVISOR": self.emails[0],
            "PILOT_MENTOR_ONE": self.emails[1],
            "PILOT_MENTOR_TWO": self.emails[2],
        }, self.auth)

    def request_code(self, client, email):
        response = client.get("/entrar")
        return client.post("/entrar", data={"_csrf": csrf(response), "email": email}, follow_redirects=True)

    def enter(self, email):
        client = self.app.test_client()
        response = self.request_code(client, email)
        response = client.post("/confirmar", data={"_csrf": csrf(response), "code": "123456"})
        self.assertEqual(response.location, "/acompanhamento")
        return client

    def test_invite_required_and_wrong_code_keeps_login_blocked(self):
        client = self.app.test_client()
        self.assertEqual(client.get("/").location, "/entrar")
        self.assertEqual(client.post("/entrar", data={"email": self.emails[1]}).status_code, 400)
        response = self.request_code(client, "unknown@example.org")
        self.assertFalse(self.auth.pending)
        rejected = client.post("/confirmar", data={"_csrf": csrf(response), "code": "123456"})
        self.assertEqual(rejected.location, "/confirmar")
        response = self.request_code(client, self.emails[1])
        rejected = client.post("/confirmar", data={"_csrf": csrf(response), "code": "654321"})
        self.assertEqual(rejected.location, "/confirmar")
        self.assertEqual(client.get("/").location, "/entrar")

    def test_home_opens_weekly_page_for_each_role(self):
        for email, heading in zip(self.emails, ("Resumo semanal", "Acompanhamento", "Acompanhamento")):
            with self.subTest(role=heading):
                client = self.enter(email)
                home = client.get("/", follow_redirects=True)
                self.assertEqual(home.request.path, "/acompanhamento")
                self.assertIn(f"<h1>{heading}</h1>".encode(), home.data)
                self.assertIn(b'href="/carteira">Carteira</a>', home.data)
                self.assertIn(b'<h1>Carteira de alunos</h1>', client.get("/carteira").data)
                self.assertEqual(client.get("/?view=history&q=exemplo&page=2").location,
                                 "/carteira?view=history&q=exemplo&page=2")

    def test_student_return_preserves_weekly_filters_and_rejects_external_urls(self):
        mentor = self.enter(self.emails[1])
        view = f"/acompanhamento?week={current_week().isoformat()}&q=Ana&page=1&page_size=50&response=none"
        overview = mentor.get(view).get_data(as_text=True)
        query = urlencode({"from_weekly": view})
        link = unescape(re.search(r'href="(/alunos/1\?[^"]+)">Ana Exemplo', overview)[1])
        self.assertEqual(parse_qs(urlsplit(link).query)["from_weekly"], [view])
        detail = mentor.get("/alunos/1?" + query).get_data(as_text=True)
        self.assertIn('href="' + view.replace("&", "&amp;") + '">Voltar ao acompanhamento', detail)
        invalid = mentor.get("/alunos/1?" + urlencode({"from_weekly": "//example.org/acompanhamento"}))
        self.assertIn("Voltar à carteira", invalid.get_data(as_text=True))

    def test_transfer_preserves_read_only_history_and_separates_mentor_views(self):
        supervisor, mentor_one, mentor_two = (self.enter(email) for email in self.emails)
        self.assertIn(b"Ana Exemplo", mentor_one.get("/carteira").data)
        self.assertNotIn(b"Bruno Exemplo", mentor_one.get("/carteira").data)
        self.assertEqual(mentor_one.get("/alunos/2").status_code, 404)
        self.assertEqual(mentor_two.get("/alunos/1").status_code, 404)
        endpoint = "/alunos/1/transferir"
        self.assertEqual(mentor_one.post(endpoint, data={
            "_csrf": csrf(mentor_one.get("/alunos/1")), "mentor": 3,
        }).status_code, 403)
        self.assertEqual(supervisor.post(endpoint, data={
            "_csrf": csrf(supervisor.get("/alunos/1")), "mentor": 3,
        }).status_code, 302)
        self.assertNotIn(b"Ana Exemplo", mentor_one.get("/carteira").data)
        self.assertIn(b"Ana Exemplo", mentor_one.get("/carteira?view=history").data)
        self.assertIn(b"Ana Exemplo", mentor_two.get("/carteira").data)
        self.assertNotIn(b"Ana Exemplo", mentor_two.get("/carteira?view=history").data)
        self.assertIn(b"Ana Exemplo", supervisor.get("/carteira").data)
        self.assertNotIn(b"Ana Exemplo", supervisor.get("/carteira?view=history").data)
        old = mentor_one.get("/alunos/1").get_data(as_text=True)
        new = mentor_two.get("/alunos/1").get_data(as_text=True)
        overview = supervisor.get("/alunos/1").get_data(as_text=True)
        self.assertIn("Somente leitura", old)
        self.assertIn("Follow-up fictício registrado pelo Mentor 1.", old)
        self.assertNotIn("Mentor 2", old)
        self.assertIn("Nenhuma ação registrada", new)
        self.assertNotIn("Follow-up fictício", new)
        self.assertIn("Follow-up fictício", overview)
        self.assertIn("Mentor 2", overview)

    def test_portfolio_search_and_pagination_only_count_visible_students(self):
        supervisor, mentor = (self.enter(email) for email in self.emails[:2])
        with closing(sqlite3.connect(self.app.config["PILOT_DATABASE"])) as db, db:
            for number in range(1, 22):
                for category, ended_at in (("A", None), ("H", "2026-01-05 12:00:00")):
                    student_id = db.execute(
                        "INSERT INTO demo_students(name) VALUES (?)", (f"Ágata {category}{number:02}",),
                    ).lastrowid
                    db.execute("INSERT INTO assignments(student_id, mentor_id, ended_at) VALUES (?, 2, ?)",
                               (student_id, ended_at))
            student_id = db.execute("INSERT INTO demo_students(name) VALUES ('Ágata Reservada')").lastrowid
            db.execute("INSERT INTO assignments(student_id, mentor_id) VALUES (?, 3)", (student_id,))

        active = mentor.get("/carteira?q=AGATA").get_data(as_text=True)
        self.assertIn("Exibindo 20 de 21 aluno(s).", active)
        self.assertIn("Ágata A20", active)
        self.assertNotIn("Ágata A21", active)
        self.assertNotIn("Ágata H01", active)
        self.assertIn('href="/carteira?q=AGATA&amp;page=2">Próxima', active)
        self.assertNotIn("Ágata Reservada", mentor.get("/carteira?q=AGATA&page=2").get_data(as_text=True))
        self.assertIn("Ágata Reservada", supervisor.get("/carteira?q=AGATA&page=2").get_data(as_text=True))

        history = mentor.get("/carteira?view=history&q=agata&page=99").get_data(as_text=True)
        self.assertIn("Exibindo 1 de 21 aluno(s).", history)
        self.assertIn("Página 2 de 2", history)
        self.assertNotIn("Ágata H20", history)
        self.assertNotIn("Ágata A21", history)
        link = re.search(r'href="([^"]+)">Ágata H21</a>', history)[1].replace("&amp;", "&")
        detail = mentor.get(link).get_data(as_text=True)
        self.assertIn('href="/carteira?view=history&amp;q=agata&amp;page=2">Voltar à carteira', detail)
        self.assertNotIn("Editar dados do aluno", detail)
        self.assertIn("Somente leitura", detail)
        self.assertIn("Nenhum aluno encontrado", mentor.get("/carteira?q=agata+reservada").get_data(as_text=True))

    def test_mentor_edits_only_current_student_profile(self):
        supervisor, first, second = (self.enter(email) for email in self.emails)
        page = first.get("/alunos/1")
        self.assertIn(b"Editar dados do aluno", page.data)
        self.assertIn(b"BYU MLP", page.data)
        edit = {
            "_csrf": csrf(page), "assignment_id": 1, "name": "Ana Exemplo Revista",
            "country": "Brasil", "phone": "+1 (202) 555-0100", "email": "ana@example.org",
            "notes": "Atualizado na carteira",
        }
        invalid = first.post("/alunos/1/editar", data={**edit, "email": "inválido"}, follow_redirects=True)
        self.assertIn(b'<details class="add" open>', invalid.data)
        self.assertNotIn(b"Ana Exemplo Revista", invalid.data)
        saved = first.post("/alunos/1/editar", data=edit, follow_redirects=True)
        self.assertIn(b"Cadastro atualizado.", saved.data)
        self.assertIn(b"12025550100", saved.data)
        self.assertIn(b"Ana Exemplo Revista", first.get("/carteira").data)
        self.assertIn(b"Atualizado na carteira", supervisor.get("/alunos/1").data)
        self.assertEqual(first.post("/alunos/2/editar", data={**edit, "assignment_id": 2}).status_code, 404)

        token = csrf(supervisor.get("/carteira"))
        self.assertEqual(supervisor.post("/alunos/1/transferir", data={"_csrf": token, "mentor": 3}).status_code, 302)
        self.assertEqual(first.post("/alunos/1/editar", data=edit).status_code, 404)
        self.assertNotIn(b"Editar dados do aluno", first.get("/alunos/1").data)
        self.assertIn(b"Somente leitura", first.get("/alunos/1").data)
        self.assertIn(b"Editar dados do aluno", second.get("/alunos/1").data)
        self.assertEqual(supervisor.post("/alunos/1/transferir", data={"_csrf": token, "mentor": 2}).status_code, 302)
        self.assertEqual(first.post("/alunos/1/editar", data=edit).status_code, 404)

    def test_pilot_corrects_program_on_existing_profiles(self):
        config = self.app.config
        with closing(sqlite3.connect(config["PILOT_DATABASE"])) as db, db:
            db.execute("UPDATE demo_students SET program='BIU MLP' WHERE id=1")
            db.execute("UPDATE demo_students SET program='Outro programa' WHERE id=2")
        create_pilot(config, self.auth)
        self.assertIn(b"BYU MLP", self.enter(self.emails[1]).get("/alunos/1").data)
        self.assertIn(b"Outro programa", self.enter(self.emails[2]).get("/alunos/2").data)

    def test_supervisor_invites_and_revokes_mentor(self):
        supervisor, mentor = (self.enter(email) for email in self.emails[:2])
        self.assertEqual(mentor.post("/convites", data={"_csrf": csrf(mentor.get("/carteira"))}).status_code, 403)
        new_email = "mentor3@example.org"
        response = supervisor.post("/convites", data={
            "_csrf": csrf(supervisor.get("/carteira")), "email": new_email, "name": "Mentor 3",
        })
        self.assertEqual(response.status_code, 302)
        new_mentor = self.enter(new_email)
        self.assertIn(b"Nenhum aluno atrib", new_mentor.get("/carteira").data)

        response = supervisor.post("/mentores/2/desativar", data={"_csrf": csrf(supervisor.get("/carteira"))})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(mentor.get("/alunos/1").location, "/entrar")
        self.request_code(mentor, self.emails[1])
        self.assertNotIn(self.emails[1], self.auth.pending)

    def save_weekly(self, client, assignment_id, field, value, week=None):
        token = csrf(client.get("/acompanhamento"))
        return client.post(f"/acompanhamento/{assignment_id}", data={
            "_csrf": token, "week": (week or current_week()).isoformat(),
            "field": field, "value": value,
        }, headers={"Accept": "application/json"})

    def test_manual_registration_shows_in_weekly_and_preserves_history_on_transfer(self):
        supervisor, old_mentor, new_mentor = (self.enter(email) for email in self.emails)
        overview = supervisor.get("/carteira")
        self.assertIn(b'id="register-student-title">Cadastrar aluno</h2>', overview.data)
        self.assertNotIn(b'id="register-student-title"', old_mentor.get("/carteira").data)

        created = supervisor.post("/alunos", data={
            "_csrf": csrf(overview), "name": "  Clara   Exemplo  ", "mentor": 2,
        })
        self.assertEqual(created.location, "/alunos/3")
        self.assertIn(b"Clara Exemplo", old_mentor.get("/acompanhamento").data)
        self.assertNotIn(b"Clara Exemplo", new_mentor.get("/acompanhamento").data)
        self.assertEqual(new_mentor.get(created.location).status_code, 404)

        self.assertEqual(self.save_weekly(old_mentor, 3, "follow_up_day", "2").status_code, 200)
        self.assertEqual(self.save_weekly(old_mentor, 3, "doc_final", "1").status_code, 200)
        supervisor.post("/alunos/3/transferir", data={
            "_csrf": csrf(supervisor.get(created.location)), "mentor": 3,
        })
        self.assertIn(b"Clara Exemplo", new_mentor.get("/acompanhamento").data)
        old_history = old_mentor.get(created.location).get_data(as_text=True)
        self.assertIn("Somente leitura", old_history)
        self.assertIn("Pillar 2 - Convite à chamada de vídeo", old_history)
        self.assertIn("DOC Final feita", old_history)
        new_history = new_mentor.get(created.location).get_data(as_text=True)
        self.assertIn("Atribuição atual", new_history)
        self.assertNotIn("DOC Final feita", new_history)
        self.assertNotIn("Pillar 2 - Convite", new_history)
        supervisor_history = supervisor.get(created.location).get_data(as_text=True)
        self.assertIn("DOC Final feita", supervisor_history)
        self.assertIn("Atribuição atual", supervisor_history)

    def test_manual_registration_rejects_unauthorized_or_invalid_assignments(self):
        supervisor, mentor = (self.enter(email) for email in self.emails[:2])
        self.assertEqual(mentor.post("/alunos", data={
            "_csrf": csrf(mentor.get("/carteira")), "name": "Clara Exemplo", "mentor": 2,
        }).status_code, 403)
        supervisor_token = csrf(supervisor.get("/carteira"))
        supervisor.post("/mentores/3/desativar", data={"_csrf": supervisor_token})
        for name, mentor_id in ((" ", 2), ("Clara Exemplo", ""), ("Clara Exemplo", 1),
                                ("Clara Exemplo", 3), ("Clara Exemplo", 999)):
            with self.subTest(name=name, mentor=mentor_id):
                result = supervisor.post("/alunos", data={
                    "_csrf": supervisor_token, "name": name, "mentor": mentor_id,
                }, follow_redirects=True)
                self.assertIn(b"flash error", result.data)

        with closing(sqlite3.connect(self.app.config["PILOT_DATABASE"])) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM demo_students").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0], 2)

    def test_manual_registration_warns_supervisor_of_duplicate_in_another_portfolio(self):
        supervisor = self.enter(self.emails[0])
        response = supervisor.post("/alunos", data={
            "_csrf": csrf(supervisor.get("/carteira")), "name": "  bRuNo   EXEMPLO  ", "mentor": 2,
        }, follow_redirects=True)
        self.assertEqual(response.request.path, "/alunos/3")
        self.assertIn(b"Aluno cadastrado e atrib", response.data)
        self.assertIn(b'<div class="flash warning"', response.data)
        with closing(sqlite3.connect(self.app.config["PILOT_DATABASE"])) as db:
            self.assertEqual(db.execute("SELECT name FROM demo_students WHERE id=3").fetchone(), ("bRuNo EXEMPLO",))
            self.assertEqual(db.execute("SELECT mentor_id FROM assignments WHERE student_id=3").fetchone(), (2,))

    def test_manual_edit_warns_only_about_other_active_students_in_visible_scope(self):
        supervisor, first = (self.enter(email) for email in self.emails[:2])
        chief_token = csrf(supervisor.get("/carteira"))
        mentor_token = csrf(first.get("/carteira"))
        endpoint = "/alunos/1/editar"
        marker = b'<div class="flash warning"'
        edit = {"_csrf": mentor_token, "assignment_id": 1, "name": "Ana Exemplo"}
        self.assertNotIn(marker, first.post(endpoint, data=edit, follow_redirects=True).data)

        edit["name"] = "bruno  EXEMPLO"
        own = first.post(endpoint, data=edit, follow_redirects=True)
        self.assertIn(b"Cadastro atualizado.", own.data)
        self.assertNotIn(marker, own.data)
        team = supervisor.post(endpoint, data={**edit, "_csrf": chief_token}, follow_redirects=True)
        self.assertIn(marker, team.data)

        self.assertEqual(supervisor.post("/alunos", data={
            "_csrf": chief_token, "name": "Bruno Exemplo", "mentor": 2,
        }).location, "/alunos/3")
        duplicate = first.post(endpoint, data={**edit, "notes": "Observação atualizada"}, follow_redirects=True)
        self.assertIn(marker, duplicate.data)
        self.assertIn("Observação atualizada", duplicate.get_data(as_text=True))

        self.assertEqual(supervisor.post("/alunos/3/arquivar", data={
            "_csrf": chief_token, "assignment_id": 3,
        }).status_code, 302)
        self.assertNotIn(marker, first.post(endpoint, data=edit, follow_redirects=True).data)

    def test_student_badges_follow_active_assignment_and_weekly_colors(self):
        supervisor, first, second = (self.enter(email) for email in self.emails)
        result = supervisor.post("/alunos", data={
            "_csrf": csrf(supervisor.get("/carteira")), "name": "Clara Exemplo", "mentor": 2,
            "country": "  Brasil  ", "student_group": "pc",
        })
        self.assertEqual(result.location, "/alunos/3")
        student_page = "/alunos/3"
        endpoint = student_page + "/identificacao"
        badges = 'class="pilot-student-badge"'
        original = first.get("/carteira").get_data(as_text=True)
        self.assertIn(f'{badges}>Brasil</span>', original)
        self.assertNotIn(f'{badges}>PC</span>', original)
        self.assertNotIn(f'{badges}>C&amp;D</span>', original)
        self.assertEqual(second.post(endpoint, data={
            "_csrf": csrf(second.get("/carteira")), "assignment_id": 3, "student_group": "pc",
        }).status_code, 404)

        first_token = csrf(first.get(student_page))
        self.assertEqual(first.post(endpoint, data={
            "_csrf": first_token, "assignment_id": 3, "student_group": "pc",
        }).status_code, 302)
        self.assertEqual(self.save_weekly(first, 3, "outreach_type", "ra").status_code, 200)
        self.assertEqual(self.save_weekly(first, 3, "response_status", "impactful").status_code, 200)
        self.assertEqual(self.save_weekly(first, 3, "follow_up_day", "4").status_code, 200)
        weekly = first.get("/acompanhamento").get_data(as_text=True)
        for visible in (
            f'{badges}>PC</span>', f'{badges}>Brasil</span>',
            'data-tone="green" selected title="RA">RA', 'data-tone="yellow" selected title="Significativa de Impacto">Impacto',
            'data-tone="lilac" selected title="Padrão">Padrão', '<option value="" selected>Selecione</option>',
        ):
            self.assertIn(visible, weekly)
        self.assertNotIn(f'{badges}>C&amp;D</span>', weekly)
        report = supervisor.get("/acompanhamento?mentor=2").get_data(as_text=True)
        self.assertIn('data-tone="green" title="RA">RA</span>', report)
        self.assertIn('data-tone="yellow" title="Significativa de Impacto">Impacto</span>', report)
        self.assertIn('data-tone="lilac" title="Padrão">Padrão</span>', report)

        supervisor_token = csrf(supervisor.get(student_page))
        supervisor.post(student_page + "/transferir", data={"_csrf": supervisor_token, "mentor": 3})
        self.assertEqual(first.post(endpoint, data={"_csrf": first_token, "assignment_id": 3, "student_group": ""}).status_code, 404)
        self.assertNotIn(f'{badges}>PC</span>', first.get(student_page).get_data(as_text=True))
        self.assertIn(f'{badges}>PC</span>', second.get(student_page).get_data(as_text=True))
        self.assertEqual(second.post(endpoint, data={
            "_csrf": csrf(second.get(student_page)), "assignment_id": 4, "student_group": "cd", "country": "Chile",
        }).status_code, 302)
        updated = second.get("/acompanhamento").get_data(as_text=True)
        self.assertNotIn(f'{badges}>PC</span>', updated)
        self.assertIn(f'{badges}>C&amp;D</span>', updated)
        self.assertIn(f'{badges}>Brasil</span>', updated)
        self.assertNotIn(f'{badges}>Chile</span>', updated)

        supervisor.post(endpoint, data={"_csrf": supervisor_token, "country": "Chile"})
        self.assertIn(f'{badges}>Chile</span>', second.get("/carteira").get_data(as_text=True))

    def test_weekly_access_filters_and_transfer_count_both_followups(self):
        supervisor, mentor_one, mentor_two = (self.enter(email) for email in self.emails)
        self.assertEqual(self.save_weekly(mentor_two, 1, "follow_up_day", "0").status_code, 404)
        self.assertEqual(self.save_weekly(supervisor, 1, "follow_up_day", "0").status_code, 403)
        self.assertEqual(self.save_weekly(mentor_one, 1, "outreach_type", "ra").status_code, 200)
        self.assertEqual(self.save_weekly(mentor_one, 1, "response_status", "unanswered").status_code, 200)
        self.assertEqual(self.save_weekly(mentor_one, 1, "doc_initial", "1").status_code, 200)
        self.assertEqual(self.save_weekly(mentor_one, 1, "follow_up_day", "0").status_code, 200)
        page = mentor_one.get("/acompanhamento", query_string={
            "q": "ana", "outreach": "ra", "response": "unanswered", "follow_up": "0",
            "documentation_pending": "doc_final",
        }).get_data(as_text=True)
        results = page.split('aria-labelledby="pilot-weekly-list">', 1)[1]
        self.assertIn("Ana Exemplo", results)
        self.assertNotIn("Bruno Exemplo", results)
        empty = mentor_one.get("/acompanhamento?documentation_pending=doc_initial").get_data(as_text=True)
        results = empty.split('aria-labelledby="pilot-weekly-list">', 1)[1].split("</section>", 1)[0]
        goals = empty.split('aria-labelledby="pilot-goals"', 1)[1].split("</section>", 1)[0]
        self.assertIn("Ana Exemplo", goals)
        self.assertNotIn("Ana Exemplo", results)
        self.assertIn("Nenhum aluno corresponde", results)

        result = supervisor.post("/alunos/1/transferir", data={
            "_csrf": csrf(supervisor.get("/alunos/1")), "mentor": 3,
        })
        self.assertEqual(result.status_code, 302)
        self.assertEqual(self.save_weekly(mentor_one, 1, "doc_initial", "").status_code, 404)
        self.assertNotIn(b"Significativa de Impacto", mentor_one.get("/alunos/1").data)
        self.assertNotIn(b"Pillar 1 - Personalizado", mentor_two.get("/alunos/1").data)
        self.assertEqual(self.save_weekly(mentor_two, 3, "follow_up_day", "0").status_code, 200)
        for mentor in (mentor_one, mentor_two):
            goals = mentor.get("/acompanhamento/metas").json["goals"]
            self.assertEqual(goals[0]["completed"], 1)
        overview = supervisor.get("/acompanhamento")
        self.assertIn(b"data-team-followups>2</td>", overview.data)
        self.assertIn(b"1/5", overview.data)
        self.assertIn(b"2/10", overview.data)
        detail = supervisor.get("/acompanhamento?mentor=3")
        self.assertIn(b"Ana Exemplo", detail.data)
        self.assertIn(b"Editar metas", detail.data)

    def test_weekly_compact_table_keeps_page_size_and_filters_when_navigating(self):
        supervisor, mentor = (self.enter(email) for email in self.emails[:2])
        week = current_week().isoformat()
        with closing(sqlite3.connect(self.app.config["PILOT_DATABASE"])) as db, db:
            for number in range(1, 121):
                student = db.execute(
                    "INSERT INTO demo_students(name) VALUES (?)", (f"Fictício {number:03}",),
                ).lastrowid
                assignment = db.execute(
                    "INSERT INTO assignments(student_id,mentor_id,started_at) VALUES (?,2,?)",
                    (student, week + " 04:00:00"),
                ).lastrowid
                db.execute("""
                    INSERT INTO pilot_weekly_outreach(assignment_id, week_start, outreach_type)
                    VALUES (?,?, 'ra')
                """, (assignment, week))
        def page_for(client, **params):
            return client.get("/acompanhamento", query_string={
                "week": week, "q": "ficticio", "outreach": "ra", **params,
            }).get_data(as_text=True)

        default = page_for(mentor)
        self.assertIn("1–20 de 120 alunos", default)
        self.assertIn("<span>1 de 6</span>", default)
        self.assertIn("1–20 de 120 alunos", page_for(mentor, page_size=1000))
        second = page_for(mentor, page_size=50, page=2)
        self.assertIn("51–100 de 120 alunos", second)
        self.assertIn("<span>2 de 3</span>", second)
        self.assertIn('<option value="50" selected>50 por página</option>', second)
        for link in ("page=1", "page=3"):
            self.assertRegex(second, rf'href="[^"]*q=ficticio[^"]*{link}[^"]*page_size=50[^"]*outreach=ra[^"]*"')
        self.assertIn('name="q" value="ficticio"', second)
        self.assertIn('name="outreach" value="ra"', second)
        self.assertIn('name="page_size" value="50"', second)
        self.assertIn('<th scope="col">DOC Inicial</th>', second)
        self.assertIn('<th scope="col">DOC Signif.</th>', second)
        self.assertIn('aria-label="DOC Final de Fictício 051"', second)
        self.assertNotIn('aria-label="DOC Final de Fictício 050"', second)
        selected = page_for(supervisor, mentor=2, page_size=50, page=3)
        self.assertIn("101–120 de 120 alunos", selected)
        self.assertNotIn("data-autosave", selected)
        response = mentor.post("/acompanhamento/53", data={
            "_csrf": csrf(mentor.get("/carteira")), "week": week, "field": "doc_final", "value": "1",
            "q": "ficticio", "outreach": "ra", "page": 2, "page_size": 50,
        }, follow_redirects=True)
        self.assertIn(b"page_size=50", response.request.query_string)
        self.assertIn("51–100 de 120 alunos", response.get_data(as_text=True))

    def test_goal_changes_apply_to_current_and_future_but_preserve_old_weeks(self):
        supervisor, mentor = (self.enter(email) for email in self.emails[:2])
        week = current_week()
        previous = week - timedelta(weeks=1)
        with closing(sqlite3.connect(self.app.config["PILOT_DATABASE"])) as db, db:
            db.execute("UPDATE assignments SET started_at=? WHERE id=1", (previous.isoformat() + " 03:00:00",))
            db.execute(
                "INSERT INTO pilot_weekly_outreach(assignment_id, week_start, follow_up_day) VALUES (1, ?, 0)",
                (previous.isoformat(),),
            )
        endpoint = "/acompanhamento/metas/2"
        values = {"week": week.isoformat(), "target_0": 1, "target_2": 0, "target_3": 4}

        self.assertEqual(mentor.post(endpoint, data={
            "_csrf": csrf(mentor.get("/acompanhamento")), **values,
        }).status_code, 403)
        response = supervisor.post(endpoint, data={
            "_csrf": csrf(supervisor.get("/carteira")), **values,
        }, follow_redirects=True)
        self.assertIn("Metas atualizadas", response.get_data(as_text=True))
        self.assertEqual(self.save_weekly(mentor, 1, "follow_up_day", "2").status_code, 409)
        self.assertEqual(self.save_weekly(mentor, 1, "follow_up_day", "0").status_code, 200)
        self.assertEqual(self.save_weekly(mentor, 1, "follow_up_day", "0", previous).status_code, 409)

        response = supervisor.post(endpoint, data={
            "_csrf": csrf(supervisor.get("/carteira")), **values, "target_0": 0,
        }, follow_redirects=True)
        self.assertIn("abaixo do total", response.get_data(as_text=True))
        goals = mentor.get("/acompanhamento/metas").json["goals"]
        self.assertEqual((goals[0]["completed"], goals[0]["target"]), (1, 1))
        old_goals = mentor.get("/acompanhamento/metas", query_string={"week": previous.isoformat()}).json["goals"]
        self.assertEqual((old_goals[0]["completed"], old_goals[0]["target"]), (1, 5))
        with patch("ponto_apoio.pilot_weekly.current_week", return_value=week + timedelta(weeks=1)):
            future = mentor.get("/acompanhamento/metas").json["goals"]
            self.assertEqual((future[0]["completed"], future[0]["target"]), (0, 1))

    def test_dashboard_lists_students_for_the_same_goals_and_assignments_it_counts(self):
        supervisor, first, second = (self.enter(email) for email in self.emails)
        self.assertEqual(self.save_weekly(first, 1, "follow_up_day", "0").status_code, 200)
        progress = first.get("/acompanhamento/metas").json["goals"]
        self.assertEqual(progress[0]["completed"], len(progress[0]["students"]))
        self.assertEqual([s["url"] for s in progress[0]["students"]], ["/alunos/1"])
        self.assertEqual(self.save_weekly(first, 1, "follow_up_day", "2").status_code, 200)
        changed = first.get("/acompanhamento/metas").json["goals"]
        self.assertEqual(changed[0]["students"], [])
        self.assertEqual([s["name"] for s in changed[1]["students"]], ["Ana Exemplo"])

        self.assertEqual(supervisor.post("/alunos/1/transferir", data={
            "_csrf": csrf(supervisor.get("/alunos/1")), "mentor": 3,
        }).status_code, 302)
        other_progress = second.get("/acompanhamento/metas?mentor=2").json["goals"]
        self.assertEqual(other_progress[1]["students"], [])
        self.assertEqual(self.save_weekly(second, 3, "follow_up_day", "2").status_code, 200)
        self.assertEqual(self.save_weekly(second, 2, "follow_up_day", "4").status_code, 200)

        dashboard = first.get("/acompanhamento?q=sem+resultado").get_data(as_text=True)
        goals = re.search(r'<ul data-goal-students="2">(.*?)</ul>', dashboard, re.S)[1]
        self.assertRegex(goals, r'href="/alunos/1\?from_weekly=[^"]+">Ana Exemplo')
        self.assertIn("Atribuição encerrada", goals)
        self.assertNotIn("Bruno Exemplo", goals)
        team = supervisor.get("/acompanhamento").get_data(as_text=True)
        invitations = re.search(r'<ul data-goal-students="2">(.*?)</ul>', team, re.S)[1]
        self.assertEqual(len(re.findall(r'href="/alunos/1\?from_weekly=[^"]+">Ana Exemplo', invitations)), 2)
        self.assertIn("Mentor 1", invitations)
        self.assertIn("Mentor 2", invitations)
        selected = supervisor.get("/acompanhamento?mentor=3&q=sem+resultado").get_data(as_text=True)
        selected_goals = re.search(r'<ul data-goal-students="2">(.*?)</ul>', selected, re.S)[1]
        self.assertEqual(selected_goals.count("Ana Exemplo"), 1)
        self.assertNotIn("Atribuição encerrada", selected_goals)
        self.assertNotIn("Bruno Exemplo", selected_goals)
        previous = (current_week() - timedelta(weeks=1)).isoformat()
        self.assertEqual(first.get(f"/acompanhamento/metas?week={previous}").json["goals"][1]["students"], [])

    def test_dashboard_scopes_missing_phones_and_recent_outreaches(self):
        supervisor, first, second = (self.enter(email) for email in self.emails)
        token = csrf(supervisor.get("/carteira"))
        self.assertEqual(supervisor.post("/alunos/2/editar", data={
            "_csrf": token, "name": "Bruno Exemplo", "phone": "12025550100",
        }).status_code, 302)
        self.assertEqual(supervisor.post("/alunos", data={
            "_csrf": token, "name": "Clara Exemplo", "mentor": 2,
        }).location, "/alunos/3")
        self.assertEqual(supervisor.post("/alunos/3/arquivar", data={
            "_csrf": token, "assignment_id": 3,
        }).status_code, 302)

        first_token = csrf(first.get("/carteira"))
        for number in range(7):
            first.post("/outreaches/novo", data={
                "_csrf": first_token, "title": f"Campanha A{number}", "message_template": "Olá!",
            })
        second.post("/outreaches/novo", data={
            "_csrf": csrf(second.get("/carteira")), "title": "Campanha do Mentor 2", "message_template": "Olá!",
        })
        self.assertEqual(first.post("/outreaches/7/arquivar", data={"_csrf": first_token}).status_code, 302)
        self.assertEqual(first.post("/outreaches/6/destinatarios/1", data={
            "_csrf": first_token, "send_status": "sent", "outreach_type": "ra", "week": current_week().isoformat(),
        }).status_code, 302)

        own = first.get("/acompanhamento?mentor=3").data
        self.assertIn(b"data-missing-phones>1</strong>", own)
        self.assertIn(b' href="/outreaches/6">Campanha A5</a>', own)
        self.assertIn(b"1 de 1 enviados", own)
        self.assertIn(b"Campanha A1", own)
        for title in (b"Campanha A0", b"Campanha A6", b"Campanha do Mentor 2"):
            self.assertNotIn(title, own)

        other = second.get("/acompanhamento").data
        self.assertIn(b"data-missing-phones>0</strong>", other)
        self.assertIn(b"Campanha do Mentor 2", other)
        self.assertNotIn(b"Campanha A5", other)
        team = supervisor.get("/acompanhamento").data
        self.assertIn(b"data-missing-phones>1</strong>", team)
        self.assertIn(b"Campanha A5", team)
        self.assertIn(b"Campanha do Mentor 2", team)
        self.assertNotIn(b"Campanha A1", team)
        selected = supervisor.get("/acompanhamento?mentor=3").data
        self.assertIn(b"data-missing-phones>0</strong>", selected)
        self.assertIn(b"Campanha do Mentor 2", selected)
        self.assertNotIn(b"Campanha A5", selected)

    def test_standard_followup_counts_for_team_but_not_goals(self):
        supervisor, mentor = (self.enter(email) for email in self.emails[:2])
        self.assertEqual(self.save_weekly(mentor, 1, "follow_up_day", "4").status_code, 200)
        progress = mentor.get("/acompanhamento/metas").json["goals"]
        self.assertEqual(sum(goal["completed"] for goal in progress), 0)
        self.assertIn(b"data-team-followups>1</td>", supervisor.get("/acompanhamento").data)

    def test_significant_interactions_count_students_once_per_scope_and_group_by_country(self):
        supervisor, first, second = (self.enter(email) for email in self.emails)
        with closing(sqlite3.connect(self.app.config["PILOT_DATABASE"])) as db, db:
            db.execute("UPDATE demo_students SET country=CASE id WHEN 1 THEN 'Brasil' ELSE 'Chile' END")
        self.assertEqual(self.save_weekly(first, 1, "response_status", "moderate").status_code, 200)
        self.assertEqual(self.save_weekly(second, 2, "response_status", "thanks").status_code, 200)
        response = supervisor.post("/alunos/1/transferir", data={
            "_csrf": csrf(supervisor.get("/alunos/1")), "mentor": 3,
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.save_weekly(second, 3, "response_status", "impactful").status_code, 200)
        team = supervisor.get("/acompanhamento").get_data(as_text=True)
        self.assertIn("Equipe inteira · 1 de 2 alunos", team)
        self.assertIn('<th scope="row">Brasil</th><td>1/1</td>', team)
        self.assertIn('<th scope="row">Chile</th><td>0/1</td>', team)
        mentor = supervisor.get("/acompanhamento?mentor=2").get_data(as_text=True)
        self.assertIn("Mentor selecionado · 1 de 1 alunos", mentor)
        self.assertNotIn('<th scope="row">Chile</th>', mentor)
        self.assertNotIn("Interações significativas por país", first.get("/acompanhamento").get_data(as_text=True))

    def test_drop_closes_current_assignment_and_preserves_both_mentors_followups(self):
        supervisor, mentor_one, mentor_two = (self.enter(email) for email in self.emails)
        self.assertEqual(self.save_weekly(mentor_one, 1, "follow_up_day", "0").status_code, 200)
        self.assertEqual(supervisor.post("/alunos/1/transferir", data={
            "_csrf": csrf(supervisor.get("/alunos/1")), "mentor": 3,
        }).status_code, 302)
        self.assertEqual(self.save_weekly(mentor_two, 3, "follow_up_day", "2").status_code, 200)

        form = mentor_two.get("/drops")
        report = supervisor.get("/drops")
        self.assertNotIn(b"Registrar desist", report.data)
        self.assertIn(b'<option value="3">Ana Exemplo', form.data)
        self.assertNotIn(b'<option value="1">Ana Exemplo', form.data)
        week = current_week().isoformat()
        payload = {"_csrf": csrf(form), "assignment_id": 3, "week": week, "reason": "Financeiro",
                   "academic_year": current_week().year, "academic_block": 2, "academic_week": 0}
        result = mentor_two.post("/drops", data=payload, follow_redirects=True)
        self.assertIn("Desistência registrada", result.get_data(as_text=True))
        self.assertNotIn(b'<option value="3">Ana Exemplo', result.data)
        self.assertEqual(self.save_weekly(mentor_two, 3, "follow_up_day", "").status_code, 404)
        self.assertIn(b"Financeiro", supervisor.get("/drops").data)
        self.assertNotIn(b"Ana Exemplo", mentor_one.get("/drops").data)

        self.assertNotIn(b"Ana Exemplo", mentor_two.get("/carteira").data)
        self.assertNotIn(b"Ana Exemplo", supervisor.get("/carteira").data)
        self.assertIn(b"Ana Exemplo", mentor_two.get("/carteira?view=history").data)
        self.assertIn(b"Ana Exemplo", mentor_one.get("/carteira?view=history").data)
        self.assertEqual(supervisor.get("/carteira?view=history").data.count(b">Ana Exemplo</a>"), 1)
        self.assertIn(b"data-team-followups>2</td>", supervisor.get("/acompanhamento").data)
        self.assertEqual(mentor_one.get("/acompanhamento/metas").json["goals"][0]["completed"], 1)
        self.assertEqual(mentor_two.get("/acompanhamento/metas").json["goals"][1]["completed"], 1)
        detail = supervisor.get("/alunos/1").get_data(as_text=True)
        self.assertIn("Pillar 1 - Personalizado", detail)
        self.assertIn("Pillar 2 - Convite à chamada de vídeo", detail)
        self.assertIn(f"Desistência na semana de {week} · Financeiro", detail)
        self.assertNotIn("Confirmar transferência", detail)
        self.assertIn(b"Financeiro", mentor_two.get("/alunos/1").data)
        self.assertNotIn(b"Financeiro", mentor_one.get("/alunos/1").data)

        duplicate = mentor_two.post("/drops", data=payload, follow_redirects=True)
        self.assertIn("A atribuição não está ativa na sua carteira.", duplicate.get_data(as_text=True))
        with closing(sqlite3.connect(self.app.config["PILOT_DATABASE"])) as db:
            stored = db.execute("""SELECT assignment_id, week_start, reason, academic_year, academic_block, academic_week
                                   FROM pilot_drops""").fetchall()
            self.assertEqual(stored, [(3, week, "Financeiro", current_week().year, 2, 0)])

    def test_drop_rejects_unauthorized_and_invalid_requests(self):
        supervisor, mentor = (self.enter(email) for email in self.emails[:2])
        form = mentor.get("/drops")
        for option in ("Gathering", "Financeiro", "Problemas emocionais", "Problemas técnicos do portal",
                       "Falta de recurso tecnológico", "Dificuldade de adaptação", "Não quis relatar", "Outro"):
            self.assertIn(option, form.get_data(as_text=True))
        week = current_week()
        payload = {"assignment_id": 1, "week": week.isoformat(), "reason": "Outro",
                   "academic_year": week.year, "academic_block": 1, "academic_week": -2}
        self.assertEqual(supervisor.post("/drops", data={
            "_csrf": csrf(supervisor.get("/carteira")), **payload,
        }).status_code, 403)
        payload["_csrf"] = csrf(form)
        for overrides in ({"week": (week - timedelta(weeks=1)).isoformat()},
                          {"week": "2999-01-01"}, {"reason": "inválido"},
                          {"assignment_id": 2}, {"assignment_id": 999}, {"academic_week": 8},
                          {"academic_block": 0}, {"academic_year": ""}):
            with self.subTest(overrides=overrides):
                rejected = mentor.post("/drops", data={**payload, **overrides}, follow_redirects=True)
                self.assertIn(b"flash error", rejected.data)
        self.assertEqual(self.save_weekly(mentor, 1, "doc_final", "1").status_code, 200)
        with closing(sqlite3.connect(self.app.config["PILOT_DATABASE"])) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM pilot_drops").fetchone(), (0,))

    def test_drop_report_combines_mentor_week_and_block_filters(self):
        supervisor, first, second = (self.enter(email) for email in self.emails)
        current = current_week()
        previous = current - timedelta(weeks=1)
        with closing(sqlite3.connect(self.app.config["PILOT_DATABASE"])) as db, db:
            db.execute("UPDATE assignments SET started_at=? WHERE id=2", (previous.isoformat() + " 03:00:00",))
            db.execute("UPDATE demo_students SET country=CASE id WHEN 1 THEN 'Brasil' ELSE 'Chile' END")
        for client, assignment, week, reason in (
            (first, 1, current, "Financeiro"),
            (second, 2, previous + timedelta(days=2), "Gathering"),
        ):
            client.post("/drops", data={
                "_csrf": csrf(client.get("/drops")), "assignment_id": assignment,
                "week": week.isoformat(), "reason": reason,
                "academic_year": current.year, "academic_block": assignment,
                "academic_week": 0 if assignment == 1 else -2,
            })

        def report(**filters):
            return supervisor.get("/drops", query_string=filters).get_data(as_text=True)

        weekly = supervisor.get("/acompanhamento?mentor=2").get_data(as_text=True)
        self.assertIn(f'/drops?week={current.isoformat()}&amp;mentor=2', weekly)
        self.assertIn("Ana Exemplo", report(mentor=2))
        self.assertNotIn("Bruno Exemplo", report(mentor=2))
        self.assertIn("Gathering", report(week=(previous + timedelta(days=3)).isoformat()))
        self.assertNotIn("<td>Financeiro</td>", report(week=previous.isoformat()))
        block = {"block_start": (previous + timedelta(days=2)).isoformat(), "block_end": current.isoformat()}
        self.assertIn("Ana Exemplo", report(**block))
        self.assertIn("Bruno Exemplo", report(**block))
        self.assertNotIn("Bruno Exemplo", report(mentor=2, **block))
        self.assertIn("Nenhuma desistência corresponde", report(mentor=2, week=previous.isoformat()))
        self.assertIn("Informe o início e o fim", report(block_start=current.isoformat()))
        self.assertIn("Ana Exemplo", report(academic_year=current.year, academic_block=1, academic_week=0))
        self.assertNotIn("Bruno Exemplo", report(academic_year=current.year, academic_block=1, academic_week=0))
        self.assertIn("Bruno Exemplo", report(academic_week=-2))
        self.assertNotIn("Ana Exemplo", report(academic_week=-2))
        self.assertNotIn(b"Bruno Exemplo", first.get("/drops?mentor=3").data)
        mentor_history = first.get("/drops?country=Chile&reason=Gathering&academic_week=-2").data
        self.assertIn(b"Ana Exemplo", mentor_history)
        self.assertNotIn(b"Filtrar desist", mentor_history)
        filtered = report(country="Chile", reason="Gathering")
        self.assertIn("Relatório de Drops", filtered)
        self.assertIn("Bruno Exemplo", filtered)
        self.assertNotIn("Ana Exemplo", filtered)
        exported = supervisor.get("/drops", query_string={"country": "Chile", "reason": "Gathering", "export": "csv"})
        self.assertIn("relatorio-drops.csv", exported.headers["Content-Disposition"])
        self.assertIn("Bruno Exemplo;Mentor 2;Chile;", exported.data.decode("utf-8-sig"))
        self.assertNotIn(b"Ana Exemplo", exported.data)
        self.assertEqual(first.get("/drops?export=csv").status_code, 403)

    def test_weekly_board_shares_pinned_notices_and_persistent_kbs(self):
        supervisor, mentor = (self.enter(email) for email in self.emails[:2])
        week = current_week()
        previous = week - timedelta(weeks=1)
        payload = {"_csrf": csrf(supervisor.get("/acompanhamento")), "week": week.isoformat()}
        denied = {"_csrf": csrf(mentor.get("/acompanhamento")), "week": week.isoformat()}
        self.assertEqual(mentor.post("/avisos", data=denied).status_code, 403)
        self.assertEqual(mentor.post("/kbs", data=denied).status_code, 403)

        for title, notice_week, pin in (
            ("Aviso anterior", previous, "1"),
            ("Revisar documentação", week, "1"),
            ("Link da reunião", week, "1"),
            ("Atualização de quinta", week, ""),
        ):
            response = supervisor.post("/avisos", data={
                **payload, "week": notice_week.isoformat(), "title": title,
                "message": "Texto fictício", "url": "https://example.org/reuniao", "highlighted": pin,
            })
            self.assertEqual(response.status_code, 302)
        self.assertEqual(supervisor.post("/kbs", data={
            **payload, "title": "Guia de suporte", "url": "https://example.org/kb",
        }).status_code, 302)

        page = mentor.get("/acompanhamento").get_data(as_text=True)
        self.assertEqual(page.count('class="pilot-notice-highlight"'), 1)
        self.assertLess(page.index("Link da reunião"), page.index("Atualização de quinta"))
        self.assertNotIn("Aviso anterior", page)
        self.assertNotIn("Novo aviso", page)
        self.assertNotIn("Editar link", page)
        self.assertIn('href="https://example.org/kb"', page)
        self.assertLess(page.index("Metas da semana"), page.index("Quadro de avisos"))
        self.assertLess(page.index("Acompanhamento por aluno"), page.index("Quadro de avisos"))

        earlier = mentor.get("/acompanhamento", query_string={"week": previous.isoformat()}).get_data(as_text=True)
        self.assertIn("Aviso anterior", earlier)
        self.assertEqual(earlier.count('class="pilot-notice-highlight"'), 1)
        self.assertIn("Guia de suporte", earlier)
        self.assertNotIn("Link da reunião", earlier)
        self.assertEqual(supervisor.post("/avisos/1", data={**payload, "action": "archive"}).status_code, 404)
        self.assertEqual(supervisor.post("/avisos/3", data={**payload, "action": "archive"}).status_code, 302)
        self.assertNotIn("Link da reunião", mentor.get("/acompanhamento").get_data(as_text=True))
        self.assertEqual(supervisor.post("/kbs/1", data={**payload, "action": "archive"}).status_code, 302)
        self.assertNotIn("Guia de suporte", mentor.get("/acompanhamento").get_data(as_text=True))

    def test_board_rejects_invalid_links_and_saves_edits(self):
        supervisor, mentor = (self.enter(email) for email in self.emails[:2])
        payload = {"_csrf": csrf(supervisor.get("/carteira")), "week": current_week().isoformat()}
        bad_url = "javascript:exemplo()"
        for endpoint, data in (
            ("/avisos", {"title": "Aviso inválido", "message": "Texto", "url": bad_url}),
            ("/kbs", {"title": "KB inválida", "url": bad_url}),
        ):
            result = supervisor.post(endpoint, data={**payload, **data}, follow_redirects=True)
            self.assertIn(b"flash error", result.data)
            self.assertNotIn(b'href="javascript:', result.data)

        supervisor.post("/avisos", data={**payload, "title": "Título antigo", "message": "Texto antigo"})
        supervisor.post("/kbs", data={**payload, "title": "Guia antigo", "url": "https://example.org/antigo"})
        self.assertEqual(supervisor.post("/avisos/1", data={
            **payload, "title": "Título novo", "message": "Texto atualizado", "highlighted": "1",
        }).status_code, 302)
        self.assertEqual(supervisor.post("/kbs/1", data={
            **payload, "title": "Guia novo", "url": "https://example.org/novo",
        }).status_code, 302)
        page = mentor.get("/acompanhamento").get_data(as_text=True)
        self.assertIn("Título novo", page)
        self.assertIn("Texto atualizado", page)
        self.assertIn("Guia novo", page)
        self.assertIn('href="https://example.org/novo"', page)
        self.assertNotIn("Título antigo", page)
        self.assertNotIn("Guia antigo", page)

    def test_complete_profile_archive_restore_and_link_duplicate_history(self):
        supervisor, first, second = (self.enter(email) for email in self.emails)
        token = csrf(supervisor.get("/carteira"))
        data = {"_csrf": token, "name": "Clara Exemplo", "country": "Chile", "phone": "+1 (202) 555-0100",
                "email": "clara@example.org", "program": "BYU MLP", "notes": "Observação fictícia"}
        created = supervisor.post("/alunos", data={**data, "mentor": 2})
        self.assertEqual(created.location, "/alunos/3")
        self.assertIn(b"12025550100", first.get("/alunos/3").data)
        self.assertEqual(second.post("/alunos/3/editar", data={
            **data, "_csrf": csrf(second.get("/carteira")), "assignment_id": 3, "name": "Outro nome",
        }).status_code, 404)
        self.assertEqual(supervisor.post("/alunos/3/editar", data={
            **data, "country": "Brasil", "phone": "+1 202 555 0101",
        }).status_code, 302)
        self.assertIn(b"12025550101", first.get("/alunos/3").data)
        self.assertEqual(self.save_weekly(first, 3, "doc_final", "1").status_code, 200)
        self.assertEqual(first.post("/outreaches/novo", data={
            "_csrf": csrf(first.get("/carteira")), "title": "Campanha do cadastro conciliado", "message_template": "Olá, {nome}!",
        }).status_code, 302)
        self.assertEqual(supervisor.post("/alunos/3/arquivar", data={**data, "assignment_id": 3}).status_code, 302)
        self.assertNotIn(b"12025550101", first.get("/alunos/3").data)
        self.assertIn(b"DOC Final feita", first.get("/alunos/3").data)
        self.assertEqual(supervisor.post("/alunos/3/reativar", data={**data, "mentor": 3}).status_code, 302)
        self.assertIn(b"12025550101", second.get("/alunos/3").data)
        self.assertNotIn(b"DOC Final feita", second.get("/alunos/3").data)
        self.assertEqual(supervisor.post("/alunos/3/arquivar", data={**data, "assignment_id": 4}).status_code, 302)

        target = supervisor.post("/alunos", data={"_csrf": token, "name": "Clara Exemplo", "mentor": 3})
        self.assertEqual(target.location, "/alunos/4")
        merged = supervisor.post("/alunos/3/conciliar", data={"_csrf": token, "target": 4})
        self.assertEqual(merged.location, "/alunos/4")
        self.assertIn(b"DOC Final feita", supervisor.get("/alunos/4").data)
        self.assertNotIn(b"DOC Final feita", second.get("/alunos/4").data)
        self.assertIn(b"DOC Final feita", first.get("/alunos/3").data)
        self.assertIn(b"12025550101", second.get("/alunos/4").data)
        self.assertNotIn(b"Reativar aluno", supervisor.get("/alunos/3").data)
        self.assertIn(b"Campanha do cadastro conciliado", supervisor.get("/alunos/4").data)
        self.assertIn(b"Campanha do cadastro conciliado", first.get("/alunos/3").data)
        self.assertNotIn(b"Campanha do cadastro conciliado", second.get("/alunos/4").data)

    def test_csv_import_reviews_assignments_and_rejects_replay(self):
        supervisor, first, second = (self.enter(email) for email in self.emails)
        token = csrf(supervisor.get("/importar"))
        self.assertEqual(first.get("/importar").status_code, 403)
        self.assertEqual(first.post("/importar/confirmar", data={"_csrf": csrf(first.get("/carteira"))}).status_code, 403)
        sheet = (
            "Nome;Telefone;Email;País\nClara Exemplo;12025550100.0;clara@example.org;Chile\n"
            "Davi Exemplo;inválido;;Brasil\nAna Exemplo;;;Brasil\n"
        ).encode("utf-8")
        preview = supervisor.post("/importar", data={"_csrf": token, "file": (io.BytesIO(sheet), "alunos.csv")})
        self.assertIn("Conferir colunas e atribuição", preview.get_data(as_text=True))
        review = supervisor.post("/importar/revisar", data={
            "_csrf": token, "mentor": 3, "name_column": 0, "phone_column": 1,
            "email_column": 2, "country_column": 3,
            "batch_token": re.search(rb'name="batch_token" value="([^"]+)"', preview.data)[1].decode(),
        })
        html = review.get_data(as_text=True)
        self.assertIn("Alunos que serão atribuídos a Mentor 2", html)
        self.assertIn("Linha 3", html)
        self.assertIn("Linha 4", html)
        self.assertNotIn(b"Clara Exemplo", second.get("/acompanhamento").data)
        revision = re.search(rb'name="revision" value="([^"]+)"', review.data)[1].decode()
        response = supervisor.post("/importar/confirmar", data={"_csrf": token, "revision": revision})
        self.assertEqual(response.location, "/importar/resultado")
        report = supervisor.get(response.location).get_data(as_text=True)
        self.assertIn("1 aluno(s) adicionado(s)", report)
        self.assertIn("2 linha(s) ignorada(s)", report)
        self.assertIn("Linha;Motivo", supervisor.get("/importar/resultado.csv").get_data(as_text=True))
        self.assertIn(b"Clara Exemplo", second.get("/acompanhamento").data)
        self.assertNotIn(b"Clara Exemplo", first.get("/acompanhamento").data)
        self.assertIn(b"12025550100", second.get("/alunos/3").data)
        self.assertIn(b"Chile", second.get("/alunos/3").data)
        replay = supervisor.post("/importar/confirmar", data={"_csrf": token, "revision": revision})
        self.assertEqual(replay.location, "/importar")

    def test_team_import_maps_mentors_and_saves_groups_before_campaign_assignment(self):
        supervisor, first, second = (self.enter(email) for email in self.emails)
        token = csrf(supervisor.get("/importar"))
        campaign = first.post("/outreaches/novo", data={
            "_csrf": csrf(first.get("/carteira")), "title": "Orientação PC",
            "message_template": "Olá, {nome}!", "audience": "pc",
        }).location
        sheet = (
            "Nome,Mentor,País,Telefone\nClara Exemplo,Mentor 1,Chile,12025550100\n"
            "Davi Exemplo,Mentor 1,Brasil,\nElisa Exemplo,Nome na planilha,Peru,\n"
            "Fábio Exemplo,,Brasil,\nAna Exemplo,Nome na planilha,Brasil,\n"
        ).encode("utf-8")
        preview = supervisor.post("/importar", data={
            "_csrf": token, "import_mode": "team", "file": (io.BytesIO(sheet), "equipe.csv"),
        })
        self.assertNotIn(b'name="phone_column"', preview.data)
        columns = {
            "_csrf": token, "name_column": 0, "mentor_column": 1, "country_column": 2,
            "batch_token": re.search(rb'name="batch_token" value="([^"]+)"', preview.data)[1].decode(),
        }
        mapping = supervisor.post("/importar/revisar", data=columns)
        self.assertIn(b'<option value="2" selected>Mentor 1</option>', mapping.data)
        review = supervisor.post("/importar/revisar", data={
            **columns, "resolve_mentors": "yes", "mentor_0": 2, "mentor_1": 3,
        })
        self.assertIn(b"Programa para os selecionados", review.data)
        self.assertIn(b"Programa de Clara Exemplo", review.data)
        self.assertIn(b"Programa de Elisa Exemplo", review.data)
        self.assertIn(b"Linha 5", review.data)
        self.assertIn(b"Linha 6", review.data)
        self.assertNotIn(b"Clara Exemplo", first.get("/carteira").data)
        revision = re.search(rb'name="revision" value="([^"]+)"', review.data)[1].decode()
        rejected = supervisor.post("/importar/confirmar", data={
            "_csrf": token, "revision": revision, "group_2": "inválido",
        })
        self.assertEqual(rejected.status_code, 400)
        self.assertNotIn(b"Clara Exemplo", first.get("/carteira").data)
        result = supervisor.post("/importar/confirmar", data={
            "_csrf": token, "revision": revision, "group_2": "pc", "group_3": "cd", "group_4": "cd",
        }, follow_redirects=True)
        self.assertIn(b"3 aluno(s) adicionado(s)", result.data)
        self.assertIn(b"2 linha(s) ignorada(s)", result.data)
        self.assertIn(b"Elisa Exemplo", second.get("/carteira").data)
        self.assertNotIn(b"Elisa Exemplo", first.get("/carteira").data)
        self.assertIn(b"Ana Exemplo", first.get("/carteira").data)
        self.assertNotIn(b"Ana Exemplo", second.get("/carteira").data)
        self.assertIn(b"Clara Exemplo", first.get(campaign).data)
        self.assertNotIn(b"Davi Exemplo", first.get(campaign).data)
        self.assertIn(b"Chile", first.get("/alunos/3").data)
        self.assertNotIn(b"12025550100", first.get("/alunos/3").data)

    def test_single_portfolio_import_selects_mentor_and_program(self):
        supervisor, first, second = (self.enter(email) for email in self.emails)
        token = csrf(supervisor.get("/importar"))
        sheet = "Nome,País,Telefone\nClara Exemplo,Chile,12025550100\n".encode("utf-8")
        preview = supervisor.post("/importar", data={
            "_csrf": token, "import_mode": "single", "file": (io.BytesIO(sheet), "carteira.csv"),
        })
        self.assertIn(b'name="mentor"', preview.data)
        self.assertIn(b'name="country_column"', preview.data)
        self.assertNotIn(b'name="phone_column"', preview.data)
        self.assertNotIn(b'name="program_column"', preview.data)
        review = supervisor.post("/importar/revisar", data={
            "_csrf": token, "mentor": 3, "name_column": 0, "country_column": 1,
            "batch_token": re.search(rb'name="batch_token" value="([^"]+)"', preview.data)[1].decode(),
        })
        self.assertIn(b"Programa para os selecionados", review.data)
        self.assertIn(b"Programa de Clara Exemplo", review.data)
        result = supervisor.post("/importar/confirmar", data={
            "_csrf": token, "group_2": "cd",
            "revision": re.search(rb'name="revision" value="([^"]+)"', review.data)[1].decode(),
        }, follow_redirects=True)
        self.assertIn(b"1 aluno(s) adicionado(s)", result.data)
        self.assertNotIn(b"Clara Exemplo", first.get("/carteira").data)
        student = second.get("/alunos/3").data
        self.assertIn(b"Chile", student)
        self.assertIn(b"C&amp;D", student)
        self.assertNotIn(b"12025550100", student)

    def test_excel_import_updates_only_blank_contacts_of_selected_mentor(self):
        supervisor, first, second = (self.enter(email) for email in self.emails)
        token = csrf(supervisor.get("/carteira"))
        supervisor.post("/alunos/1/editar", data={"_csrf": token, "name": "Ana Exemplo", "email": "ana@example.org"})
        workbook = Workbook()
        workbook.active.append(["Nome", "Telefone", "E-mail"])
        workbook.active.append(["Ana Exemplo", 12025550104, "troca@example.org"])
        workbook.active.append(["Bruno Exemplo", 12025550105, "bruno@example.org"])
        buffer = io.BytesIO()
        workbook.save(buffer)
        workbook.close()
        buffer.seek(0)
        preview = supervisor.post("/importar", data={"_csrf": token, "file": (buffer, "alunos.xlsx")})
        review = supervisor.post("/importar/revisar", data={
            "_csrf": token, "mentor": 2, "name_column": 0, "phone_column": 1,
            "email_column": 2, "update_contacts": "yes",
            "batch_token": re.search(rb'name="batch_token" value="([^"]+)"', preview.data)[1].decode(),
        })
        self.assertIn(b"12025550104", review.data)
        self.assertNotIn(b"troca@example.org", review.data)
        revision = re.search(rb'name="revision" value="([^"]+)"', review.data)[1].decode()
        result = supervisor.post("/importar/confirmar", data={"_csrf": token, "revision": revision}, follow_redirects=True)
        self.assertIn(b"1 cadastro(s) atualizado(s)", result.data)
        self.assertIn(b"1 linha(s) ignorada(s)", result.data)
        self.assertIn(b"ana@example.org", first.get("/alunos/1").data)
        self.assertIn(b"12025550104", first.get("/alunos/1").data)
        self.assertNotIn(b"12025550105", second.get("/alunos/2").data)

    def test_campaign_whatsapp_links_and_send_tracking_are_scoped_to_portfolio(self):
        supervisor, first, second = (self.enter(email) for email in self.emails)
        chief_token = csrf(supervisor.get("/carteira"))
        first_token = csrf(first.get("/carteira"))
        second_token = csrf(second.get("/carteira"))
        supervisor.post("/alunos/1/editar", data={
            "_csrf": chief_token, "name": "Ana Exemplo", "phone": "+1 (202) 555-0100",
        })
        self.assertEqual(supervisor.post("/outreaches/novo", data={"_csrf": chief_token}).status_code, 403)
        created = first.post("/outreaches/novo", data={
            "_csrf": first_token, "title": "Recado da semana", "message_template": "Olá, {nome}! A & B 😊",
        })
        self.assertEqual(created.location, "/outreaches/1")
        detail = first.get(created.location).get_data(as_text=True)
        self.assertIn("Olá, Ana! A &amp; B 😊", detail)
        self.assertNotIn("Bruno Exemplo", detail)
        for prefix in ("https://web.whatsapp.com/send?", "whatsapp://send?"):
            self.assertIn(prefix + "phone=12025550100&amp;text=Ol%C3%A1%2C%20Ana%21%20A%20%26%20B%20%F0%9F%98%8A", detail)
        self.assertNotIn(b"Recado da semana", second.get("/outreaches").data)
        self.assertEqual(second.get(created.location).status_code, 404)
        self.assertIn(b"Recado da semana", supervisor.get("/outreaches").data)
        self.assertNotIn(b"12025550100", supervisor.get(created.location).data)

        recipient = "/outreaches/1/destinatarios/1"
        send = {"week": current_week().isoformat(), "outreach_type": "ra", "send_status": "sent"}
        self.assertEqual(second.post(recipient, data={**send, "_csrf": second_token}).status_code, 404)
        self.assertEqual(supervisor.post(recipient, data={**send, "_csrf": chief_token}).status_code, 403)
        self.assertEqual(first.post("/outreaches/1/destinatarios/2", data={**send, "_csrf": first_token}).status_code, 404)
        self.assertEqual(self.save_weekly(first, 1, "doc_initial", "1").status_code, 200)
        self.assertEqual(first.post(recipient, data={**send, "_csrf": first_token}).status_code, 302)
        self.assertIn(b"1 de 1 enviados", first.get(created.location).data)
        self.assertNotIn(b"whatsapp://send?", first.get(created.location).data)
        weekly = first.get("/acompanhamento?outreach=ra").data
        self.assertIn(b"Ana Exemplo", weekly)
        self.assertIn(b'name="value" value="1" aria-label="DOC Inicial de Ana Exemplo" checked', weekly)

        supervisor.post("/alunos/1/transferir", data={"_csrf": chief_token, "mentor": 3})
        after_transfer = first.get(created.location).get_data(as_text=True)
        self.assertIn("Atribuição encerrada", after_transfer)
        self.assertIn("1 de 1 enviados", after_transfer)
        self.assertNotIn("12025550100", after_transfer)
        self.assertEqual(first.post(recipient, data={**send, "_csrf": first_token}).status_code, 404)
        self.assertNotIn(b"Ana Exemplo", second.get("/acompanhamento?outreach=ra").data)

    def test_student_campaign_history_preserves_assignments_and_send_dates(self):
        supervisor, first, second = (self.enter(email) for email in self.emails)
        supervisor_token = csrf(supervisor.get("/carteira"))
        first_token = csrf(first.get("/carteira"))
        second_token = csrf(second.get("/carteira"))
        self.assertIn(b"Nenhum outreach registrado para este aluno.", first.get("/alunos/1").data)

        first.post("/outreaches/novo", data={
            "_csrf": first_token, "title": "Campanha Primeira", "message_template": "Olá, {nome}!",
        })
        with patch("ponto_apoio.pilot_campaigns.utc_timestamp", return_value="2026-01-06 01:30:00"):
            result = first.post("/outreaches/1/destinatarios/1", data={
                "_csrf": first_token, "week": current_week().isoformat(),
                "outreach_type": "ra", "send_status": "sent",
            })
        self.assertEqual(result.status_code, 302)
        recipient = 'href="/outreaches/1">Campanha Primeira</a>'
        sent_date = 'datetime="2026-01-05T22:30:00-03:00">05/01/2026 às 22:30'
        first_view = first.get("/alunos/1").get_data(as_text=True)
        self.assertIn(recipient, first_view)
        self.assertIn('class="badge sent">Enviado', first_view)
        self.assertIn(sent_date, first_view)

        first.post("/outreaches/1/situacao", data={"_csrf": first_token, "status": "closed"})
        supervisor.post("/alunos/1/transferir", data={"_csrf": supervisor_token, "mentor": 3})
        second.post("/outreaches/novo", data={
            "_csrf": second_token, "title": "Campanha Segunda", "message_template": "Olá, {nome}!",
        })
        previous = first.get("/alunos/1").get_data(as_text=True)
        current = second.get("/alunos/1").get_data(as_text=True)
        overview = supervisor.get("/alunos/1").get_data(as_text=True)
        self.assertIn(recipient, previous)
        self.assertIn("Atribuição encerrada", previous)
        self.assertIn(sent_date, previous)
        self.assertNotIn("Campanha Segunda", previous)
        self.assertNotIn("Campanha Primeira", current)
        self.assertIn('href="/outreaches/2">Campanha Segunda</a>', current)
        self.assertIn('class="badge pending">Pendente', current)
        self.assertNotIn("<time", current)
        self.assertIn("Campanha Primeira", overview)
        self.assertIn("Campanha Segunda", overview)
        self.assertIn(sent_date, overview)
        self.assertNotIn(b"Campanha Primeira", supervisor.get("/alunos/2").data)

    def test_open_campaign_adds_new_assignments_and_closed_campaign_retains_history(self):
        supervisor, first = (self.enter(email) for email in self.emails[:2])
        owner_token = csrf(first.get("/carteira"))
        chief_token = csrf(supervisor.get("/carteira"))
        first.post("/outreaches/novo", data={
            "_csrf": owner_token, "title": "Carteira", "message_template": "Olá, {nome}!",
        })
        supervisor.post("/alunos", data={"_csrf": chief_token, "name": "Clara Exemplo", "mentor": 2})
        self.assertIn(b"Clara Exemplo", first.get("/outreaches/1").data)
        self.assertEqual(first.post("/outreaches/1/situacao", data={"_csrf": owner_token, "status": "closed"}).status_code, 302)
        supervisor.post("/alunos", data={"_csrf": chief_token, "name": "Davi Exemplo", "mentor": 2})
        closed = first.get("/outreaches/1").data
        self.assertIn(b"Clara Exemplo", closed)
        self.assertNotIn(b"Davi Exemplo", closed)
        self.assertEqual(first.post("/outreaches/1/destinatarios/3", data={
            "_csrf": owner_token, "send_status": "skip",
        }).status_code, 409)
        self.assertEqual(first.post("/outreaches/1/situacao", data={"_csrf": owner_token, "status": "open"}).status_code, 302)
        self.assertIn(b"Davi Exemplo", first.get("/outreaches/1").data)
        self.assertEqual(first.post("/outreaches/1/destinatarios/3", data={
            "_csrf": owner_token, "send_status": "skip",
        }).status_code, 302)
        filtered = first.get("/outreaches/1?status=skip").data
        self.assertIn(b"Clara Exemplo", filtered)
        self.assertNotIn(b"Davi Exemplo", filtered)
        self.assertNotIn(b"Marcar enviado", filtered)

    def test_campaign_audience_uses_only_the_current_mentor_assignments(self):
        supervisor, first, second = (self.enter(email) for email in self.emails)
        chief = {"_csrf": csrf(supervisor.get("/carteira"))}
        owner = {"_csrf": csrf(first.get("/carteira"))}
        other = {"_csrf": csrf(second.get("/carteira"))}

        def create(client, access, title, **fields):
            response = client.post("/outreaches/novo", data={
                **access, "title": title, "message_template": "Olá, {nome}!", **fields,
            })
            self.assertEqual(response.status_code, 302)
            return response.location

        form = first.get("/outreaches/novo").get_data(as_text=True)
        self.assertIn('<option value="all" selected>Todos · 1 aluno</option>', form)
        self.assertIn('<option value="pc">PC · 0 alunos</option>', form)
        self.assertEqual(first.post("/outreaches/novo", data={
            **owner, "title": "Inválido", "message_template": "Olá!", "audience": "both",
        }).status_code, 400)
        self.assertEqual(supervisor.get("/outreaches/novo").status_code, 403)
        all_url = create(first, owner, "Boas-vindas de Ana")
        pc_url = create(first, owner, "Orientação anterior PC", audience="pc")
        cd_url = create(first, owner, "Orientação anterior CD", audience="cd")
        next_url = create(second, other, "Orientação do novo mentor", audience="cd")

        self.assertIn(b"Ana Exemplo", first.get(all_url).data)
        self.assertNotIn(b"Bruno Exemplo", first.get(all_url).data)
        self.assertNotIn(b"Ana Exemplo", first.get(pc_url).data)
        self.assertEqual(second.get(pc_url).status_code, 404)
        identity = "/alunos/1/identificacao"
        self.assertEqual(second.post(identity, data={
            **other, "assignment_id": 1, "student_group": "pc",
        }).status_code, 404)
        self.assertEqual(first.post(identity, data={
            **owner, "assignment_id": 1, "student_group": "both",
        }).status_code, 400)
        self.assertEqual(first.post(identity, data={
            **owner, "assignment_id": 1, "student_group": "pc",
        }).status_code, 302)
        self.assertIn(b"Ana Exemplo", first.get(pc_url).data)
        self.assertIn(b"Ana Exemplo", supervisor.get(pc_url).data)
        self.assertNotIn(b"Marcar enviado", supervisor.get(pc_url).data)
        self.assertNotIn(b"Ana Exemplo", first.get(cd_url).data)
        self.assertNotIn(b"Ana Exemplo", second.get(next_url).data)

        recipient = pc_url + "/destinatarios/1"
        self.assertEqual(first.post(recipient, data={
            **owner, "week": current_week().isoformat(), "outreach_type": "ra", "send_status": "sent",
        }).status_code, 302)
        self.assertEqual(first.post(identity, data={
            **owner, "assignment_id": 1, "student_group": "cd",
        }).status_code, 302)
        self.assertIn(b"1 de 1 enviados", first.get(pc_url).data)
        self.assertEqual(first.post(recipient, data={**owner, "send_status": "pending"}).status_code, 404)
        self.assertIn(b"Ana Exemplo", first.get(cd_url).data)

        first.post(cd_url + "/situacao", data={**owner, "status": "closed"})
        first.post(identity, data={**owner, "assignment_id": 1, "student_group": ""})
        self.assertIn(b"Ana Exemplo", first.get(cd_url).data)
        first.post(cd_url + "/situacao", data={**owner, "status": "open"})
        self.assertNotIn(b"Ana Exemplo", first.get(cd_url).data)
        first.post(identity, data={**owner, "assignment_id": 1, "student_group": "cd"})
        supervisor.post("/alunos/1/transferir", data={**chief, "mentor": 3})
        self.assertEqual(first.post(identity, data={
            **owner, "assignment_id": 1, "student_group": "pc",
        }).status_code, 404)
        self.assertIn("Orientação anterior PC".encode(), first.get("/alunos/1").data)
        self.assertNotIn("Orientação anterior PC".encode(), second.get("/alunos/1").data)
        self.assertIn(b"Ana Exemplo", second.get(next_url).data)
        self.assertIn(b"1 de 1 enviados", supervisor.get(pc_url).data)

    def test_bulk_groups_campaign_edit_and_student_send_follow_transfer(self):
        supervisor, first, second = (self.enter(email) for email in self.emails)
        owner = {"_csrf": csrf(first.get("/carteira"))}
        other = {"_csrf": csrf(second.get("/carteira"))}
        chief = {"_csrf": csrf(supervisor.get("/carteira"))}
        campaign = first.post("/outreaches/novo", data={
            **owner, "title": "Orientação PC", "message_template": "Olá, {nome}!", "audience": "pc",
        }).location
        self.assertEqual(first.post("/carteira/grupos", data={
            **owner, "student_ids": [1, 2], "student_group": "pc",
        }).status_code, 404)
        self.assertNotIn(b"Ana Exemplo", first.get(campaign).data)
        self.assertEqual(supervisor.post("/carteira/grupos", data={
            **chief, "student_ids": [1], "student_group": "pc",
        }).status_code, 403)
        self.assertEqual(first.post("/carteira/grupos", data={
            **owner, "student_ids": [1], "student_group": "pc",
        }).status_code, 302)
        self.assertIn(b"Ana Exemplo", first.get(campaign).data)
        self.assertEqual(second.get(campaign + "/editar").status_code, 404)
        self.assertEqual(first.post(campaign + "/editar", data={
            **owner, "title": "Orientação revisada", "message_template": "Bom dia, {nome}!", "audience": "pc",
        }).location, campaign)
        self.assertIn(b"Bom dia, Ana!", first.get("/alunos/1").data)
        delivery = first.post(campaign + "/destinatarios/1", data={
            **owner, "week": current_week().isoformat(), "outreach_type": "ra", "send_status": "sent",
            "from_student": "1",
        })
        self.assertEqual(delivery.location, "/alunos/1")
        self.assertIn(b"1 de 1 alunos ativos", first.get("/outreaches").data)
        next_campaign = second.post("/outreaches/novo", data={
            **other, "title": "Boas-vindas C&D", "message_template": "Bem-vinda, {nome}!", "audience": "cd",
        }).location
        self.assertEqual(first.post("/carteira/grupos", data={
            **owner, "student_ids": [1], "student_group": "cd",
        }).status_code, 302)
        self.assertIn(b"1 de 1 enviados", first.get(campaign).data)
        self.assertEqual(supervisor.post("/alunos/1/transferir", data={**chief, "mentor": 3}).status_code, 302)
        self.assertIn(b"Ana Exemplo", second.get(next_campaign).data)
        self.assertNotIn("Orientação revisada".encode(), second.get("/alunos/1").data)
        self.assertIn("Orientação revisada".encode(), supervisor.get("/alunos/1").data)
        self.assertIn("Orientação revisada".encode(), first.get("/alunos/1").data)
        self.assertNotIn(b"Marcar enviado", first.get("/alunos/1").data)
        self.assertIn(b"0 de 2 alunos ativos", second.get("/outreaches").data)
        self.assertIn(b"1 de 2 alunos ativos", supervisor.get("/acompanhamento").data)

    def test_campaign_list_combines_title_status_archive_and_pagination(self):
        supervisor, first, second = (self.enter(email) for email in self.emails)
        with closing(sqlite3.connect(self.app.config["PILOT_DATABASE"])) as db, db:
            db.executemany("""
                INSERT INTO pilot_campaigns(mentor_id, title, message_template, status, archived_at)
                VALUES (?, ?, 'Mensagem fictícia', ?, ?)
            """, [(2, f"Revisão semanal {number:02}", "open", None) for number in range(21)] + [
                (2, "Revisão encerrada", "closed", None),
                (2, "Revisão arquivada", "closed", "2026-01-05 12:00:00"),
                (2, "Outro título", "open", None),
                (3, "Revisão de outro mentor", "open", None),
                (3, "Revisão arquivada de outro mentor", "closed", "2026-01-05 12:00:00"),
            ])

        active = first.get("/outreaches?q=REVISAO&status=open").get_data(as_text=True)
        self.assertIn("Revisão semanal 20", active)
        for hidden in ("Revisão semanal 00", "Revisão encerrada", "Revisão arquivada", "Outro título", "Revisão de outro mentor"):
            self.assertNotIn(hidden, active)
        self.assertIn('href="/outreaches?q=REVISAO&amp;status=open&amp;page=2">Próxima', active)
        last = first.get("/outreaches?q=REVISAO&status=open&page=2").get_data(as_text=True)
        self.assertIn("Revisão semanal 00", last)
        self.assertIn("Página 2 de 2", last)
        archived_url = "/outreaches?view=archived&q=revisao&status=closed"
        own_archive = first.get(archived_url).get_data(as_text=True)
        self.assertIn(">Revisão arquivada</a>", own_archive)
        self.assertNotIn("Revisão arquivada de outro mentor", own_archive)
        self.assertNotIn("Revisão encerrada", own_archive)
        self.assertIn("Revisão arquivada de outro mentor", supervisor.get(archived_url).get_data(as_text=True))
        self.assertNotIn(b">Revis", second.get("/outreaches?q=semanal").data)

    def test_only_campaign_owner_can_archive_and_recover_as_closed(self):
        supervisor, first, second = (self.enter(email) for email in self.emails)
        first_token = csrf(first.get("/carteira"))
        supervisor_token = csrf(supervisor.get("/carteira"))
        second_token = csrf(second.get("/carteira"))
        first.post("/outreaches/novo", data={
            "_csrf": first_token, "title": "Envios preservados", "message_template": "Olá, {nome}!",
        })
        detail_url = "/outreaches/1"
        archive_url = detail_url + "/arquivar"
        restore_url = detail_url + "/recuperar"
        status_url = detail_url + "/situacao"
        send_url = detail_url + "/destinatarios/1"
        send = {"_csrf": first_token, "week": current_week().isoformat(), "outreach_type": "ra", "send_status": "sent"}
        self.assertEqual(first.post(send_url, data=send).status_code, 302)
        for url in (archive_url, restore_url):
            self.assertEqual(second.post(url, data={"_csrf": second_token}).status_code, 404)
            self.assertEqual(supervisor.post(url, data={"_csrf": supervisor_token}).status_code, 403)
        self.assertEqual(first.post(archive_url, data={}).status_code, 400)
        self.assertEqual(first.post(archive_url, data={"_csrf": first_token}).location, "/outreaches?view=archived")
        self.assertEqual(first.post(archive_url, data={"_csrf": first_token}).status_code, 409)
        self.assertNotIn(b"Envios preservados", first.get("/outreaches").data)
        self.assertIn(b"Envios preservados", first.get("/outreaches?view=archived").data)
        self.assertIn(b"Envios preservados", supervisor.get("/outreaches?view=archived").data)

        archived = first.get(detail_url).data
        self.assertIn(b"Recuperar outreach", archived)
        self.assertIn(b"1 de 1 enviados", archived)
        self.assertNotIn(b"Marcar enviado", archived)
        self.assertNotIn(b"Recuperar outreach", supervisor.get(detail_url).data)
        self.assertEqual(second.get(detail_url).status_code, 404)
        self.assertIn(b"Outreach arquivado", first.get("/alunos/1").data)
        self.assertEqual(first.post(status_url, data={"_csrf": first_token, "status": "open"}).status_code, 409)
        self.assertEqual(first.post(send_url, data={**send, "send_status": "pending"}).status_code, 409)

        self.assertEqual(supervisor.post("/alunos", data={
            "_csrf": supervisor_token, "name": "Clara Exemplo", "mentor": 2,
        }).status_code, 302)
        self.assertEqual(first.post(restore_url, data={"_csrf": first_token}).location, detail_url)
        self.assertEqual(first.post(restore_url, data={"_csrf": first_token}).status_code, 409)
        recovered = first.get(detail_url).data
        self.assertIn(b"Reabrir outreach", recovered)
        self.assertIn(b"1 de 1 enviados", recovered)
        self.assertNotIn(b"Clara Exemplo", recovered)
        self.assertNotIn(b"Envios preservados", first.get("/outreaches?view=archived").data)
        self.assertEqual(first.post(status_url, data={"_csrf": first_token, "status": "open"}).status_code, 302)
        self.assertIn(b"1 de 2 enviados", first.get(detail_url).data)

    def test_pilot_adds_campaign_archive_column_to_existing_database(self):
        config = self.app.config
        first = self.enter(self.emails[1])
        first.post("/outreaches/novo", data={
            "_csrf": csrf(first.get("/carteira")), "title": "Campanha anterior", "message_template": "Mensagem fictícia",
        })
        with closing(sqlite3.connect(config["PILOT_DATABASE"])) as db, db:
            db.execute("ALTER TABLE pilot_campaigns DROP COLUMN archived_at")

        create_pilot(config, self.auth)
        self.assertIn(b"Campanha anterior", first.get("/outreaches").data)
        self.assertIn(b"0 de 1 enviados", first.get("/outreaches/1").data)
        self.assertEqual(first.post("/outreaches/1/arquivar", data={"_csrf": csrf(first.get("/carteira"))}).status_code, 302)
        create_pilot(config, self.auth)
        self.assertIn(b"Campanha anterior", first.get("/outreaches?view=archived").data)

    def test_migrates_exclusive_groups_without_touching_old_campaign_recipients(self):
        config = self.app.config
        first = self.enter(self.emails[1])
        token = csrf(first.get("/carteira"))
        first.post("/outreaches/novo", data={
            "_csrf": token, "title": "Campanha anterior", "message_template": "Mensagem fictícia",
        })
        first.post("/outreaches/1/destinatarios/1", data={
            "_csrf": token, "week": current_week().isoformat(), "outreach_type": "ra", "send_status": "sent",
        })
        with closing(sqlite3.connect(config["PILOT_DATABASE"])) as db, db:
            original = db.execute("SELECT * FROM pilot_campaign_recipients").fetchall()
            db.execute("ALTER TABLE pilot_campaigns DROP COLUMN audience")
            db.execute("ALTER TABLE demo_students DROP COLUMN student_group")
            db.execute("ALTER TABLE demo_students DROP COLUMN group_needs_review")
            db.execute("ALTER TABLE demo_students ADD COLUMN is_pc INTEGER NOT NULL DEFAULT 0")
            db.execute("ALTER TABLE demo_students ADD COLUMN is_cd INTEGER NOT NULL DEFAULT 0")
            db.execute("UPDATE demo_students SET is_pc=1, is_cd=1 WHERE id=1")
            db.execute("UPDATE demo_students SET is_cd=1 WHERE id=2")
            db.execute("INSERT INTO demo_students(name, is_pc) VALUES ('Clara fictícia', 1)")
            db.execute("INSERT INTO demo_students(name) VALUES ('Diego fictício')")

        create_pilot(config, self.auth)
        self.assertIn(b"Grupo a revisar", first.get("/alunos/1").data)
        self.assertIn(b"1 de 1 enviados", first.get("/outreaches/1").data)
        with closing(sqlite3.connect(config["PILOT_DATABASE"])) as db:
            self.assertEqual(db.execute(
                "SELECT student_group, group_needs_review FROM demo_students ORDER BY id",
            ).fetchall(), [("", 1), ("cd", 0), ("pc", 0), ("", 0)])
            self.assertEqual(db.execute("SELECT audience FROM pilot_campaigns").fetchall(), [("all",)])
            self.assertEqual(db.execute("SELECT * FROM pilot_campaign_recipients").fetchall(), original)

        first.post("/alunos/1/identificacao", data={"_csrf": token, "assignment_id": 1, "student_group": "pc"})
        create_pilot(config, self.auth)
        student = first.get("/alunos/1").data
        self.assertIn(b'class="pilot-student-badge">PC</span>', student)
        self.assertNotIn(b"Grupo a revisar", student)

    def test_provider_payloads_and_verified_address(self):
        adapter = SupabaseEmailAuth("https://pilot.example.org", "public-key")
        payload = {"user": {"email": self.emails[1], "id": "remote-user"}}
        with patch("ponto_apoio.pilot_auth.urlopen") as request:
            request.return_value.__enter__.return_value.read.side_effect = [
                b"{}", json.dumps(payload).encode(), json.dumps(payload).encode(),
            ]
            adapter.send_code(self.emails[1])
            self.assertEqual(adapter.verify_code(self.emails[1], "123456"), "remote-user")
            self.assertIsNone(adapter.verify_code(self.emails[2], "123456"))
        send, verify, _ = (call.args[0] for call in request.call_args_list)
        self.assertTrue(send.full_url.endswith("/auth/v1/otp"))
        self.assertTrue(verify.full_url.endswith("/auth/v1/verify"))
        self.assertEqual(json.loads(send.data), {"email": self.emails[1], "create_user": True})
        self.assertEqual(json.loads(verify.data), {"email": self.emails[1], "token": "123456", "type": "email"})
