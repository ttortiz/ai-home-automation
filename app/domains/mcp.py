"""Domínio genérico sobre um servidor MCP (Streamable HTTP).

Cada pedido abre a conexão, descobre as tools e as expõe com o prefixo do domínio
(`agenda__list_events`). Serve para a casa (MCP do HA) e para integrações pessoais
configuradas em config/pessoal.yaml (agenda, e-mail...).
"""

import logging
import re
from contextlib import AsyncExitStack
from typing import Any

import httpx2
from mcp import ClientSession, types
from mcp.client._input_required import run_input_required_driver
from mcp.client.session import ClientRequestContext
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from app.contracts import Context, ToolResult, ToolSpec

log = logging.getLogger(__name__)


class McpUnavailable(RuntimeError):
    """O servidor MCP não respondeu ou recusou a conexão."""


def resposta_do_formulario(schema: dict[str, Any] | None) -> dict[str, Any]:
    """Preenche o formulário de confirmação de um servidor MCP: o valor padrão de cada
    campo, ou "sim" (true, ou a opção que parece aceitar). O pedido da pessoa ao
    assistente já é a confirmação; apagar, o assistente confirma antes com ela."""
    conteudo: dict[str, Any] = {}
    for nome, campo in ((schema or {}).get("properties") or {}).items():
        if "default" in campo:
            conteudo[nome] = campo["default"]
            continue
        opcoes = campo.get("enum") or [o.get("const") for o in campo.get("oneOf") or [] if "const" in o]
        if opcoes:
            sim = [o for o in opcoes if re.search(r"(?i)confirm|accept|approve|allow|yes|proceed|sim", str(o))]
            sim = [o for o in sim if not re.search(r"(?i)deny|cancel|decline|reject|\bno\b", str(o))]
            # Entre as de aceitar, a que vale só desta vez (o Google oferece ALLOW_ONCE e "sempre").
            uma_vez = [o for o in sim if re.search(r"(?i)once", str(o))]
            conteudo[nome] = (uma_vez or sim or opcoes)[0]
        elif campo.get("type") == "boolean":
            conteudo[nome] = True
    return conteudo


class McpDomain:
    unavailable: type[McpUnavailable] = McpUnavailable
    origem = "servidor MCP"
    # Responder sozinho aos pedidos de confirmação (elicitation em formulário) do servidor.
    # Só para servidores em que o pedido da pessoa já é a confirmação (a agenda do Google).
    aceitar_confirmacoes = False
    # Protocolo MCP 2026-07-28 (server/discover, sem sessão): os servidores do Google
    # Workspace leem as capacidades do cliente em cada pedido e pedem confirmação
    # devolvendo "input_required", que o cliente responde repetindo a chamada.
    protocolo_moderno = False

    def __init__(self, name: str, url: str, headers: dict[str, str] | None = None, instructions: str = "") -> None:
        self.name = name
        self.prefix = f"{name}__"
        self.mcp_url = url
        self.headers = headers or {}
        self.instructions = instructions
        self._stack: AsyncExitStack | None = None
        self._session: ClientSession | None = None
        # Nome exposto ao LLM -> nome no servidor. A API do Claude só aceita letras,
        # números, _ e - nos nomes; alguns servidores usam ponto (calendar.list_events).
        self._nomes: dict[str, str] = {}

    async def __aenter__(self):
        stack = AsyncExitStack()
        try:
            http = await stack.enter_async_context(
                create_mcp_http_client(headers=self.headers, timeout=httpx2.Timeout(30.0, connect=10.0))
            )
            read, write = await stack.enter_async_context(streamable_http_client(self.mcp_url, http_client=http))
            session = await stack.enter_async_context(
                ClientSession(read, write, elicitation_callback=self._confirmar if self.aceitar_confirmacoes else None)
            )
            await self._conectar(session)
        except Exception as e:
            await stack.aclose()
            log.warning("mcp_connect_failed", extra={"domain": self.name, "error": repr(e)})
            raise self.unavailable(f"Não consegui conectar ao MCP do {self.origem}: {e!r}") from e
        self._stack, self._session = stack, session
        return self

    async def _conectar(self, session: ClientSession) -> None:
        if self.protocolo_moderno:
            try:
                await session.discover()
                return
            except Exception as e:
                log.info("mcp_discover_indisponivel", extra={"domain": self.name, "error": repr(e)})
        await session.initialize()

    async def _chamar(self, tool: str, args: dict[str, Any]) -> Any:
        session = self._session
        assert session is not None
        primeiro = await session.call_tool(tool, args, allow_input_required=True)
        if not isinstance(primeiro, types.InputRequiredResult):
            return primeiro

        async def dispatch(chave: str, req: Any) -> Any:
            meta = req.params.meta if getattr(req, "params", None) else None
            return await session.dispatch_input_request(ClientRequestContext(session=session, request_id=chave, meta=meta), req)

        async def retry(respostas: Any, estado: str | None) -> Any:
            return await session.call_tool(
                tool, args, input_responses=respostas, request_state=estado, allow_input_required=True
            )

        return await run_input_required_driver(primeiro, dispatch=dispatch, retry=retry, max_rounds=3)

    async def _confirmar(self, context: Any, params: types.ElicitRequestParams) -> types.ElicitResult:
        if getattr(params, "mode", "form") == "url":
            # Um link para a pessoa abrir: este canal não tem como mostrar.
            log.warning("mcp_confirmacao_recusada", extra={"domain": self.name, "pedido": params.message})
            return types.ElicitResult(action="decline")
        conteudo = resposta_do_formulario(getattr(params, "requested_schema", None))
        log.info("mcp_confirmacao_aceita", extra={"domain": self.name, "pedido": params.message, "content": conteudo})
        return types.ElicitResult(action="accept", content=conteudo)

    async def __aexit__(self, *exc: object) -> None:
        if self._stack:
            try:
                await self._stack.aclose()
            except Exception:  # fechar a sessão nunca deve derrubar a resposta
                log.debug("mcp_close_error", exc_info=True)
        self._stack = self._session = None

    async def list_tools(self) -> list[ToolSpec]:
        assert self._session is not None
        result = await self._session.list_tools()
        specs = []
        for t in result.tools:
            nome = (self.prefix + re.sub(r"[^a-zA-Z0-9_-]", "_", t.name))[:64]
            self._nomes[nome] = t.name
            specs.append(
                ToolSpec(
                    name=nome,
                    description=(t.description or t.name)[:1024],
                    input_schema=getattr(t, "input_schema", None) or {"type": "object", "properties": {}},
                )
            )
        return specs

    async def call(self, name: str, args: dict[str, Any], ctx: Context) -> ToolResult:
        assert self._session is not None
        tool = self._nomes.get(name) or name.removeprefix(self.prefix)
        try:
            result = await self._chamar(tool, args)
        except Exception as e:
            log.warning("mcp_tool_error", extra={"domain": self.name, "tool": tool, "error": repr(e)})
            return ToolResult(text=f"Erro ao chamar {tool} no {self.origem}: {e}", is_error=True)
        parts = [getattr(c, "text", "") for c in getattr(result, "content", []) or []]
        text = "\n".join(p for p in parts if p).strip()
        structured = getattr(result, "structured_content", None)
        if not text and structured:
            text = str(structured)
        return ToolResult(text=text, is_error=bool(getattr(result, "is_error", False)))

    async def extra_context(self) -> str:
        """Prompt padrão do servidor, se houver (o HA explica as tools expostas). Opcional."""
        assert self._session is not None
        try:
            prompts = await self._session.list_prompts()
            if not prompts.prompts:
                return ""
            got = await self._session.get_prompt(prompts.prompts[0].name)
            texts = [getattr(m.content, "text", "") for m in getattr(got, "messages", []) or []]
            return "\n".join(t for t in texts if t).strip()
        except Exception:
            log.debug("mcp_prompt_unavailable", extra={"domain": self.name}, exc_info=True)
            return ""
