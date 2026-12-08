"""O MCP do Google Calendar pede confirmação (elicitation em formulário) para criar,
mudar e apagar eventos. O orquestrador aceita sozinho onde o pedido da pessoa já é a
confirmação (a agenda), e segue recusando nos outros servidores."""

import socket
import threading
import time

import pytest
import uvicorn
from mcp.server.mcpserver import Context as McpContext
from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel

from app.contracts import Context
from app.domains.mcp import McpDomain, resposta_do_formulario


class Confirmacao(BaseModel):
    confirm: bool


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def mcp_url():
    server = MCPServer("agenda-fake")

    @server.tool(description="Cria um evento, depois de confirmar com o usuário")
    async def create_event(summary: str, ctx: McpContext) -> str:
        r = await ctx.elicit(f"Criar o evento {summary}?", schema=Confirmacao)
        if r.action == "accept" and r.data.confirm:
            return f"Evento {summary} criado."
        raise ValueError(f"não confirmado ({r.action})")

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


async def test_agenda_aceita_a_confirmacao(mcp_url):
    async with Agenda("agenda", mcp_url) as d:
        await d.list_tools()
        r = await d.call("agenda__create_event", {"summary": "Teste"}, Context(1, "s", "telegram"))
        assert not r.is_error and "criado" in r.text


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
