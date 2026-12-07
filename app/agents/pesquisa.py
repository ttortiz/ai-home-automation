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
Sempre faça pelo menos uma busca na web antes de responder, mesmo que ache que já sabe: a \
pessoa quer informação atualizada (versões de jogos, preços, horários, notícias, lojas). Dê \
preferência aos resultados mais recentes e, quando a data importar, diga de quando é a informação.
Responda em português do Brasil, em no máximo quatro frases curtas, sem listas, links, \
markdown nem citações de fonte. Se a busca não trouxer a resposta, diga isso."""

# Avisa o agente de entrada quando a resposta não veio de uma busca, para ele não
# dizer que pesquisou.
NO_SEARCH_NOTE = "(Atenção: esta resposta veio da memória do modelo, sem busca na web. Não diga que pesquisou.)"


class PesquisaAgent:
    name = "pesquisa"
    slow = True  # leva alguns segundos: o orquestrador avisa a pessoa antes
    instructions = (
        "Agente de pesquisa: a tool pesquisa__perguntar repassa uma pergunta a um agente "
        "especialista com busca na web. Use para perguntas fora da casa que dependem de "
        "informação atual (notícias, trânsito, resultados, preços, horários de lojas) ou de "
        "pesquisa. Não use para conversa simples, contas ou conhecimento geral estável, que "
        "você mesmo responde. Quando precisar, chame direto, sem perguntar antes se a pessoa "
        "quer que você pesquise. O sistema já avisa a pessoa que você está pesquisando, então "
        "não repita esse aviso. Repasse a resposta de forma curta, sem acrescentar fatos."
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
        searched = any(b.get("type") == "server_tool_use" for u in usage for b in u.content)
        if text and not searched:
            text = f"{text}\n{NO_SEARCH_NOTE}"
        if not text:
            return ToolResult(text="O agente de pesquisa não encontrou resposta.", is_error=True, usage=usage)
        return ToolResult(text=text, usage=usage)
