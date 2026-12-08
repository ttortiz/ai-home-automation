"""Login do Google por pessoa, para a agenda com leitura e escrita (pelo MCP do Google).

O Google não aceita o fluxo de "digite este código na TV" para a Agenda, e o Mac mini
não tem endereço público para receber o retorno do login. Então o assistente usa o
fluxo de aplicativo instalado (cliente OAuth do tipo "App para computador"): a pessoa
abre o link no celular, entra e permite; o Google a manda para http://127.0.0.1, que
não abre (é normal), e ela copia esse endereço e cola no Telegram. O código que vem
nele é trocado por um token de longa duração, gravado no pessoal.yaml.
"""

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, urlencode, urlparse

import httpx2

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
# Os que o servidor MCP do Google Calendar pede (developers.google.com/workspace/calendar/api/guides/configure-mcp-server).
SCOPE = " ".join(
    [
        "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
        "https://www.googleapis.com/auth/calendar.events.freebusy",
        "https://www.googleapis.com/auth/calendar.events.readonly",
        "https://www.googleapis.com/auth/calendar.events",
    ]
)
REDIRECT = "http://127.0.0.1"


class GoogleErro(Exception):
    pass


@dataclass
class Pedido:
    """Um login em andamento: o link e o segredo PKCE para trocar o código."""

    url: str
    verifier: str


def extrair_codigo(texto: str) -> str | None:
    """Aceita o endereço inteiro colado (http://127.0.0.1/?code=...&scope=...) ou só o código."""
    t = texto.strip()
    if "code=" in t:
        q = parse_qs(urlparse(t if "://" in t else "http://x/?" + t.split("?", 1)[-1]).query)
        return (q.get("code") or [None])[0]
    if t.startswith("4/") and " " not in t:
        return t
    return None


class GoogleAuth:
    def __init__(self, client_id: str, client_secret: str, transport: httpx2.AsyncBaseTransport | None = None) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.transport = transport
        self._acessos: dict[str, tuple[str, float]] = {}

    def pedido(self) -> Pedido:
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        params = {
            "client_id": self.client_id,
            "redirect_uri": REDIRECT,
            "response_type": "code",
            "scope": SCOPE,
            "access_type": "offline",
            "prompt": "consent",  # garante o refresh_token mesmo se a pessoa já tiver permitido antes
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        return Pedido(f"{AUTH_URL}?{urlencode(params)}", verifier)

    async def _token(self, dados: dict) -> dict:
        async with httpx2.AsyncClient(timeout=15, transport=self.transport) as c:
            r = await c.post(TOKEN_URL, data={"client_id": self.client_id, "client_secret": self.client_secret, **dados})
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code != 200:
            raise GoogleErro(body.get("error_description") or body.get("error") or f"HTTP {r.status_code}")
        return body

    async def trocar(self, codigo: str, verifier: str) -> str:
        """Troca o código do login pelo refresh_token (o que fica guardado)."""
        body = await self._token(
            {"code": codigo, "code_verifier": verifier, "grant_type": "authorization_code", "redirect_uri": REDIRECT}
        )
        if not body.get("refresh_token"):
            raise GoogleErro("o Google não devolveu um token de longa duração")
        if body.get("access_token"):
            self._acessos[body["refresh_token"]] = (body["access_token"], time.monotonic() + int(body.get("expires_in", 3600)) - 60)
        return body["refresh_token"]

    async def acesso(self, refresh_token: str) -> str:
        hit = self._acessos.get(refresh_token)
        if hit and hit[1] > time.monotonic():
            return hit[0]
        body = await self._token({"refresh_token": refresh_token, "grant_type": "refresh_token"})
        self._acessos[refresh_token] = (body["access_token"], time.monotonic() + int(body.get("expires_in", 3600)) - 60)
        return body["access_token"]
