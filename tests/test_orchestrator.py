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
