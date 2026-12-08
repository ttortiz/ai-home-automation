"""Integrações por pessoa: quem pede define quais MCPs o assistente enxerga."""

from datetime import date

import pytest

from app.contracts import InboundMessage, LLMResponse, ToolCall, ToolResult, ToolSpec
from app.domains.mcp import McpDomain
from app.orchestrator import Orchestrator
from app.pessoal import ConfigPessoal, NotaPessoal, carregar
from tests.test_orchestrator import CONFIG, FakeCasa, ScriptedLLM, db, text_turn  # noqa: F401

YAML = """
pessoas:
  thiago:
    nome: Thiago
    instrucoes: Prefere respostas curtas.
    mcp:
      - nome: agenda
        url: http://agenda-thiago/mcp
        headers: {Authorization: Bearer t1}
        instrucoes: Google Calendar do Thiago.
  leila:
    nome: Leila
    mcp:
      - nome: agenda
        url: http://agenda-leila/mcp
compartilhado:
  mcp:
    - nome: mercado
      url: http://mercado/mcp
"""


@pytest.fixture
def cfg(tmp_path):
    arq = tmp_path / "pessoal.yaml"
    arq.write_text(YAML, encoding="utf-8")
    return ConfigPessoal(arq)


def _resumo(providers):
    return [(p.name, getattr(p, "mcp_url", None)) for p in providers]


def test_cada_um_ve_a_sua_agenda(cfg):
    assert _resumo(cfg.providers("Thiago", True)) == [("pessoal", None), ("agenda", "http://agenda-thiago/mcp"), ("mercado", "http://mercado/mcp")]
    assert _resumo(cfg.providers("Leila", True))[1] == ("agenda", "http://agenda-leila/mcp")
    agenda = cfg.providers("Thiago", True)[1]
    assert agenda.headers == {"Authorization": "Bearer t1"} and "do Thiago" in agenda.instructions
    nota = cfg.providers("thiago", True)[0]
    assert "Quem está pedindo é Thiago" in nota.instructions and "Prefere respostas curtas" in nota.instructions


def test_voz_nao_reconhecida_so_compartilhado(cfg):
    p = cfg.providers(None, False)
    assert _resumo(p) == [("pessoal", None), ("mercado", "http://mercado/mcp")]
    assert "não reconheceu a voz" in p[0].instructions
    # Usuário sem configuração pessoal (ex.: "Casa (voz)" sem identificação): só compartilhado, sem nota.
    assert _resumo(cfg.providers("Casa (voz)", True)) == [("mercado", "http://mercado/mcp")]


def test_relê_quando_o_arquivo_muda(cfg):
    assert cfg.pessoa("Leila")
    cfg.arquivo.write_text("pessoas: {}\n", encoding="utf-8")
    import os

    os.utime(cfg.arquivo, (1, 1))
    assert cfg.pessoa("Leila") is None


def test_sem_arquivo_nao_quebra(tmp_path):
    c = ConfigPessoal(tmp_path / "nao-existe.yaml")
    assert c.providers("Thiago", True) == []


@pytest.mark.parametrize("nome", ["casa", "Agenda", "com espaço", ""])
def test_nome_de_mcp_invalido(nome):
    with pytest.raises(ValueError):
        carregar({"pessoas": {"x": {"mcp": [{"nome": nome, "url": "http://x"}]}}})


def test_arquivo_invalido_mantem_o_anterior(cfg, caplog):
    assert cfg.pessoa("Thiago")
    cfg.arquivo.write_text("pessoas:\n  x:\n    mcp:\n      - nome: casa\n        url: http://x\n", encoding="utf-8")
    import os

    os.utime(cfg.arquivo, (2, 2))
    assert cfg.pessoa("Thiago")  # continua com a configuração boa
    assert "config_pessoal_invalida" in caplog.text


class FakeAgenda:
    def __init__(self, dono):
        self.name = "agenda"
        self.dono = dono
        self.instructions = f"Agenda de {dono}."

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def list_tools(self):
        return [ToolSpec(name="agenda__eventos", description="Eventos", input_schema={"type": "object"})]

    async def call(self, name, args, ctx):
        return ToolResult(text=f"Reunião do {self.dono} às 10h.")

    async def extra_context(self):
        return ""


class FakePessoal:
    versao = None

    def nomes(self):
        return []

    def providers(self, nome, identificado):
        if nome in ("Thiago", "Leila"):
            return [NotaPessoal(type("P", (), {"nome": nome, "instrucoes": ""})()), FakeAgenda(nome)]
        return [NotaPessoal(None)] if not identificado else []


def agenda_turn():
    return LLMResponse(
        content=[{"type": "tool_use", "id": "a1", "name": "agenda__eventos", "input": {}}],
        stop_reason="tool_use", text="", model="fake",
        tool_calls=[ToolCall(id="a1", name="agenda__eventos", arguments={})],
    )


async def test_meus_compromissos_usa_a_agenda_de_quem_fala(db):
    await db.seed_users([{"name": "Casa (voz)", "identities": [{"channel": "ha", "external_id": "casa"}]}])
    llm = ScriptedLLM([agenda_turn(), text_turn("Você tem reunião às 10h."), text_turn("Não reconheci sua voz.")])
    orq = Orchestrator(db, llm, lambda: [FakeCasa()], CONFIG, today=lambda: date(2026, 12, 8), pessoal=FakePessoal())

    r = await orq.handle(InboundMessage(channel="ha", external_user_id="casa", text="meus compromissos?", falante="Thiago"))
    assert "agenda__eventos" in [t.name for t in llm.seen[0]["tools"]]
    assert "Quem está pedindo é Thiago" in llm.seen[0]["system"]
    assert r.actions[0].result == "Reunião do Thiago às 10h."

    # Na mesma conversa, uma voz não reconhecida: a agenda some, mas a tool continua
    # declarada porque está no histórico (a API exige), e a chamada daria indisponível.
    await orq.handle(InboundMessage(channel="ha", external_user_id="casa", text="e os meus?", falante="", session_id=r.session_id))
    assert "não reconheceu a voz" in llm.seen[2]["system"]
    assert [t.name for t in llm.seen[2]["tools"]] == ["casa__HassTurnOff", "agenda__eventos"]


async def test_pagina_de_teste_usa_o_usuario_do_canal(db):
    llm = ScriptedLLM([text_turn("Oi, Thiago.")])
    orq = Orchestrator(db, llm, lambda: [FakeCasa()], CONFIG, today=lambda: date(2026, 12, 8), pessoal=FakePessoal())
    await orq.handle(InboundMessage(channel="web", external_user_id="thiago", text="oi"))
    assert "Quem está pedindo é Thiago" in llm.seen[0]["system"]


async def test_mcp_domain_prefixa_com_o_nome():
    d = McpDomain("agenda", "http://x/mcp", {"Authorization": "Bearer y"}, "Agenda.")
    assert d.prefix == "agenda__" and d.name == "agenda"


async def test_pessoas_e_canais_vem_do_pessoal_yaml(db, tmp_path):
    """Quem mora na casa sai do pessoal.yaml (fora do Git): os nomes vão para o prompt e o
    usuário web passa a existir sem reiniciar."""
    arq = tmp_path / "p.yaml"
    arq.write_text("pessoas:\n  leila:\n    nome: Leila\n    web: leila\n    telegram: 222\n", encoding="utf-8")
    cfg = ConfigPessoal(arq)
    assert cfg.usuarios() == [{"name": "Leila", "identities": [
        {"channel": "web", "external_id": "leila"}, {"channel": "telegram", "external_id": "222"}]}]
    llm = ScriptedLLM([text_turn("Oi, Leila."), text_turn("Oi, Ana.")])
    orq = Orchestrator(db, llm, lambda: [FakeCasa()], CONFIG, today=lambda: date(2026, 12, 8), pessoal=cfg)
    await orq.handle(InboundMessage(channel="web", external_user_id="leila", text="oi"))
    assert "Moram na casa: Leila." in llm.seen[0]["system"]
    assert "Quem está pedindo é Leila" in llm.seen[0]["system"]

    import os
    arq.write_text("pessoas:\n  leila:\n    nome: Leila\n  ana:\n    nome: Ana\n    web: ana\n", encoding="utf-8")
    os.utime(arq, (1, 1))  # garante mtime diferente
    await orq.handle(InboundMessage(channel="web", external_user_id="ana", text="oi"))
    assert "Moram na casa: Leila, Ana." in llm.seen[1]["system"]
