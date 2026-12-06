"""Domínio casa: tools descobertas a cada pedido no MCP Server do Home Assistant.

Nenhum dispositivo ou ação é cadastrado aqui. O que o HA expõe ao Assist é o que
o orquestrador pode usar.
"""

import logging
from contextlib import AsyncExitStack
from typing import Any

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from app.contracts import Context, ToolResult, ToolSpec

log = logging.getLogger(__name__)

PREFIX = "casa__"


class HomeUnavailable(RuntimeError):
    """O HA não respondeu ou recusou a conexão MCP."""


class CasaDomain:
    name = "casa"

    def __init__(self, mcp_url: str, token: str, instructions: str = "") -> None:
        self.mcp_url = mcp_url
        self.token = token
        self.instructions = instructions
        self._stack: AsyncExitStack | None = None
        self._session: ClientSession | None = None
        self._tools: list[Any] | None = None

    async def __aenter__(self) -> "CasaDomain":
        if not self.token:
            raise HomeUnavailable("HA_TOKEN não configurado.")
        stack = AsyncExitStack()
        try:
            http = await stack.enter_async_context(
                create_mcp_http_client(
                    headers={"Authorization": f"Bearer {self.token}"},
                    timeout=httpx2.Timeout(30.0, connect=10.0),
                )
            )
            read, write = await stack.enter_async_context(
                streamable_http_client(self.mcp_url, http_client=http)
            )
            session = await stack.enter_async_context(ClientSession(read, write))
            await session.initialize()
        except BaseException as e:
            await stack.aclose()
            log.warning("ha_mcp_connect_failed", extra={"error": repr(e)})
            raise HomeUnavailable(f"Não consegui conectar ao MCP do HA: {e!r}") from e
        self._stack, self._session = stack, session
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._stack:
            try:
                await self._stack.aclose()
            except Exception:  # fechar a sessão nunca deve derrubar a resposta
                log.debug("ha_mcp_close_error", exc_info=True)
        self._stack = self._session = self._tools = None

    async def list_tools(self) -> list[ToolSpec]:
        assert self._session is not None
        result = await self._session.list_tools()
        self._tools = list(result.tools)
        return [
            ToolSpec(
                name=PREFIX + t.name,
                description=(t.description or t.name)[:1024],
                input_schema=getattr(t, "input_schema", None) or {"type": "object", "properties": {}},
            )
            for t in self._tools
        ]

    async def call(self, name: str, args: dict[str, Any], ctx: Context) -> ToolResult:
        assert self._session is not None
        tool = name.removeprefix(PREFIX)
        try:
            result = await self._session.call_tool(tool, args)
        except Exception as e:
            log.warning("ha_tool_error", extra={"tool": tool, "error": repr(e)})
            return ToolResult(text=f"Erro ao chamar {tool} no Home Assistant: {e}", is_error=True)
        parts = [getattr(c, "text", "") for c in getattr(result, "content", []) or []]
        text = "\n".join(p for p in parts if p).strip()
        structured = getattr(result, "structured_content", None)
        if not text and structured:
            text = str(structured)
        return ToolResult(text=text, is_error=bool(getattr(result, "is_error", False)))

    async def extra_context(self) -> str:
        """Prompt padrão do HA, que explica as tools expostas. Opcional."""
        assert self._session is not None
        try:
            prompts = await self._session.list_prompts()
            if not prompts.prompts:
                return ""
            got = await self._session.get_prompt(prompts.prompts[0].name)
            texts = [
                getattr(m.content, "text", "")
                for m in getattr(got, "messages", []) or []
            ]
            return "\n".join(t for t in texts if t).strip()
        except Exception:
            log.debug("ha_prompt_unavailable", exc_info=True)
            return ""


async def ha_reachable(ha_url: str, timeout: float = 8.0) -> dict[str, Any]:
    """Checa se o HA responde. 401 sem token já prova que está no ar."""
    try:
        async with httpx2.AsyncClient(timeout=timeout) as client:
            r = await client.get(ha_url.rstrip("/") + "/api/")
        return {"ok": r.status_code in (200, 401), "status": r.status_code}
    except Exception as e:
        return {"ok": False, "error": type(e).__name__}
