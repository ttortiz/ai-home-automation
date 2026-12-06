"""Testa o domínio casa contra um servidor MCP local (Streamable HTTP) que exige Bearer.

Valida a ligação com o SDK de MCP sem precisar do Home Assistant.
"""

import socket
import threading
import time

import pytest
import uvicorn
from mcp.server.mcpserver import MCPServer
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from app.contracts import Context
from app.domains.casa import PREFIX, CasaDomain, HomeUnavailable

TOKEN = "token-de-teste"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def mcp_url():
    server = MCPServer("casa-fake")

    @server.tool(description="Desliga uma luz da área informada")
    def HassTurnOff(area: str) -> str:
        return f"Luz da {area} desligada."

    @server.tool(description="Estado atual da casa")
    def GetLiveContext() -> str:
        return "sala: luz ligada"

    @server.tool(description="Sempre falha")
    def Quebrado() -> str:
        raise ValueError("entidade não exposta")

    @server.prompt(description="Prompt padrão")
    def padrao() -> str:
        return "Use GetLiveContext antes de agir."

    app = server.streamable_http_app(streamable_http_path="/api/mcp/assist")

    async def check_bearer(request, call_next):
        if request.headers.get("authorization") != f"Bearer {TOKEN}":
            return JSONResponse({"message": "401"}, status_code=401)
        return await call_next(request)

    app.add_middleware(BaseHTTPMiddleware, dispatch=check_bearer)
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/api/mcp/assist"
    srv.should_exit = True
    t.join(timeout=5)


async def test_lists_and_calls_tools(mcp_url):
    async with CasaDomain(mcp_url, TOKEN) as casa:
        names = [t.name for t in await casa.list_tools()]
        assert PREFIX + "HassTurnOff" in names
        result = await casa.call(PREFIX + "HassTurnOff", {"area": "sala"}, Context(1, "s", "web"))
        assert "desligada" in result.text and not result.is_error
        assert "GetLiveContext" in await casa.extra_context()
        broken = await casa.call(PREFIX + "Quebrado", {}, Context(1, "s", "web"))
        assert broken.is_error and "Quebrado" in broken.text


async def test_wrong_token_is_unavailable(mcp_url):
    with pytest.raises(HomeUnavailable):
        async with CasaDomain(mcp_url, "errado"):
            pass


async def test_missing_token_is_unavailable(mcp_url):
    with pytest.raises(HomeUnavailable):
        async with CasaDomain(mcp_url, ""):
            pass
