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
