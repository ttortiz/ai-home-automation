"""Cadastro da pessoa: Telegram por código, ficha de dados pelo Telegram e agenda iCal."""

from datetime import date
from zoneinfo import ZoneInfo

import httpx2
import icalendar
import pytest

from app import cadastro as cadastro_mod
from app.agents.voz import CadastroVoz
from app.cadastro import CadastroDomain, Convites, Ficha
from app.channels.telegram import TelegramApi, TelegramChannel
from app.contracts import Context
from app.domains import agenda as agenda_mod
from app.domains.agenda import AgendaIcal, AgendaInvalida, eventos
from app.pessoal import ConfigPessoal
from tests.test_cadastro_voz import FakeVoz
from tests.test_telegram import FakeBot, FakeDb, FakeOrq, update

YAML = """\
# Quem mora na casa. Comentário que precisa sobreviver.
pessoas:
  thiago:
    nome: Thiago
    telegram: 111
    web: thiago  # usuário da página de teste
compartilhado:
  mcp: []
"""

ICS = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//teste//
BEGIN:VEVENT
UID:1
DTSTART:20261209T130000Z
DTEND:20261209T140000Z
SUMMARY:Dentista
LOCATION:Centro
END:VEVENT
BEGIN:VEVENT
UID:2
DTSTART;TZID=America/Sao_Paulo:20261201T080000
DTEND;TZID=America/Sao_Paulo:20261201T083000
RRULE:FREQ=DAILY
SUMMARY:Academia
END:VEVENT
BEGIN:VEVENT
UID:3
DTSTART;VALUE=DATE:20261209
DTEND;VALUE=DATE:20261210
SUMMARY:Aniversário da Ana
END:VEVENT
END:VCALENDAR
""".replace("\n", "\r\n").encode()
URL = "https://calendar.google.com/calendar/ical/x/private-abc/basic.ics"


@pytest.fixture
def arq(tmp_path):
    a = tmp_path / "pessoal.yaml"
    a.write_text(YAML, encoding="utf-8")
    return a


@pytest.fixture
def pessoal(arq):
    return ConfigPessoal(arq)


@pytest.fixture
def agenda_ok(monkeypatch):
    async def baixar(url, timeout=15.0):
        if url != URL:
            raise AgendaInvalida("o endereço respondeu 404")
        return icalendar.Calendar.from_ical(ICS)

    monkeypatch.setattr(cadastro_mod, "baixar", baixar)
    monkeypatch.setattr(agenda_mod, "baixar", baixar)


@pytest.fixture
def bot():
    return FakeBot()


@pytest.fixture
def api(bot):
    return TelegramApi("TOKEN", transport=httpx2.MockTransport(bot.handler))


def test_atualizar_mantem_comentarios_e_cria_pessoa(pessoal, arq):
    pessoal.atualizar("thiago", {"instrucoes": "Gosta de respostas curtas."})
    pessoal.atualizar("maria", {"telegram": 333}, nome="Maria")
    texto = arq.read_text(encoding="utf-8")
    assert "Comentário que precisa sobreviver" in texto and "# usuário da página de teste" in texto
    assert pessoal.pessoa("Thiago").instrucoes == "Gosta de respostas curtas."
    assert pessoal.por_telegram(333).nome == "Maria"
    assert (arq.parent / "pessoal.yaml.bak").exists()


def test_atualizar_recusa_valor_invalido(pessoal, arq):
    with pytest.raises(ValueError):
        pessoal.atualizar("thiago", {"agenda_ical": "http://inseguro"})
    assert arq.read_text(encoding="utf-8") == YAML


def test_eventos_da_agenda_com_repeticao_e_dia_inteiro():
    cal = icalendar.Calendar.from_ical(ICS)
    linhas = eventos(cal, date(2026, 12, 9), 1, ZoneInfo("America/Sao_Paulo"))
    assert linhas == [
        "2026-12-09 (dia inteiro): Aniversário da Ana",
        "2026-12-09 08:00–08:30: Academia",
        "2026-12-09 10:00–11:00: Dentista (Centro)",
    ]


async def test_agenda_ical_vira_tool_da_pessoa(pessoal, agenda_ok):
    pessoal.atualizar("thiago", {"agenda_ical": URL})
    provs = pessoal.providers("Thiago", True)
    agenda = next(p for p in provs if p.name == "agenda")
    assert isinstance(agenda, AgendaIcal)
    r = await agenda.call("agenda__eventos", {"data_inicio": "2026-12-09"}, Context(1, "s", "web"))
    assert "Dentista" in r.text and not r.is_error


async def test_ficha_pede_o_que_falta_grava_e_apaga_o_segredo(pessoal, agenda_ok):
    ficha = Ficha(pessoal, voz_cadastrada=lambda nome: _async(False))
    p = pessoal.pessoa("thiago")
    t = ficha.iniciar(111, p)
    assert "Falta: Sobre você, Agenda (Google Agenda)" in t and "1/2. Sobre você" in t

    r = await ficha.responder(111, "Prefiro respostas curtas e trabalho de casa às segundas.")
    assert r.texto.startswith("Guardei.") and "2/2. Agenda" in r.texto and "calendar.google.com" in r.texto
    r = await ficha.responder(111, "https://exemplo.com/errado.ics")
    assert "Não consegui ler essa agenda" in r.texto and ficha.ativo(111)
    r = await ficha.responder(111, URL)
    assert r.apagar_mensagem is True and "Pronto, terminamos." in r.texto
    assert "cadastrar sua voz" in r.texto
    assert not ficha.ativo(111)
    p = pessoal.pessoa("thiago")
    assert p.instrucoes.startswith("Prefiro") and p.agenda_ical == URL

    # Com tudo preenchido, "atualizar" repassa todos para revisar.
    t = ficha.iniciar(111, p)
    assert "Seus dados estão completos" in t and "Hoje está assim" in t
    r = await ficha.responder(111, "manter")
    r = await ficha.responder(111, "cancelar")
    assert "parei" in r.texto and pessoal.pessoa("thiago").agenda_ical == URL


async def _async(v):
    return v


async def test_pessoa_nova_conecta_o_telegram_pelo_codigo(api, bot, pessoal):
    convites = Convites()
    ficha = Ficha(pessoal)
    dom = CadastroDomain(pessoal, convites, ficha, api, lambda: "@casabot")
    r = await dom.call("cadastro__conectar_telegram", {"nome": "Maria"}, Context(1, "s", "ha"))
    assert "procure @casabot" in r.text
    codigo = "".join(c for c in r.text.split("código ")[1].split(".")[0] if c.isdigit())
    assert len(codigo) == 6 and f"código {' '.join(codigo)}" in r.text  # falado dígito a dígito

    canal = TelegramChannel(api, FakeOrq(), pessoal, FakeDb(), convites=convites, ficha=ficha)
    await canal.tratar(update(333, "000000"))
    assert "Ainda não conheço você" in bot.enviadas()[-1][1]
    await canal.tratar(update(333, codigo))
    assert pessoal.por_telegram(333).nome == "Maria"
    assert "Seu Telegram está conectado" in bot.enviadas()[-1][1] and "1/2. Sobre você" in bot.enviadas()[-1][1]

    # A resposta seguinte vai para a ficha, não para o LLM.
    orq = canal.orquestrador
    await canal.tratar(update(333, "Sou a Maria, gosto de música."))
    assert orq.msgs == [] and pessoal.pessoa("Maria").instrucoes == "Sou a Maria, gosto de música."
    # O código só vale uma vez.
    assert convites.usar(codigo) is None


async def test_atualizar_dados_por_voz_manda_no_telegram(api, bot, pessoal):
    ficha = Ficha(pessoal)
    dom = CadastroDomain(pessoal, Convites(), ficha, api, lambda: "@casabot")
    r = await dom.call("cadastro__atualizar_dados", {"nome": "Thiago"}, Context(1, "s", "ha"))
    assert "Mandei no Telegram de Thiago" in r.text and r.resposta_final is None
    assert bot.enviadas()[0][0] == 111 and ficha.ativo(111)

    # Pelo próprio Telegram, a primeira pergunta já é a resposta.
    r = await dom.call("cadastro__atualizar_dados", {"nome": "Thiago"}, Context(1, "s", "telegram", external_id="111"))
    assert r.resposta_final and "1/2. Sobre você" in r.resposta_final

    r = await dom.call("cadastro__situacao", {"nome": "Thiago"}, Context(1, "s", "ha"))
    assert "Sobre você: falta" in r.text and "Telegram: conectado" in r.text
    r = await dom.call("cadastro__atualizar_dados", {"nome": "Ana"}, Context(1, "s", "ha"))
    assert r.is_error


async def test_comando_dados_no_telegram(api, bot, pessoal):
    canal = TelegramChannel(api, FakeOrq(), pessoal, FakeDb(), convites=Convites(), ficha=Ficha(pessoal))
    await canal.tratar(update(111, "/dados"))
    assert "Vamos completar seus dados, Thiago" in bot.enviadas()[-1][1]


async def test_fim_do_cadastro_de_voz_chama_o_proximo_passo():
    voz = FakeVoz()
    cad = CadastroVoz(voz, frases=["Um.", "Dois.", "Três."])

    async def proximo(nome):
        return f"Agora o Telegram de {nome}."

    cad.ao_terminar = proximo
    cad.iniciar("s", "Maria")
    for clip in ("a", "b"):
        await cad.responder("s", clip)
    passo = await cad.responder("s", "c")
    assert passo.texto.endswith("Agora o Telegram de Maria.")


# --- Agenda do Google com leitura e escrita ---------------------------------------

import json as _json
from urllib.parse import parse_qs, urlparse

import socket
import threading
import time

import uvicorn
from mcp.server.mcpserver import MCPServer
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from app.domains.agenda import GoogleAgendaMcp
from app.domains.mcp import McpUnavailable
from app.google import SCOPE, GoogleAuth, extrair_codigo


def _free_port() -> int:
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        return sk.getsockname()[1]


class FakeGoogle:
    """Token e Calendar API do Google simulados."""

    def __init__(self):
        self.chamadas: list[tuple[str, str, dict]] = []
        self.eventos = {"e1": {"id": "e1", "summary": "Dentista", "start": {"dateTime": "2026-12-09T10:00:00-03:00"}, "end": {"dateTime": "2026-12-09T11:00:00-03:00"}}}

    def handler(self, req: httpx2.Request) -> httpx2.Response:
        corpo = req.content.decode() if req.content else ""
        if req.url.host == "oauth2.googleapis.com":
            dados = {k: v[0] for k, v in parse_qs(corpo).items()}
            self.chamadas.append(("TOKEN", dados["grant_type"], dados))
            if dados["grant_type"] == "authorization_code":
                if dados["code"] != "4/bom" or not dados.get("code_verifier"):
                    return httpx2.Response(400, json={"error": "invalid_grant", "error_description": "Bad Request"})
                return httpx2.Response(200, json={"access_token": "a1", "expires_in": 3599, "refresh_token": "r1"})
            return httpx2.Response(200, json={"access_token": "a2", "expires_in": 3599})
        assert req.headers["Authorization"].startswith("Bearer a")
        self.chamadas.append((req.method, req.url.path, _json.loads(corpo) if corpo else dict(req.url.params)))
        if req.method == "GET":
            return httpx2.Response(200, json={"items": list(self.eventos.values())})
        if req.method == "POST":
            ev = {"id": "e2", **_json.loads(corpo)}
            self.eventos["e2"] = ev
            return httpx2.Response(200, json=ev)
        if req.method == "PATCH":
            eid = req.url.path.rsplit("/", 1)[-1]
            self.eventos[eid].update(_json.loads(corpo))
            return httpx2.Response(200, json=self.eventos[eid])
        if req.method == "DELETE":
            self.eventos.pop(req.url.path.rsplit("/", 1)[-1])
            return httpx2.Response(204)
        return httpx2.Response(404)


def test_extrair_codigo_do_endereco_colado():
    assert extrair_codigo("http://127.0.0.1/?code=4/0AbCd&scope=https://www.googleapis.com/auth/calendar") == "4/0AbCd"
    assert extrair_codigo("127.0.0.1/?code=4/xyz") == "4/xyz"
    assert extrair_codigo("4/0AbCd") == "4/0AbCd"
    assert extrair_codigo("não sei") is None


async def test_ficha_faz_login_no_google_e_agenda_escreve(pessoal):
    fg = FakeGoogle()
    google = GoogleAuth("cid", "segredo", transport=httpx2.MockTransport(fg.handler))
    pessoal.google = google
    ficha = Ficha(pessoal, google=google)
    t = ficha.iniciar(111, pessoal.pessoa("thiago"))
    assert "Falta: Sobre você, Agenda (Google Agenda)" in t
    r = await ficha.responder(111, "pular")
    assert "accounts.google.com" in r.texto and "http://127.0.0.1" in r.texto
    link = r.texto.split("\n1. Abra este link e entre com a sua conta Google:\n")[1].split("\n")[0]
    q = parse_qs(urlparse(link).query)
    assert q["scope"] == [SCOPE] and "auth/calendar.events" in SCOPE and q["access_type"] == ["offline"]

    r = await ficha.responder(111, "http://127.0.0.1/?code=4/ruim")
    assert "O Google não aceitou" in r.texto and "accounts.google.com" in r.texto and ficha.ativo(111)
    r = await ficha.responder(111, "http://127.0.0.1/?code=4/bom&scope=x")
    assert r.apagar_mensagem and "Pronto, terminamos." in r.texto
    assert pessoal.pessoa("thiago").google_token == "r1"

    # A pessoa passa a ter a agenda do Google, pelo MCP, com o token dela.
    agenda = next(p for p in pessoal.providers("Thiago", True) if p.name == "agenda")
    assert isinstance(agenda, GoogleAgendaMcp)
    assert agenda.mcp_url == "https://calendarmcp.googleapis.com/mcp/v1"


@pytest.fixture(scope="module")
def agenda_mcp_url():
    """Servidor MCP local que imita o do Google: exige Bearer e usa ponto no nome."""
    server = MCPServer("calendar-fake")

    @server.tool(name="calendar.create_event", description="Cria evento")
    def create_event(summary: str, start: str, end: str) -> str:
        return f"criado {summary} {start}-{end}"

    app = server.streamable_http_app(streamable_http_path="/mcp/v1")

    async def bearer(request, call_next):
        if request.headers.get("authorization") != "Bearer a2":
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)

    app.add_middleware(BaseHTTPMiddleware, dispatch=bearer)
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=srv.run, daemon=True).start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/mcp/v1"
    srv.should_exit = True


async def test_agenda_mcp_usa_o_token_da_pessoa(agenda_mcp_url):
    fg = FakeGoogle()
    google = GoogleAuth("cid", "segredo", transport=httpx2.MockTransport(fg.handler))
    async with GoogleAgendaMcp(google, "r1", "Thiago", agenda_mcp_url) as agenda:
        tools = await agenda.list_tools()
        assert [t.name for t in tools] == ["agenda__calendar_create_event"]
        r = await agenda.call(
            "agenda__calendar_create_event", {"summary": "Mercado", "start": "18h", "end": "19h"}, Context(1, "s", "ha")
        )
    assert r.text == "criado Mercado 18h-19h" and not r.is_error
    assert ("TOKEN", "refresh_token") in [(c[0], c[1]) for c in fg.chamadas]


async def test_login_do_google_revogado_vira_dominio_indisponivel():
    def recusa(req):
        return httpx2.Response(400, json={"error": "invalid_grant", "error_description": "Token has been expired or revoked."})

    google = GoogleAuth("cid", "segredo", transport=httpx2.MockTransport(recusa))
    with pytest.raises(McpUnavailable, match="atualizar meus dados"):
        async with GoogleAgendaMcp(google, "r-velho", "Thiago", "http://127.0.0.1:9/mcp"):
            pass
