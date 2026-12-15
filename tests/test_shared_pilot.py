import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ponto_apoio.pilot import create_pilot
from ponto_apoio.pilot_auth import SupabaseEmailAuth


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
        self.assertEqual(response.location, "/")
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

    def test_transfer_preserves_read_only_history_and_separates_mentor_views(self):
        supervisor, mentor_one, mentor_two = (self.enter(email) for email in self.emails)
        self.assertIn(b"Ana Exemplo", mentor_one.get("/").data)
        self.assertNotIn(b"Bruno Exemplo", mentor_one.get("/").data)
        self.assertEqual(mentor_one.get("/alunos/2").status_code, 404)
        self.assertEqual(mentor_two.get("/alunos/1").status_code, 404)
        endpoint = "/alunos/1/transferir"
        self.assertEqual(mentor_one.post(endpoint, data={
            "_csrf": csrf(mentor_one.get("/alunos/1")), "mentor": 3,
        }).status_code, 403)
        self.assertEqual(supervisor.post(endpoint, data={
            "_csrf": csrf(supervisor.get("/alunos/1")), "mentor": 3,
        }).status_code, 302)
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

    def test_supervisor_invites_and_revokes_mentor(self):
        supervisor, mentor = (self.enter(email) for email in self.emails[:2])
        self.assertEqual(mentor.post("/convites", data={"_csrf": csrf(mentor.get("/"))}).status_code, 403)
        new_email = "mentor3@example.org"
        response = supervisor.post("/convites", data={
            "_csrf": csrf(supervisor.get("/")), "email": new_email, "name": "Mentor 3",
        })
        self.assertEqual(response.status_code, 302)
        new_mentor = self.enter(new_email)
        self.assertIn(b"Nenhum aluno atrib", new_mentor.get("/").data)

        response = supervisor.post("/mentores/2/desativar", data={"_csrf": csrf(supervisor.get("/"))})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(mentor.get("/alunos/1").location, "/entrar")
        self.request_code(mentor, self.emails[1])
        self.assertNotIn(self.emails[1], self.auth.pending)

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
