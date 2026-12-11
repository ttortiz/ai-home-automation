"""Testes do fluxo completo com LLM e domínio falsos (sem API, sem casa)."""

from datetime import date
from typing import Any

import pytest
from sqlalchemy import func, select

from app.contracts import Context, InboundMessage, LLMResponse, ToolCall, ToolResult, ToolSpec
from app.db import Action, Database, Message
from app.llm.anthropic_client import AnthropicLLM, LLMError, _echoable
from app.orchestrator import Orchestrator, UnknownIdentity

CONFIG = {
    "system": "Você é o assistente da casa.",
    "usuarios": [{"name": "Thiago", "identities": [{"channel": "web", "external_id": "thiago"}]}],
    "precos_usd_por_milhao": {"fake": {"input": 4.0, "output": 20.0}},
}


class FakeCasa:
    name = "casa"
    instructions = "Domínio casa de teste."

    def __init__(self, fail: bool = False):
        self.fail = fail
        self.calls: list[tuple[str, dict]] = []

    async def __aenter__(self):
        if self.fail:
            raise RuntimeError("HA fora do ar")
        return self

    async def __aexit__(self, *exc):
        return None

    async def list_tools(self):
        return [ToolSpec(name="casa__HassTurnOff", description="Desliga", input_schema={"type": "object"})]

    async def call(self, name: str, args: dict[str, Any], ctx: Context) -> ToolResult:
        self.calls.append((name, args))
        return ToolResult(text="Luz da sala desligada.")

    async def extra_context(self):
        return ""


class ScriptedLLM:
    """Devolve respostas pré-definidas e guarda o que recebeu."""

    def __init__(self, responses: list[LLMResponse | Exception]):
        self.responses = list(responses)
        self.seen: list[dict] = []

    async def complete(self, system, messages, tools):
        self.seen.append({"system": system, "messages": [dict(m) for m in messages], "tools": tools})
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    tool_results_message = AnthropicLLM.tool_results_message


def tool_turn(call_id="t1"):
    return LLMResponse(
        content=[
            {"type": "thinking", "thinking": "", "signature": "sig"},
            {"type": "tool_use", "id": call_id, "name": "casa__HassTurnOff", "input": {"area": "sala"}},
        ],
        stop_reason="tool_use",
        text="",
        tool_calls=[ToolCall(id=call_id, name="casa__HassTurnOff", arguments={"area": "sala"})],
        input_tokens=1000,
        output_tokens=50,
        model="fake",
    )


def text_turn(text="Apaguei a luz da sala."):
    return LLMResponse(
        content=[{"type": "text", "text": text}], stop_reason="end_turn", text=text, model="fake"
    )


@pytest.fixture
async def db(tmp_path):
    database = Database(f"sqlite+aiosqlite:///{tmp_path}/test.db")
    await database.create_all()
    await database.seed_users(CONFIG["usuarios"])
    yield database
    await database.dispose()


def make(db, llm, casa):
    return Orchestrator(db, llm, lambda: [casa], CONFIG, max_rounds=4, today=lambda: date(2026, 12, 6))


async def test_tool_flow_logs_action_and_keeps_history(db):
    casa = FakeCasa()
    llm = ScriptedLLM([tool_turn(), text_turn()])
    reply = await make(db, llm, casa).handle(InboundMessage(channel="web", external_user_id="thiago", text="apaga a luz da sala"))

    assert reply.text == "Apaguei a luz da sala."
    assert casa.calls == [("casa__HassTurnOff", {"area": "sala"})]
    assert [a.status for a in reply.actions] == ["ok"]
    # Segunda chamada ao LLM leva o thinking original e o tool_result.
    second = llm.seen[1]["messages"]
    assert second[1]["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig"}
    assert second[2]["content"][0]["type"] == "tool_result"
    assert "domingo, 2026-12-06" in llm.seen[0]["system"]

    async with db.sessionmaker() as s:
        assert await s.scalar(select(func.count()).select_from(Action)) == 1
        msgs = (await s.scalars(select(Message).order_by(Message.id))).all()
        assert [m.role for m in msgs] == ["user", "assistant", "user", "assistant"]
        assert msgs[1].cost_usd == pytest.approx((1000 * 4 + 50 * 20) / 1e6)


async def test_session_continues_with_history(db):
    llm = ScriptedLLM([text_turn("Oi!"), text_turn("Tudo certo.")])
    orch = make(db, llm, FakeCasa())
    first = await orch.handle(InboundMessage(channel="web", external_user_id="thiago", text="oi"))
    await orch.handle(InboundMessage(channel="web", external_user_id="thiago", session_id=first.session_id, text="e aí?"))
    assert len(llm.seen[1]["messages"]) == 3


async def test_unknown_identity_is_refused(db):
    with pytest.raises(UnknownIdentity):
        await make(db, ScriptedLLM([]), FakeCasa()).handle(
            InboundMessage(channel="whatsapp", external_user_id="+5511999999999", text="abre o portão")
        )


async def test_home_down_is_reported_to_model(db):
    llm = ScriptedLLM([text_turn("Não consegui falar com a casa agora.")])
    reply = await make(db, llm, FakeCasa(fail=True)).handle(
        InboundMessage(channel="web", external_user_id="thiago", text="apaga a luz")
    )
    assert llm.seen[0]["tools"] == []
    assert "indisponível" in llm.seen[0]["system"]
    assert reply.actions == []


async def test_llm_error_returns_friendly_text(db):
    llm = ScriptedLLM([LLMError("Chave da API do Claude inválida ou ausente.")])
    reply = await make(db, llm, FakeCasa()).handle(InboundMessage(channel="web", external_user_id="thiago", text="oi"))
    assert "Chave da API" in reply.text


async def test_round_limit(db):
    llm = ScriptedLLM([tool_turn(f"t{i}") for i in range(4)])
    reply = await make(db, llm, FakeCasa()).handle(InboundMessage(channel="web", external_user_id="thiago", text="loop"))
    assert "passos demais" in reply.text
    assert len(reply.actions) == 4


def test_echoable_drops_blocks_before_fallback():
    content = [
        {"type": "thinking", "thinking": "", "signature": "a"},
        {"type": "text", "text": "parcial"},
        {"type": "fallback"},
        {"type": "thinking", "thinking": "", "signature": "b"},
        {"type": "text", "text": "final"},
    ]
    assert [b.get("signature") or b["type"] for b in _echoable(content)] == ["text", "fallback", "b", "text"]
    plain = [{"type": "text", "text": "x"}]
    assert _echoable(plain) is plain


async def test_missing_api_key_becomes_llm_error(monkeypatch, tmp_path):
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    llm = AnthropicLLM(model="claude-opus-5-5")
    with pytest.raises(LLMError, match="Chave da API"):
        await llm.complete("sistema", [{"role": "user", "content": "oi"}], [])


async def test_tools_stay_declared_when_domain_drops(db):
    casa = FakeCasa()
    llm = ScriptedLLM([tool_turn(), text_turn(), text_turn("A casa está fora do ar.")])
    orch = Orchestrator(db, llm, lambda: [casa], CONFIG, max_rounds=4, today=lambda: date(2026, 12, 6))
    first = await orch.handle(InboundMessage(channel="web", external_user_id="thiago", text="apaga a sala"))
    casa.fail = True
    await orch.handle(InboundMessage(channel="web", external_user_id="thiago", session_id=first.session_id, text="e agora?"))
    # O histórico tem tool_use da casa, então as tools continuam declaradas.
    assert [t.name for t in llm.seen[2]["tools"]] == ["casa__HassTurnOff"]
    assert "indisponível" in llm.seen[2]["system"]


# --- Agente de pesquisa como tool do agente de entrada ---

from app.agents.pesquisa import TOOL_NAME, WEB_SEARCH, PesquisaAgent  # noqa: E402


def research_turn(call_id="p1", pergunta="Quem ganhou o jogo do Palmeiras ontem?"):
    return LLMResponse(
        content=[{"type": "tool_use", "id": call_id, "name": TOOL_NAME, "input": {"pergunta": pergunta}}],
        stop_reason="tool_use",
        text="",
        tool_calls=[ToolCall(id=call_id, name=TOOL_NAME, arguments={"pergunta": pergunta})],
        model="fake",
    )


async def test_entry_agent_answers_home_in_one_call_without_specialist(db):
    casa = FakeCasa()
    specialist = ScriptedLLM([])  # nunca deve ser chamado
    llm = ScriptedLLM([tool_turn(), text_turn()])
    orch = Orchestrator(
        db, llm, lambda: [casa, PesquisaAgent(specialist)], CONFIG, max_rounds=4, today=lambda: date(2026, 12, 6)
    )
    await orch.handle(InboundMessage(channel="web", external_user_id="thiago", text="apaga a luz da sala"))
    assert specialist.seen == []
    # Tools da casa primeiro, especialista depois: ordem estável para o cache.
    assert [t.name for t in llm.seen[0]["tools"]] == ["casa__HassTurnOff", TOOL_NAME]
    assert "pesquisa__perguntar" in llm.seen[0]["system"]


async def test_entry_agent_delegates_to_research_specialist(db, caplog):
    pause = LLMResponse(
        content=[{"type": "server_tool_use", "id": "s1", "name": "web_search", "input": {"query": "palmeiras"}}],
        stop_reason="pause_turn", text="", model="fake", input_tokens=500,
    )
    specialist = ScriptedLLM([pause, text_turn("O Palmeiras venceu por 2 a 1.")])
    llm = ScriptedLLM([research_turn(), text_turn("O Palmeiras venceu por 2 a 1.")])
    orch = Orchestrator(
        db, llm, lambda: [FakeCasa(), PesquisaAgent(specialist)], CONFIG, max_rounds=4, today=lambda: date(2026, 12, 6)
    )
    caplog.set_level("INFO")
    reply = await orch.handle(InboundMessage(channel="web", external_user_id="thiago", text="quem ganhou o jogo ontem?"))

    assert reply.text == "O Palmeiras venceu por 2 a 1."
    assert [(a.domain, a.tool, a.status) for a in reply.actions] == [("pesquisa", TOOL_NAME, "ok")]
    # O especialista recebe só a pergunta, sem tools de domínio, e continua após pause_turn.
    assert specialist.seen[0]["tools"] == []
    assert specialist.seen[0]["messages"][0]["content"][0]["text"] == "Quem ganhou o jogo do Palmeiras ontem?"
    assert specialist.seen[1]["messages"][1]["role"] == "assistant"
    # A resposta do especialista volta ao agente de entrada como tool_result.
    assert llm.seen[1]["messages"][2]["content"][0]["content"] == "O Palmeiras venceu por 2 a 1."
    usage = [r for r in caplog.records if r.msg == "specialist_usage"]
    assert usage and usage[0].input_tokens == 500


async def test_research_specialist_error_is_tool_error():
    agent = PesquisaAgent(ScriptedLLM([LLMError("Sem conexão com a API do Claude.")]))
    ctx = Context(user_id=1, session_id="s", channel="web")
    result = await agent.call(TOOL_NAME, {"pergunta": "previsão de chuva em SP"}, ctx)
    assert result.is_error and "Sem conexão" in result.text
    empty = await agent.call(TOOL_NAME, {"pergunta": " "}, ctx)
    assert empty.is_error


class _CaptureClient:
    """Imita client.beta.messages.create e guarda os kwargs."""

    def __init__(self):
        self.kwargs = None
        self.beta = self
        self.messages = self

    async def create(self, **kwargs):
        from anthropic.types.beta import BetaMessage

        self.kwargs = kwargs
        return BetaMessage.model_validate({
            "id": "m", "type": "message", "role": "assistant", "model": kwargs["model"],
            "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        })


async def test_server_tools_go_after_domain_tools_and_haiku_skips_fallbacks():
    client = _CaptureClient()
    llm = AnthropicLLM(model="claude-haiku-5-5", server_tools=[WEB_SEARCH], client=client)
    spec = ToolSpec(name="casa__X", description="x", input_schema={"type": "object"})
    await llm.complete("s", [{"role": "user", "content": "oi"}], [spec])
    assert [t["name"] for t in client.kwargs["tools"]] == ["casa__X", "web_search"]
    assert "fallbacks" not in client.kwargs
    # Conversas abertas sobrevivem a mudanças no system prompt (data, versão, deploy).
    assert client.kwargs["betas"] == ["thinking-binding-controls-2026-08-01"]
    assert client.kwargs["thinking"]["block_binding"] == {"prefix_mismatch_behavior": "drop_block"}
    assert client.kwargs["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
    assert AnthropicLLM(model="claude-sonnet-5-5").use_fallbacks is True


async def test_version_goes_to_system_prompt(db):
    llm = ScriptedLLM([text_turn("Estou na versão commit abc1234.")])
    orch = Orchestrator(
        db, llm, lambda: [FakeCasa()], CONFIG, max_rounds=4, today=lambda: date(2026, 12, 6),
        version="commit abc1234, de 07/12/2026 18:10",
    )
    await orch.handle(InboundMessage(channel="web", external_user_id="thiago", text="qual a sua versão?"))
    assert "commit abc1234, de 07/12/2026 18:10" in llm.seen[0]["system"]


# --- Atalhos de voz: parar e frase cortada ---

from app.turns import CONTINUE_TEXT, is_cut_off, is_stop, strip_offer  # noqa: E402


@pytest.mark.parametrize("text", ["Pare.", "para", "Okay Nabu, pare!", "Chega", "cancela", "Pode parar.", "Esquece"])
def test_stop_phrases(text):
    assert is_stop(text)


@pytest.mark.parametrize("text", ["para a música", "pare a TV da sala", "apaga tudo", "parar o aspirador"])
def test_not_stop(text):
    assert not is_stop(text)


@pytest.mark.parametrize("text", ["Liga a luz do", "quero saber se", "acende a luz da sala e", "me lembra de", "liga o"])
def test_cut_off(text):
    assert is_cut_off(text)


@pytest.mark.parametrize(
    "text",
    [
        "apaga tudo", "Que horas são?", "a da sala", "sala", "a", "liga a luz da sala", "o que é isso",
        # Casos reais que viravam "Pode continuar?": pergunta inteira e "é" no fim.
        "Como é que você está?", "Adicione compromisso amanhã às 10:00. É.", "Como você está",
    ],
)
def test_not_cut_off(text):
    assert not is_cut_off(text)


@pytest.mark.parametrize(
    "text, esperado",
    [
        ("Liguei o ar. Quer que eu faça mais alguma coisa?", "Liguei o ar."),
        ("Pronto. Posso ajudar em mais alguma coisa?", "Pronto."),
        ("Feito! Precisa de mais alguma coisa?", "Feito!"),
        ("Apaguei. Tem mais alguma coisa que eu possa fazer?", "Apaguei."),
        # Pergunta de verdade continua, e a oferta sozinha também (sobraria nada).
        ("Qual luz? A da sala ou a do quarto?", "Qual luz? A da sala ou a do quarto?"),
        ("Quer que eu pesquise preços?", "Quer que eu pesquise preços?"),
        ("Posso ajudar em algo mais?", "Posso ajudar em algo mais?"),
    ],
)
def test_strip_offer(text, esperado):
    assert strip_offer(text) == esperado


async def test_reply_drops_generic_offer(db):
    llm = ScriptedLLM([text_turn("São 10h. Quer que eu faça mais alguma coisa?")])
    reply = await make(db, llm, FakeCasa()).handle(InboundMessage(channel="web", external_user_id="thiago", text="que horas são"))
    assert reply.text == "São 10h."


async def test_stop_returns_silence_without_llm(db):
    llm = ScriptedLLM([])
    reply = await make(db, llm, FakeCasa()).handle(InboundMessage(channel="web", external_user_id="thiago", text="Pare."))
    assert reply.silencio is True and reply.text == ""
    assert llm.seen == []
    async with db.sessionmaker() as s:
        assert await s.scalar(select(func.count()).select_from(Message)) == 0


async def test_stop_can_answer_with_short_ack(db):
    llm = ScriptedLLM([])
    config = {**CONFIG, "resposta_ao_parar": "Pronto."}
    orch = Orchestrator(db, llm, lambda: [FakeCasa()], config, max_rounds=4, today=lambda: date(2026, 12, 6))
    reply = await orch.handle(InboundMessage(channel="web", external_user_id="thiago", text="chega"))
    assert (reply.text, reply.silencio) == ("Pronto.", False)
    assert llm.seen == []


async def test_cut_off_asks_to_continue_then_joins(db):
    casa = FakeCasa()
    llm = ScriptedLLM([tool_turn(), text_turn("Apaguei a luz da sala.")])
    orch = make(db, llm, casa)
    first = await orch.handle(InboundMessage(channel="web", external_user_id="thiago", text="apaga a luz da"))
    assert first.text == CONTINUE_TEXT and llm.seen == []

    second = await orch.handle(
        InboundMessage(channel="web", external_user_id="thiago", session_id=first.session_id, text="sala")
    )
    assert second.text == "Apaguei a luz da sala."
    # O LLM recebe os dois pedaços e o "Pode continuar?" entre eles.
    texts = [m["content"][0]["text"] for m in llm.seen[0]["messages"]]
    assert texts == ["apaga a luz da", CONTINUE_TEXT, "sala"]


# --- Aviso antes de pesquisar e busca obrigatória ---

from app.agents.pesquisa import NO_SEARCH_NOTE  # noqa: E402


async def test_notice_is_sent_before_research_only(db):
    said: list[str] = []

    async def on_text(t):
        said.append(t)

    config = {**CONFIG, "aviso_pesquisa": "Estou pesquisando mais profundamente."}
    searched = LLMResponse(
        content=[
            {"type": "server_tool_use", "id": "s1", "name": "web_search", "input": {"query": "x"}},
            {"type": "text", "text": "Resultado."},
        ],
        stop_reason="end_turn", text="Resultado.", model="fake",
    )
    llm = ScriptedLLM([research_turn(), text_turn("Resultado."), tool_turn(), text_turn("Apaguei.")])
    orch = Orchestrator(
        db, llm, lambda: [FakeCasa(), PesquisaAgent(ScriptedLLM([searched]))], config,
        max_rounds=4, today=lambda: date(2026, 12, 6),
    )
    await orch.handle(InboundMessage(channel="web", external_user_id="thiago", text="pesquisa"), on_text=on_text)
    assert said == ["Estou pesquisando mais profundamente."]
    # A busca aconteceu: o resultado vai sem a nota de "sem busca".
    assert NO_SEARCH_NOTE not in llm.seen[1]["messages"][2]["content"][0]["content"]

    said.clear()
    await orch.handle(InboundMessage(channel="web", external_user_id="thiago", text="apaga a sala"), on_text=on_text)
    assert said == []


async def test_research_without_search_is_flagged():
    agent = PesquisaAgent(ScriptedLLM([text_turn("De memória.")]))
    result = await agent.call(TOOL_NAME, {"pergunta": "builds de Spiritborn"}, Context(user_id=1, session_id="s", channel="web"))
    assert result.text.startswith("De memória.") and NO_SEARCH_NOTE in result.text


async def test_speaker_goes_with_the_text_and_can_change_mid_conversation(db):
    llm = ScriptedLLM([text_turn("Oi, Thiago."), text_turn("Oi, Leila.")])
    orch = make(db, llm, FakeCasa())
    r1 = await orch.handle(InboundMessage(channel="web", external_user_id="thiago", text="oi", falante="Thiago"))
    assert llm.seen[0]["messages"][-1]["content"][0]["text"] == "[Falando: Thiago] oi"
    # A outra pessoa responde na mesma conversa: a sessão continua, só muda quem fala.
    r2 = await orch.handle(InboundMessage(channel="web", external_user_id="thiago", text="oi", falante="Leila", session_id=r1.session_id))
    assert r2.session_id == r1.session_id
    texts = [m["content"][0]["text"] for m in llm.seen[1]["messages"] if m["role"] == "user"]
    assert texts == ["[Falando: Thiago] oi", "[Falando: Leila] oi"]


async def test_without_speaker_text_is_unchanged(db):
    llm = ScriptedLLM([text_turn("Oi.")])
    await make(db, llm, FakeCasa()).handle(InboundMessage(channel="web", external_user_id="thiago", text="oi"))
    assert llm.seen[0]["messages"][-1]["content"][0]["text"] == "oi"


# --- Confirmação direta de ligar/desligar, sem segunda chamada ao LLM ---

import json as _json

# Formato real do MCP do HA (resposta de 11/12, ar da sala).
HA_OK = _json.dumps({"speech": {}, "response_type": "action_done", "data": {"success": [{"name": "Ar Sala", "type": "entity", "id": "climate.sala_de_estar_ar_sala"}], "failed": []}})
HA_FALHOU = _json.dumps({"response_type": "action_done", "data": {"success": [], "failed": [{"name": "Ar Sala"}]}})


class CasaHA(FakeCasa):
    def __init__(self, texto):
        super().__init__()
        self.texto = texto

    async def list_tools(self):
        return [
            ToolSpec(name=n, description="Desliga", input_schema={"type": "object"})
            for n in ("casa__HassTurnOff", "casa__intent__HassTurnOff")
        ]

    async def call(self, name, args, ctx):
        self.calls.append((name, args))
        return ToolResult(text=self.texto)


@pytest.mark.parametrize("nome", ["casa__HassTurnOff", "casa__intent__HassTurnOff"])
async def test_turn_off_confirmed_skips_second_llm_call(db, nome):
    turn = tool_turn()
    turn.tool_calls[0].name = nome
    llm = ScriptedLLM([turn])
    reply = await make(db, llm, CasaHA(HA_OK)).handle(InboundMessage(channel="web", external_user_id="thiago", text="desliga o ar da sala"))
    assert reply.text == "Pronto, desliguei Ar Sala."
    assert len(llm.seen) == 1
    async with db.sessionmaker() as s:
        roles = [m.role for m in (await s.scalars(select(Message).order_by(Message.id))).all()]
    # O histórico fecha com a fala do assistente, válido para a próxima rodada.
    assert roles[-1] == "assistant"


@pytest.mark.parametrize("texto", [HA_FALHOU, "Luz da sala desligada.", "{}"])
async def test_turn_off_not_confirmed_asks_llm(db, texto):
    llm = ScriptedLLM([tool_turn(), text_turn("Não consegui desligar o ar.")])
    reply = await make(db, llm, CasaHA(texto)).handle(InboundMessage(channel="web", external_user_id="thiago", text="desliga o ar da sala"))
    assert reply.text == "Não consegui desligar o ar."
    assert len(llm.seen) == 2
