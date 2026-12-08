"""Canal Telegram e notificações, com a Bot API simulada (sem internet)."""

import json
from datetime import date

import httpx2
import pytest
from fastapi.testclient import TestClient

from app import main
from app.channels.telegram import NotificarDomain, Notificador, TelegramApi, TelegramChannel, partes
from app.contracts import Context, InboundMessage, Reply
from app.orchestrator import Orchestrator
from app.pessoal import ConfigPessoal
from app.settings import get_settings
from tests.test_orchestrator import CONFIG, FakeCasa, ScriptedLLM, db, text_turn  # noqa: F401

YAML = """
pessoas:
  thiago:
    nome: Thiago
    telegram: 111
  leila:
    nome: Leila
    telegram: "222"
  ana:
    nome: Ana
"""


class FakeBot:
    """Bot API falsa: guarda as chamadas e responde ok."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        metodo = request.url.path.rsplit("/", 1)[-1]
        self.calls.append((metodo, json.loads(request.content or b"{}")))
        return httpx2.Response(200, json={"ok": True, "result": True})

    def enviadas(self) -> list[tuple[int, str]]:
        return [(p["chat_id"], p["text"]) for m, p in self.calls if m == "sendMessage"]


@pytest.fixture
def pessoal(tmp_path):
    arq = tmp_path / "pessoal.yaml"
    arq.write_text(YAML, encoding="utf-8")
    return ConfigPessoal(arq)


@pytest.fixture
def bot():
    return FakeBot()


@pytest.fixture
def api(bot):
    return TelegramApi("TOKEN", transport=httpx2.MockTransport(bot.handler))


def update(user_id: int, text: str | None = "oi", chat_type: str = "private") -> dict:
    msg = {"chat": {"id": user_id, "type": chat_type}, "from": {"id": user_id}}
    if text is not None:
        msg["text"] = text
    return {"update_id": 1, "message": msg}


class FakeOrq:
    def __init__(self):
        self.msgs: list[InboundMessage] = []

    async def handle(self, msg, on_text=None):
        self.msgs.append(msg)
        return Reply(session_id=f"s{len(self.msgs)}", text="Resposta.")


class FakeDb:
    def __init__(self):
        self.seeded = []

    async def seed_users(self, users):
        self.seeded.extend(users)


def test_pessoal_le_o_id_do_telegram(pessoal):
    assert pessoal.por_telegram(222).nome == "Leila"
    assert pessoal.por_telegram(999) is None
    assert [p.nome for p in pessoal.com_telegram()] == ["Thiago", "Leila"]


def test_partes_quebra_mensagens_longas():
    texto = ("linha " * 300 + "\n") * 5
    out = partes(texto, 4096)
    assert len(out) > 1 and all(len(p) <= 4096 for p in out)
    assert "".join(out).replace(" ", "").replace("\n", "") == texto.replace(" ", "").replace("\n", "")


async def test_desconhecido_recebe_o_proprio_id(api, bot, pessoal):
    orq = FakeOrq()
    await TelegramChannel(api, orq, pessoal, FakeDb()).tratar(update(999))
    assert orq.msgs == []
    assert "999" in bot.enviadas()[0][1]


async def test_grupos_sao_ignorados(api, bot, pessoal):
    orq = FakeOrq()
    await TelegramChannel(api, orq, pessoal, FakeDb()).tratar(update(111, chat_type="group"))
    assert orq.msgs == [] and bot.calls == []


async def test_conversa_continua_e_nova_recomeca(api, bot, pessoal):
    orq, fdb = FakeOrq(), FakeDb()
    canal = TelegramChannel(api, orq, pessoal, fdb)
    await canal.tratar(update(222, "apaga a luz da sala"))
    await canal.tratar(update(222, "e a da cozinha?"))
    await canal.tratar(update(222, "/nova"))
    await canal.tratar(update(222, "oi"))

    assert [(m.channel, m.external_user_id) for m in orq.msgs] == [("telegram", "222")] * 3
    assert [m.session_id for m in orq.msgs] == [None, "s1", None]
    assert bot.enviadas() == [(222, "Resposta."), (222, "Resposta."), (222, "Oi, Leila! Pode falar."), (222, "Resposta.")]


async def test_mensagem_sem_texto(api, bot, pessoal):
    orq = FakeOrq()
    await TelegramChannel(api, orq, pessoal, FakeDb()).tratar(update(111, text=None))
    assert orq.msgs == [] and "texto" in bot.enviadas()[0][1]


async def test_orquestrador_real_sabe_quem_e_e_nao_pede_para_continuar(api, bot, pessoal, db):
    """Ponta a ponta: a identidade do Telegram nasce do pessoal.yaml e vira a Leila,
    com as instruções do canal e sem o atalho de frase cortada da voz."""
    config = {**CONFIG, "canais": {"telegram": {"frase_cortada": False, "instrucoes": "Conversa por texto no Telegram."}}}
    llm = ScriptedLLM([text_turn("Claro.")])
    orq = Orchestrator(db, llm, lambda: [FakeCasa()], config, today=lambda: date(2026, 12, 8), pessoal=pessoal)
    await TelegramChannel(api, orq, pessoal, db).tratar(update(222, "liga a luz do"))
    assert "Quem está pedindo é Leila" in llm.seen[0]["system"]
    assert "Conversa por texto no Telegram." in llm.seen[0]["system"]
    assert bot.enviadas() == [(222, "Claro.")]


async def test_notificador_e_tool(api, bot, pessoal):
    n = Notificador(api, pessoal)
    assert await n.enviar("leila", "Jantar pronto") == ["Leila"]
    assert await n.enviar("Todos", "Oi") == ["Thiago", "Leila"]
    with pytest.raises(LookupError, match="Thiago, Leila"):
        await n.enviar("Ana", "x")  # sem Telegram

    tool = NotificarDomain(n)
    ctx = Context(user_id=1, session_id="s", channel="ha")
    r = await tool.call("notificar__enviar_mensagem", {"pessoa": "Thiago", "texto": "A Leila pediu pão."}, ctx)
    assert not r.is_error and "Thiago" in r.text
    r = await tool.call("notificar__enviar_mensagem", {"pessoa": "Maria", "texto": "x"}, ctx)
    assert r.is_error
    assert bot.enviadas() == [(222, "Jantar pronto"), (111, "Oi"), (222, "Oi"), (111, "A Leila pediu pão.")]


async def test_sem_telegram_configurado(pessoal):
    n = Notificador(None, pessoal)
    assert n.destinos() == []
    with pytest.raises(LookupError, match="TELEGRAM_BOT_TOKEN"):
        await n.enviar("Leila", "x")


def test_endpoint_de_notificacao(tmp_path, monkeypatch, api, bot, pessoal):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/api.db")
    monkeypatch.setenv("API_TOKEN", "segredo-de-teste")
    monkeypatch.setenv("HA_URL", "http://127.0.0.1:9")
    get_settings.cache_clear()
    with TestClient(main.app) as c:
        h = {"X-API-Key": "segredo-de-teste"}
        assert c.post("/v1/notificacoes", json={"pessoa": "Leila", "texto": "x"}).status_code == 401
        # Sem token do bot: o endpoint existe, mas diz que não há Telegram.
        assert c.post("/v1/notificacoes", headers=h, json={"pessoa": "Leila", "texto": "x"}).status_code == 404
        main.app.state.notificador = Notificador(api, pessoal)
        r = c.post("/v1/notificacoes", headers=h, json={"pessoa": "Leila", "texto": "A máquina de lavar terminou."})
        assert r.status_code == 200 and r.json() == {"enviada_para": ["Leila"]}
    get_settings.cache_clear()
    assert bot.enviadas() == [(222, "A máquina de lavar terminou.")]


async def test_conversa_continua_depois_de_reiniciar(tmp_path, api, bot, pessoal):
    # O orquestrador reiniciou (deploy): a conversa recente vem do banco, a antiga não.
    from datetime import datetime, timedelta, timezone

    from app.db import ChatSession, Database, Message

    db = Database(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    await db.create_all()
    await db.seed_users([{"name": "Leila", "identities": [{"channel": "telegram", "external_id": "222"}]}])
    async with db.sessionmaker() as s:
        uid = 1
        antiga = datetime.now(timezone.utc) - timedelta(hours=2)
        s.add_all([ChatSession(id="velha", user_id=uid, channel="telegram"), ChatSession(id="recente", user_id=uid, channel="telegram")])
        s.add_all([
            Message(session_id="velha", role="user", content=[], created_at=antiga),
            Message(session_id="recente", role="user", content=[], created_at=datetime.now(timezone.utc)),
        ])
        await s.commit()

    orq = FakeOrq()
    canal = TelegramChannel(api, orq, pessoal, db, sessao_min=30)
    await canal.tratar(update(222, "tenta de novo"))
    await canal.tratar(update(222, "/nova"))
    await canal.tratar(update(222, "oi"))
    assert [m.session_id for m in orq.msgs] == ["recente", None]

    canal = TelegramChannel(api, FakeOrq(), pessoal, db, sessao_min=0)
    assert await canal._sessao_do_banco(222) is None
    await db.dispose()
