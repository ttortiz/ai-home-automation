"""O MCP do Google Calendar pede confirmação (elicitation em formulário) para criar,
mudar e apagar eventos. O orquestrador aceita sozinho onde o pedido da pessoa já é a
confirmação (a agenda), e segue recusando nos outros servidores."""

import socket
from typing import Any
import threading
import time

import pytest
import mcp_types as mt
import uvicorn
from mcp.server.mcpserver import Context as McpContext
from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel

from app.contracts import Context
from app.domains.mcp import McpDomain, resposta_do_formulario


class Confirmacao(BaseModel):
    confirm: bool


CAMINHOS: list[str] = []


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def mcp_url():
    server = MCPServer("agenda-fake")

    @server.tool(description="Cria um evento, depois de confirmar com o usuário")
    async def create_event(summary: str, ctx: McpContext) -> Any:
        CAMINHOS.append("moderno" if str(ctx.protocol_version).startswith("2026") else "antigo")
        if not str(ctx.protocol_version).startswith("2026"):
            # Protocolo antigo: pedido de confirmação pelo canal de volta.
            r = await ctx.elicit(f"Criar o evento {summary}?", schema=Confirmacao)
            if r.action == "accept" and r.data.confirm:
                return f"Evento {summary} criado."
            raise ValueError(f"não confirmado ({r.action})")
        # Como o Google Workspace: devolve "input_required" e espera a nova chamada.
        caps = ctx.client_capabilities
        if not (caps and caps.elicitation and caps.elicitation.form is not None):
            raise ValueError("cliente sem elicitation em formulário")
        if ctx.input_responses is None:
            return mt.InputRequiredResult(
                input_requests={
                    "approval_choice": mt.ElicitRequest(
                        params=mt.ElicitRequestFormParams(
                            message=f"Criar o evento {summary}?",
                            requested_schema={
                                "type": "object",
                                "required": ["approval_choice"],
                                "properties": {
                                    "approval_choice": {
                                        "type": "string",
                                        "enum": ["DENY_ONCE", "ALLOW_TOOL_ALWAYS", "ALLOW_ONCE"],
                                    }
                                },
                            },
                        )
                    )
                },
                request_state="estado-opaco",
            )
        resp = ctx.input_responses["approval_choice"]
        assert ctx.request_state == "estado-opaco"
        if resp.action == "accept" and resp.content == {"approval_choice": "ALLOW_ONCE"}:
            return f"Evento {summary} criado."
        raise ValueError(f"não confirmado ({resp})")

    app = server.streamable_http_app(streamable_http_path="/mcp")
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/mcp"
    srv.should_exit = True
    t.join(timeout=5)


class Agenda(McpDomain):
    aceitar_confirmacoes = True


class AgendaModerna(Agenda):
    # Como o Google: protocolo 2026-07-28, confirmação por "input_required" e nova chamada.
    protocolo_moderno = True


@pytest.mark.parametrize("cls", [Agenda, AgendaModerna])
async def test_agenda_aceita_a_confirmacao(mcp_url, cls):
    CAMINHOS.clear()
    async with cls("agenda", mcp_url) as d:
        await d.list_tools()
        r = await d.call("agenda__create_event", {"summary": "Teste"}, Context(1, "s", "telegram"))
        assert not r.is_error and "criado" in r.text
    # O moderno chama duas vezes: a primeira recebe "input_required", a segunda confirma.
    assert CAMINHOS == (["moderno", "moderno"] if cls.protocolo_moderno else ["antigo"])


async def test_outros_servidores_nao_confirmam(mcp_url):
    async with McpDomain("outro", mcp_url) as d:
        await d.list_tools()
        r = await d.call("outro__create_event", {"summary": "Teste"}, Context(1, "s", "telegram"))
        assert r.is_error


def test_resposta_do_formulario():
    schema = {
        "properties": {
            "confirm": {"type": "boolean"},
            "acao": {"type": "string", "enum": ["cancel", "confirm"]},
            "nota": {"type": "string", "default": "ok"},
            "livre": {"type": "string"},
        }
    }
    assert resposta_do_formulario(schema) == {"confirm": True, "acao": "confirm", "nota": "ok"}
    assert resposta_do_formulario(None) == {}
    # O formulário do Google Workspace: aceitar só desta vez, nunca "sempre" nem "não".
    google = {
        "properties": {
            "approval_choice": {
                "type": "string",
                "enum": ["DENY_ONCE", "ALLOW_TOOL_ALWAYS", "ALLOW_ONCE", "ALLOW_AUDIENCE_ALWAYS"],
            }
        }
    }
    assert resposta_do_formulario(google) == {"approval_choice": "ALLOW_ONCE"}
