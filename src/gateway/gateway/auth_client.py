import requests

TIMEOUT = 5


class AuthUnavailable(Exception):
    pass


class AuthClient:
    """Cliente HTTP del servicio auth. Devuelve (status, json) para reenviar tal cual."""

    def __init__(self, address: str):
        self.base = f"http://{address}"

    def _post(self, path: str, **kwargs) -> tuple[int, dict]:
        try:
            resp = requests.post(f"{self.base}{path}", timeout=TIMEOUT, **kwargs)
        except requests.RequestException as err:
            raise AuthUnavailable(str(err)) from err
        try:
            body = resp.json()
        except ValueError:
            body = {"error": resp.text}
        return resp.status_code, body

    def register(self, email: str, password: str) -> tuple[int, dict]:
        return self._post("/register", json={"email": email, "password": password})

    def login(self, email: str, password: str) -> tuple[int, dict]:
        # Basic auth en UTF-8: con str, requests codifica en latin-1 y una "ñ" o un "€"
        # llegan dañados al servicio auth (401) o revientan aquí mismo (500).
        return self._post("/login", auth=(email.encode("utf-8"), password.encode("utf-8")))

    def validate(self, token: str) -> dict | None:
        status, body = self._post("/validate", headers={"Authorization": f"Bearer {token}"})
        # Un 5xx (auth caido detras de un proxy, error interno) no dice nada del token: como
        # 401 la UI cerraba la sesion de todos los usuarios; como 503 reintentan luego.
        if status >= 500:
            raise AuthUnavailable(f"auth respondio {status}")
        return body if status == 200 else None
