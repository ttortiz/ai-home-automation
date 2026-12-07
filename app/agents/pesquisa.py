"""Agente de pesquisa: responde perguntas gerais com busca na web.

O agente de entrada só o aciona quando o pedido sai da casa e precisa de
informação atual ou de mais raciocínio. Cada chamada é uma conversa nova, sem o
histórico do usuário: o agente de entrada passa na pergunta o contexto que importa.
"""

import logging
from typing import Any

from app.contracts import Context, LLMClient, LLMResponse, ToolResult, ToolSpec
from app.llm.anthropic_client import LLMError

log = logging.getLogger(__name__)

TOOL_NAME = "pesquisa__perguntar"
WEB_SEARCH = {"type": "web_search_20260318", "name": "web_search", "max_uses": 3}

SYSTEM = """Você é o agente de pesquisa de um assistente doméstico no Brasil. Outro agente \
te repassa uma pergunta do usuário e vai transformar sua resposta em fala.
Pesquise na web quando a resposta depender de informação atual (notícias, preços, horários, \
resultados, eventos) e responda direto do seu conhecimento quando não depender.
Responda em português do Brasil, em no máximo quatro frases curtas, sem listas, links, \
markdown nem citações de fonte. Se não encontrar a resposta, diga isso."""


class PesquisaAgent:
    name = "pesquisa"
    instructions = (
        "Agente de pesquisa: a tool pesquisa__perguntar repassa uma pergunta a um agente "
        "especialista com busca na web. Use para perguntas fora da casa que dependem de "
        "informação atual (notícias, trânsito, resultados, preços, horários de lojas) ou de "
        "pesquisa. Não use para conversa simples, contas ou conhecimento geral estável, que "
        "você mesmo responde. Ela demora alguns segundos, então só chame quando precisar. "
        "Repasse a resposta de forma curta, sem acrescentar fatos."
    )

    def __init__(self, llm: LLMClient, max_rounds: int = 4) -> None:
        self.llm = llm
        self.max_rounds = max_rounds

    async def __aenter__(self) -> "PesquisaAgent":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def list_tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name=TOOL_NAME,
                description=(
                    "Pergunta a um agente especialista com busca na web. Escreva a pergunta "
                    "completa, com o contexto necessário (cidade, datas, o que o usuário já disse)."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "pergunta": {
                            "type": "string",
                            "description": "A pergunta completa, em português.",
                        }
                    },
                    "required": ["pergunta"],
                    "additionalProperties": False,
                },
            )
        ]

    async def extra_context(self) -> str:
        return ""

    async def call(self, name: str, args: dict[str, Any], ctx: Context) -> ToolResult:
        question = str(args.get("pergunta") or "").strip()
        if name != TOOL_NAME or not question:
            return ToolResult(text="Pergunta vazia.", is_error=True)
        messages: list[dict[str, Any]] = [
            {"role": "user", "content": [{"type": "text", "text": question}]}
        ]
        usage: list[LLMResponse] = []
        resp: LLMResponse | None = None
        try:
            for _ in range(self.max_rounds):
                resp = await self.llm.complete(SYSTEM, messages, [])
                usage.append(resp)
                # A busca roda no servidor; se ele pausar o turno, é só continuar.
                if resp.stop_reason != "pause_turn":
                    break
                messages.append({"role": "assistant", "content": resp.content})
        except LLMError as e:
            return ToolResult(text=f"O agente de pesquisa falhou: {e}", is_error=True, usage=usage)
        text = resp.text if resp else ""
        if not text:
            return ToolResult(text="O agente de pesquisa não encontrou resposta.", is_error=True, usage=usage)
        return ToolResult(text=text, usage=usage)
