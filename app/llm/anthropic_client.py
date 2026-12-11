"""Adaptador do LLMClient para a API do Claude (SDK oficial `anthropic`)."""

import json
import logging
from typing import Any

import anthropic

from app.contracts import LLMResponse, ToolCall, ToolResult, ToolSpec

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Blocos de thinking ficam presos ao system prompt e às tools de quando foram
# gerados. O nosso prompt muda (data, versão, domínio fora do ar), então, em vez
# de recusar a conversa com 400, a API descarta os blocos antigos e segue.
THINKING_BINDING_BETA = "thinking-binding-controls-2026-08-01"
THINKING = {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}}
# Blocos que não podem ser reenviados quando aparecem antes de um bloco `fallback`.
_DROP_BEFORE_FALLBACK = {"thinking", "redacted_thinking", "tool_use"}


# Erro de credencial ausente do SDK (nome varia entre versões).
_CREDENTIALS_ERROR: type[Exception] = getattr(anthropic, "CredentialsError", LookupError)


class LLMError(RuntimeError):
    """Falha ao falar com o LLM, com mensagem já adequada para o usuário."""


def _echoable(content: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Prepara o conteúdo de uma resposta para ser reenviado no histórico.

    Sem fallback, tudo volta exatamente como veio. Se houve um fallback no meio
    da resposta, os blocos de thinking/tool_use anteriores ao último bloco
    `fallback` são omitidos e o próprio bloco fica onde estava.
    """
    last = max((i for i, b in enumerate(content) if b.get("type") == "fallback"), default=-1)
    if last < 0:
        return content
    return [
        b for i, b in enumerate(content) if i >= last or b.get("type") not in _DROP_BEFORE_FALLBACK
    ]


class AnthropicLLM:
    def __init__(
        self,
        model: str,
        effort: str = "low",
        max_tokens: int = 16000,
        use_fallbacks: bool = True,
        server_tools: list[dict[str, Any]] | None = None,
        client: anthropic.AsyncAnthropic | None = None,
    ) -> None:
        # Criado no primeiro uso: sem credencial o serviço ainda sobe e responde
        # com uma mensagem clara, em vez de falhar no startup.
        self._client = client
        self.model = model
        self.effort = effort
        self.max_tokens = max_tokens
        # O Haiku não tem fallback do lado do servidor: o parâmetro seria recusado.
        self.use_fallbacks = use_fallbacks and not model.startswith("claude-haiku")
        # Tools executadas pela própria Anthropic (ex.: web search), sempre depois
        # das tools dos domínios para não mudar o prefixo do cache.
        self.server_tools = list(server_tools or [])

    async def complete(
        self, system: str, messages: list[dict[str, Any]], tools: list[ToolSpec]
    ) -> LLMResponse:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": system,
            "messages": messages,
            "tools": [t.model_dump() for t in tools] + self.server_tools,
            "output_config": {"effort": self.effort},
            "thinking": THINKING,
            # 1 hora em vez de 5 minutos: na casa os pedidos vêm espaçados, e com 5 minutos
            # quase todo comando pagava de novo a gravação do prompt (~10 mil tokens).
            "cache_control": {"type": "ephemeral", "ttl": "1h"},
            "betas": [THINKING_BINDING_BETA],
        }
        if self.use_fallbacks:
            kwargs["betas"].append(FALLBACK_BETA)
            kwargs["fallbacks"] = "default"
        try:
            if self._client is None:
                # Sem argumentos o SDK lê ANTHROPIC_API_KEY (ou o login do `ant`).
                self._client = anthropic.AsyncAnthropic()
            resp = await self._client.beta.messages.create(**kwargs)
        except anthropic.AuthenticationError as e:
            raise LLMError("Chave da API do Claude inválida ou ausente.") from e
        except anthropic.PermissionDeniedError as e:
            raise LLMError("A chave da API do Claude não tem permissão para este modelo.") from e
        except anthropic.RateLimitError as e:
            raise LLMError("Limite de uso da API do Claude atingido. Tente de novo em instantes.") from e
        except anthropic.BadRequestError as e:
            log.error("llm_bad_request", extra={"detail": e.message})
            raise LLMError("O pedido ao Claude foi recusado pela API.") from e
        except anthropic.APIStatusError as e:
            raise LLMError(f"Erro na API do Claude ({e.status_code}).") from e
        except anthropic.APIConnectionError as e:
            raise LLMError("Sem conexão com a API do Claude.") from e
        except _CREDENTIALS_ERROR as e:
            raise LLMError("Chave da API do Claude inválida ou ausente.") from e
        except TypeError as e:
            # Sem ANTHROPIC_API_KEY (nem outra credencial) o SDK falha ao montar
            # os headers, antes de qualquer chamada, com um TypeError.
            if "authentication method" in str(e):
                raise LLMError("Chave da API do Claude inválida ou ausente.") from e
            raise

        dropped = getattr(resp, "input_transformations", None) or []
        if dropped:
            log.info("thinking_dropped", extra={"count": len(dropped), "model": resp.model})
        content = [b.model_dump(mode="json", exclude_none=True) for b in resp.content]
        text = "".join(b["text"] for b in content if b.get("type") == "text").strip()
        calls = [
            ToolCall(id=b["id"], name=b["name"], arguments=_as_dict(b.get("input")))
            for b in content
            if b.get("type") == "tool_use"
        ]
        if resp.stop_reason == "refusal":
            text = text or "Não posso ajudar com esse pedido."
        usage = resp.usage
        return LLMResponse(
            content=_echoable(content),
            stop_reason=resp.stop_reason or "",
            text=text,
            tool_calls=calls,
            input_tokens=usage.input_tokens or 0,
            output_tokens=usage.output_tokens or 0,
            cache_read_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
            cache_write_tokens=getattr(usage, "cache_creation_input_tokens", 0) or 0,
            model=resp.model,
        )

    def tool_results_message(self, results: list[tuple[ToolCall, ToolResult]]) -> dict[str, Any]:
        # Todos os resultados numa única mensagem, como a API espera.
        return {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": call.id,
                    "content": result.text or "(sem conteúdo)",
                    "is_error": result.is_error,
                }
                for call, result in results
            ],
        }


def _as_dict(value: Any) -> dict[str, Any]:
    # A entrada de tool pode vir com escapes diferentes; sempre tratar como JSON.
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}
