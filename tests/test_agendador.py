"""Lembretes, alarmes e ações agendadas, com relógio falso (sem esperar de verdade)."""

import asyncio
import json
import os
from datetime import date, datetime, timedelta, timezone

import httpx2
import pytest
from sqlalchemy import select, text

from app.agendador import Agendador, AnuncioCasa, Entrega, LembretesDomain, proxima_repeticao
from app.contracts import Context, LLMResponse, ToolCall
from app.db import Agendamento, Database
from app.orchestrator import Orchestrator
from tests.test_orchestrator import CONFIG, FakeCasa, ScriptedLLM, text_turn

# Quarta-feira, 09/12/2026, 10:00 em São Paulo.
INICIO = datetime(2026, 12, 9, 13, 0, tzinfo=timezone.utc)


class Relogio:
    def __init__(self):
        self.t = INICIO

    def __call__(self):
        return self.t

    def passar(self, **kw):
        self.t += timedelta(**kw)


class FakeCasaAnuncio:
    def __init__(self, falha=False):
        self.falas: list[str] = []
        self.falha = falha

    async def anunciar(self, texto, alarme=False):
        if self.falha:
            raise RuntimeError("HA fora")
        self.falas.append(texto)
        return ["assist_satellite.box"]


class Cenario:
    def __init__(self, db, casa=None, com_telegram=("Leila",)):
        self.relogio = Relogio()
        self.telegram: list[tuple[str, str]] = []
        self.executadas: list[tuple[int, str | None, str]] = []
        self.casa = casa or FakeCasaAnuncio()

        async def enviar(pessoa, texto):
            self.telegram.append((pessoa, texto))

        async def executar(user_id, pessoa, instrucao):
            self.executadas.append((user_id, pessoa, instrucao))
            return "Liguei o ar do quarto."

        self.ag = Agendador(
            db, "America/Sao_Paulo",
            Entrega(telegram=enviar, tem_telegram=lambda p: p in com_telegram, casa=self.casa),
            executar=executar, atraso_max_min=30, agora=self.relogio,
        )
        self.dominio = LembretesDomain(self.ag)

    async def chamar(self, tool, canal="telegram", pessoa="Leila", **args):
        ctx = Context(user_id=1, session_id="s", channel=canal, pessoa=pessoa)
        return await self.dominio.call(f"lembretes__{tool}", args, ctx)

    async def rodar_ate(self, **kw):
        """Avança o relógio e dá as voltas do laço que a hora pede."""
        self.relogio.passar(**kw)
        for _ in range(5):
            if self.ag._recarregar:
                await self.ag.ler_proximo()
            if not (self.ag._proximo and self.ag._proximo <= self.relogio()):
                return
            await asyncio.wait_for(self.ag.passo(), 1)
            await self.ag.aguardar_execucoes()


@pytest.fixture
async def db(tmp_path):
    # TEST_POSTGRES_URL (ex.: postgresql+asyncpg://nucleo@/nucleo?host=/tmp/pg&port=5433) roda
    # estes testes num Postgres de verdade, apagando as tabelas dele.
    url = os.environ.get("TEST_POSTGRES_URL") or f"sqlite+aiosqlite:///{tmp_path}/test.db"
    database = Database(url)
    if url.startswith("postgresql"):
        from app.db import Base

        async with database.engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
    await database.create_all()
    await database.seed_users(CONFIG["usuarios"])
    yield database
    await database.dispose()


async def test_lembrete_daqui_a_10_minutos_chega_no_telegram(db):
    c = Cenario(db)
    r = await c.chamar("agendar", tipo="lembrete", texto="Tirar a roupa da máquina", em_minutos=10)
    assert not r.is_error
    assert "hoje às 10:10" in r.text and "#1" in r.text

    await c.rodar_ate(minutes=9)
    assert c.telegram == []
    await c.rodar_ate(minutes=1)
    assert c.telegram == [("Leila", "⏰ Tirar a roupa da máquina")]

    async with db.sessionmaker() as s:
        a = await s.get(Agendamento, 1)
        assert a.status == "feito"


async def test_pedido_pela_voz_avisa_nos_alto_falantes(db):
    c = Cenario(db)
    await c.chamar("agendar", canal="ha", tipo="lembrete", texto="Hora do remédio", em_minutos=5)
    await c.rodar_ate(minutes=5)
    assert c.casa.falas == ["Hora do remédio"]
    assert c.telegram == []


async def test_alto_falante_falhou_vai_para_o_celular(db):
    c = Cenario(db, casa=FakeCasaAnuncio(falha=True))
    await c.chamar("agendar", tipo="lembrete", texto="Alarme", em_minutos=1, onde="casa")
    await c.rodar_ate(minutes=1)
    assert c.telegram == [("Leila", "⏰ Alarme")]


async def test_acao_da_casa_e_executada_na_hora_e_avisa(db):
    c = Cenario(db)
    r = await c.chamar("agendar", tipo="acao", texto="Ligue o ar-condicionado do quarto", em_minutos=10)
    assert not r.is_error
    await c.rodar_ate(minutes=10)
    assert c.executadas == [(1, "Leila", "Ligue o ar-condicionado do quarto")]
    assert c.telegram == [("Leila", "Ação agendada (Ligue o ar-condicionado do quarto): Liguei o ar do quarto.")]


async def test_acao_muito_atrasada_nao_e_executada(db):
    c = Cenario(db)
    await c.chamar("agendar", tipo="acao", texto="Ligue o ar", em_minutos=10)
    # O orquestrador ficou fora por 2 horas.
    await c.rodar_ate(hours=2)
    assert c.executadas == []
    assert "Não fiz a ação agendada para hoje às 10:10" in c.telegram[0][1]
    async with db.sessionmaker() as s:
        assert (await s.get(Agendamento, 1)).status == "perdido"


async def test_alarme_todo_dia_util_continua_pendente(db):
    c = Cenario(db)
    r = await c.chamar(
        "agendar", tipo="lembrete", texto="Bom dia!", data_hora="2026-12-10T07:00", onde="casa",
        repetir=["seg", "ter", "qua", "qui", "sex"],
    )
    assert "amanhã às 07:00" in r.text and "seg, ter, qua, qui, sex" in r.text
    await c.rodar_ate(hours=21)  # quinta 07:00
    assert c.casa.falas == ["Bom dia!"]
    async with db.sessionmaker() as s:
        a = await s.get(Agendamento, 1)
        assert a.status == "pendente"
        # Próxima: sexta 07:00 em São Paulo = 10:00 UTC.
        assert a.quando.replace(tzinfo=timezone.utc) == datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)


def test_repeticao_pula_o_fim_de_semana():
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("America/Sao_Paulo")
    sexta = datetime(2026, 12, 11, 7, 0, tzinfo=tz)
    proxima = proxima_repeticao(sexta, sexta, [0, 1, 2, 3, 4], tz)
    assert proxima.astimezone(tz) == datetime(2026, 12, 14, 7, 0, tzinfo=tz)


async def test_listar_e_cancelar(db):
    c = Cenario(db)
    await c.chamar("agendar", tipo="lembrete", texto="A", em_minutos=10)
    await c.chamar("agendar", tipo="lembrete", texto="B", em_minutos=20, pessoa="Thiago")
    r = await c.chamar("listar")
    assert "#1" in r.text and "#2" not in r.text  # cada um vê os seus

    r = await c.chamar("cancelar", ids=[2])
    assert r.is_error  # não é da Leila
    r = await c.chamar("cancelar", ids=[1])
    assert r.text == "Cancelado: #1."
    await c.rodar_ate(minutes=15)
    assert c.telegram == []
    assert "Nada agendado" in (await c.chamar("listar")).text


async def test_horario_que_ja_passou_e_erro(db):
    c = Cenario(db)
    r = await c.chamar("agendar", tipo="lembrete", texto="X", data_hora="2026-12-09T09:00")
    assert r.is_error and "já passou" in r.text and "10:00" in r.text
    r = await c.chamar("agendar", tipo="lembrete", texto="X")
    assert r.is_error


async def test_laco_dorme_sem_ir_ao_banco_e_acorda_quando_alguem_agenda(db):
    c = Cenario(db)
    await c.ag.ler_proximo()  # nenhum pendente: o laço dorme sem prazo.
    assert c.ag._proximo is None and not c.ag._recarregar
    espera = asyncio.create_task(c.ag.passo())
    await asyncio.sleep(0.05)
    assert not espera.done()
    await c.chamar("agendar", tipo="lembrete", texto="X", em_minutos=10)
    await asyncio.wait_for(espera, 1)
    # Soube do novo sem consultar o banco.
    assert c.ag._proximo == INICIO + timedelta(minutes=10) and not c.ag._recarregar


async def test_reinicio_no_meio_da_execucao_nao_repete(db):
    c = Cenario(db)
    await c.chamar("agendar", tipo="acao", texto="Ligue o ar", em_minutos=1)
    async with db.sessionmaker() as s:
        a = await s.get(Agendamento, 1)
        a.status = "executando"
        await s.commit()
    await c.ag.iniciar()
    async with db.sessionmaker() as s:
        assert (await s.get(Agendamento, 1)).status == "falhou"


async def test_consulta_dos_pendentes_usa_o_indice_parcial(db):
    if db.engine.dialect.name != "sqlite":
        pytest.skip("EXPLAIN do SQLite")
    async with db.engine.connect() as conn:
        plano = (
            await conn.execute(
                text("EXPLAIN QUERY PLAN SELECT min(quando) FROM agendamentos WHERE status = 'pendente'")
            )
        ).all()
    assert "ix_agendamentos_pendentes" in " ".join(str(r) for r in plano)


async def test_anuncio_no_home_assistant():
    pedidos = []

    def handler(req: httpx2.Request) -> httpx2.Response:
        pedidos.append((req.method, req.url.path, json.loads(req.content or b"null")))
        if req.url.path == "/api/states":
            return httpx2.Response(200, json=[{"entity_id": "assist_satellite.box"}, {"entity_id": "light.sala"}])
        return httpx2.Response(200, json=[])

    casa = AnuncioCasa("http://ha:8123", "tok", transport=httpx2.MockTransport(handler))
    assert await casa.anunciar("Oi") == ["assist_satellite.box"]
    assert pedidos[-1] == ("POST", "/api/services/assist_satellite/announce", {"entity_id": ["assist_satellite.box"], "message": "Oi"})


async def test_orquestrador_executa_acao_agendada_sem_o_dominio_de_lembretes(db):
    casa = FakeCasa()
    lembretes = LembretesDomain(Cenario(db).ag)
    call = ToolCall(id="t1", name="casa__HassTurnOff", arguments={"area": "sala"})
    turno = LLMResponse(
        content=[{"type": "tool_use", "id": "t1", "name": call.name, "input": call.arguments}],
        stop_reason="tool_use", text="", tool_calls=[call], model="fake",
    )
    llm = ScriptedLLM([turno, text_turn("Apaguei a luz da sala.")])
    config = {**CONFIG, "canais": {"agendador": {"instrucoes": "Ação agendada: execute sem perguntar."}}}
    orq = Orchestrator(db, llm, lambda: [casa, lembretes], config, today=lambda: date(2026, 12, 9))

    resposta = await orq.executar_agendado(1, "Thiago", "Apague a luz da sala")

    assert resposta == "Apaguei a luz da sala."
    assert casa.calls == [("casa__HassTurnOff", {"area": "sala"})]
    visto = llm.seen[0]
    assert [t.name for t in visto["tools"]] == ["casa__HassTurnOff"]
    assert "execute sem perguntar" in visto["system"]
    assert visto["messages"][0]["content"][0]["text"] == "[Ação agendada por Thiago] Apague a luz da sala"


@pytest.mark.parametrize("fala", ["ok nabu, 10 minutos", "Okay Nabu, 6h30 da tarde", "meia hora", "às 7 da manhã"])
def test_so_um_tempo_nao_e_frase_cortada(fala):
    # "Nabu, 10 minutos" é um timer: vai para o LLM, sem "Pode continuar?".
    from app.turns import is_cut_off

    assert not is_cut_off(fala)


def test_regra_do_timer_esta_nas_instrucoes():
    assert "Regra do timer" in LembretesDomain.instructions


async def test_acao_pedida_pela_voz_responde_no_alto_falante(db):
    c = Cenario(db)
    await c.chamar("agendar", canal="ha", tipo="acao", texto="Ligue o ar do quarto", em_minutos=10)
    await c.rodar_ate(minutes=10)
    assert c.casa.falas == ["Liguei o ar do quarto."]
    assert c.telegram == []


async def test_pela_voz_pedindo_no_telegram(db):
    c = Cenario(db)
    await c.chamar("agendar", canal="ha", tipo="lembrete", texto="Ver a planta", em_minutos=1, onde="telegram")
    await c.rodar_ate(minutes=1)
    assert c.telegram == [("Leila", "⏰ Ver a planta")] and c.casa.falas == []


def test_instrucoes_mandam_omitir_o_canal():
    assert "mesmo canal do pedido" in LembretesDomain.instructions
    assert "onde=casa" not in LembretesDomain.instructions


async def test_timer_em_casa_fala_toca_o_alarme_e_fala_de_novo():
    pedidos = []

    def handler(req: httpx2.Request) -> httpx2.Response:
        pedidos.append(json.loads(req.content or b"null"))
        return httpx2.Response(200, json=[])

    casa = AnuncioCasa(
        "http://ha:8123", "tok", ["assist_satellite.box"], transport=httpx2.MockTransport(handler),
        som_alarme=lambda: "http://mac:8000/sons/alarme.wav",
    )
    await casa.anunciar("O timer de 2 minutos acabou.", alarme=True)
    assert [p.get("message") or p.get("media_id") for p in pedidos] == [
        "O timer de 2 minutos acabou.", "http://mac:8000/sons/alarme.wav", "O timer de 2 minutos acabou.",
    ]


async def test_tipo_alarme_vai_com_toque(db):
    class Casa(FakeCasaAnuncio):
        async def anunciar(self, texto, alarme=False):
            self.falas.append((texto, alarme))

    c = Cenario(db, casa=Casa())
    r = await c.chamar("agendar", canal="ha", tipo="alarme", texto="O timer de 2 minutos acabou.", em_minutos=2)
    assert "alarme" in r.text
    await c.rodar_ate(minutes=2)
    assert c.casa.falas == [("O timer de 2 minutos acabou.", True)]


def test_som_do_alarme_e_um_wav():
    from app.som import alarme_wav

    assert alarme_wav()[:4] == b"RIFF" and len(alarme_wav()) > 50_000


def test_endpoint_do_som(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import main

    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/t.db")
    main.get_settings.cache_clear()
    with TestClient(main.app) as cli:
        r = cli.get("/sons/alarme.wav")
    main.get_settings.cache_clear()
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
