"""Contratos do núcleo: o que canais, domínios e provedores de LLM trocam entre si."""

from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import BaseModel, Field


class InboundMessage(BaseModel):
    """O que todo canal entrega ao núcleo."""

    channel: str = Field(examples=["web"])
    external_user_id: str = Field(examples=["fulano"])
    session_id: str | None = None
    text: str = Field(min_length=1, max_length=4000)
    # Quem falou, quando o canal sabe (identificação de voz do HA). Não muda a
    # identidade nem a conversa: só avisa o assistente com quem ele está falando.
    # "" quer dizer que a identificação rodou e não reconheceu a voz.
    falante: str | None = Field(default=None, max_length=60)
    # Gravação desta fala no serviço de voz, usada no cadastro de voz por conversa.
    voz_clip: str | None = Field(default=None, max_length=40)


class ActionLog(BaseModel):
    domain: str
    tool: str
    arguments: dict[str, Any]
    status: str  # "ok" | "error"
    result: str
    duration_ms: int


class Reply(BaseModel):
    """O que todo canal recebe de volta."""

    session_id: str
    text: str
    actions: list[ActionLog] = []
    # O usuário pediu para parar: o canal não deve falar nada.
    silencio: bool = False
    # O canal deve voltar a ouvir sem a palavra de ativação (ex.: cadastro de voz).
    continuar: bool = False


class ToolSpec(BaseModel):
    """Formato neutro de tool, que o adaptador do LLM traduz."""

    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass
class ToolResult:
    text: str
    is_error: bool = False
    # Chamadas de LLM feitas por um agente especialista para produzir o resultado,
    # para o custo entrar na conta do pedido.
    usage: list["LLMResponse"] = field(default_factory=list)
    # Quando preenchido, o orquestrador encerra o pedido e fala este texto exato,
    # sem passar de novo pelo LLM (ex.: a primeira frase do cadastro de voz).
    resposta_final: str | None = None
    continuar: bool = False


@dataclass
class Context:
    user_id: int
    session_id: str
    channel: str
    # Quem pediu, no canal (ex.: o ID do Telegram).
    external_id: str = ""
    # Nome da pessoa da casa que pediu (pessoal.yaml), quando se sabe: pela voz ou pelo
    # usuário do canal. Vazio quando a voz não foi reconhecida.
    pessoa: str | None = None


class ToolProvider(Protocol):
    """Um domínio de tools: a casa (MCP do HA) ou um agente especialista."""

    name: str
    instructions: str

    async def __aenter__(self) -> "ToolProvider": ...
    async def __aexit__(self, *exc: object) -> None: ...
    async def list_tools(self) -> list[ToolSpec]: ...
    async def call(self, name: str, args: dict[str, Any], ctx: Context) -> ToolResult: ...
    async def extra_context(self) -> str: ...


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMResponse:
    # Conteúdo no formato do provedor, guardado e reenviado sem alterações
    # (blocos de thinking precisam voltar exatamente como vieram).
    content: list[dict[str, Any]]
    stop_reason: str
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    model: str = ""


class LLMClient(Protocol):
    async def complete(
        self, system: str, messages: list[dict[str, Any]], tools: list[ToolSpec]
    ) -> LLMResponse: ...

    def tool_results_message(
        self, results: list[tuple[ToolCall, ToolResult]]
    ) -> dict[str, Any]: ...
