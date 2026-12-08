"""Domínio casa: tools descobertas a cada pedido no MCP Server do Home Assistant.

Nenhum dispositivo ou ação é cadastrado aqui. O que o HA expõe ao Assist é o que
o orquestrador pode usar.
"""

import logging
from typing import Any

import httpx2

from app.domains.mcp import McpDomain, McpUnavailable

log = logging.getLogger(__name__)

PREFIX = "casa__"


class HomeUnavailable(McpUnavailable):
    """O HA não respondeu ou recusou a conexão MCP."""


class CasaDomain(McpDomain):
    unavailable = HomeUnavailable
    origem = "Home Assistant"

    def __init__(self, mcp_url: str, token: str, instructions: str = "") -> None:
        super().__init__("casa", mcp_url, {"Authorization": f"Bearer {token}"} if token else {}, instructions)
        self.token = token

    async def __aenter__(self) -> "CasaDomain":
        if not self.token:
            raise HomeUnavailable("HA_TOKEN não configurado.")
        return await super().__aenter__()


async def ha_reachable(ha_url: str, timeout: float = 8.0) -> dict[str, Any]:
    """Checa se o HA responde. 401 sem token já prova que está no ar."""
    try:
        async with httpx2.AsyncClient(timeout=timeout) as client:
            r = await client.get(ha_url.rstrip("/") + "/api/")
        return {"ok": r.status_code in (200, 401), "status": r.status_code}
    except Exception as e:
        return {"ok": False, "error": type(e).__name__}
