"""Códigos de acesso por e-mail via Supabase Auth."""

import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class AuthUnavailable(Exception):
    """O provedor não conseguiu completar a operação."""


class SupabaseEmailAuth:
    def __init__(self, project_url, publishable_key):
        self.url = project_url.rstrip("/") + "/auth/v1"
        self.key = publishable_key

    def _post(self, endpoint, payload):
        request = Request(
            self.url + endpoint,
            data=json.dumps(payload).encode(),
            headers={"apikey": self.key, "Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=8) as response:
            return json.load(response)

    def send_code(self, email):
        try:
            self._post("/otp", {"email": email, "create_user": True})
        except (URLError, TimeoutError, ValueError) as exc:
            raise AuthUnavailable from exc

    def verify_code(self, email, code):
        try:
            result = self._post("/verify", {"email": email, "token": code, "type": "email"})
        except HTTPError as exc:
            if exc.code in (400, 401, 403, 422, 429):
                return None
            raise AuthUnavailable from exc
        except (URLError, TimeoutError, ValueError) as exc:
            raise AuthUnavailable from exc

        user = result.get("user") or {}
        if (user.get("email") or "").casefold() == email:
            return user.get("id")
        return None
