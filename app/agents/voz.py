"""Cadastro de voz conversando com o assistente.

A pessoa pede "quero cadastrar uma nova pessoa"; o agente de entrada pergunta o nome
e chama `voz__cadastrar_voz`. Daí em diante, nesta conversa, o orquestrador conduz um
roteiro fixo sem chamar o LLM: pede uma frase de cada vez, e a gravação de cada
resposta (que o HA identifica pelo `voz_clip`) vira uma amostra no serviço de voz.
"""

import logging
import re
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

import httpx2

from app.contracts import Context, ToolResult, ToolSpec

log = logging.getLogger(__name__)

# Frases variadas, de 3 a 5 segundos cada, com sons diferentes do português. Nenhuma
# é um comando da casa, para o HA não executar nada se tratar comandos localmente.
# Cada item é a frase ou (instrução de tom, frase). "Okay Nabu" em dois tons, a pedido
# do Thiago, porque é o que mais se fala para o BOX.
FRASES: list[str | tuple[str, str]] = [
    ("Em tom normal. ", "Okay Nabu, bom dia, tudo bem com você?"),
    "Hoje o dia está bonito e eu vou sair para caminhar no parque.",
    "Minha cor favorita é o azul, mas eu também gosto de verde.",
    "Amanhã cedo eu tenho uma reunião importante no escritório.",
    "No domingo a gente vai almoçar na casa da minha mãe.",
    "O cachorro do vizinho latiu a noite inteira sem parar.",
    "Lembra de comprar pão, leite, café e frutas no mercado.",
    "Eu gosto de assistir filmes de aventura com a família.",
    "Coloca uma música tranquila enquanto eu preparo o jantar.",
    ("Agora mais alto, como se estivesse do outro lado da sala. ", "Okay Nabu, cheguei em casa!"),
]
TENTATIVAS = 2  # por frase, antes de pular para a próxima
VALIDADE_S = 600  # um cadastro parado por mais tempo que isso é esquecido


def slug(nome: str) -> str:
    t = unicodedata.normalize("NFKD", nome.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:40]


class VozClient:
    """Fala com o serviço `voz` (identificação de quem fala)."""

    def __init__(self, url: str, token: str, timeout: float = 10.0) -> None:
        self.url = url.rstrip("/")
        self.headers = {"X-API-Key": token}
        self.timeout = timeout

    async def adicionar_gravacao(self, pessoa: str, nome: str, clip: str) -> int:
        async with httpx2.AsyncClient(timeout=self.timeout) as c:
            r = await c.post(f"{self.url}/v1/pessoas/{pessoa}/gravacoes/{clip}", params={"nome": nome}, headers=self.headers)
            r.raise_for_status()
            return r.json()["amostras"]

    async def renomear(self, pessoa: str, nome: str) -> None:
        async with httpx2.AsyncClient(timeout=self.timeout) as c:
            r = await c.post(f"{self.url}/v1/pessoas/{pessoa}/renomear", params={"nome": nome}, headers=self.headers)
            r.raise_for_status()

    async def pessoas(self) -> list[dict]:
        async with httpx2.AsyncClient(timeout=self.timeout) as c:
            r = await c.get(f"{self.url}/v1/pessoas", headers=self.headers)
            r.raise_for_status()
            return r.json()


@dataclass
class Estado:
    pessoa: str
    nome: str
    frase: int = 0
    tentativas: int = 0
    gravadas: int = 0
    quando: float = field(default_factory=time.monotonic)


@dataclass
class Passo:
    texto: str
    continuar: bool  # o canal deve voltar a ouvir sem a palavra de ativação


class CadastroVoz:
    """Roteiro do cadastro, por conversa. Fica em memória: se o orquestrador
    reiniciar no meio, as frases já gravadas continuam salvas no serviço de voz."""

    def __init__(self, cliente: VozClient, frases: list[str | tuple[str, str]] = FRASES) -> None:
        self.cliente = cliente
        self.frases = frases
        # Próximo passo depois da voz (ex.: conectar o Telegram), falado no fim do cadastro.
        self.ao_terminar: Callable[[str], Awaitable[str]] | None = None
        self._ativos: dict[str, Estado] = {}

    def ativo(self, session_id: str) -> bool:
        e = self._ativos.get(session_id)
        if e and time.monotonic() - e.quando > VALIDADE_S:
            del self._ativos[session_id]
            return False
        return e is not None

    def cancelar(self, session_id: str) -> bool:
        return self._ativos.pop(session_id, None) is not None

    def _pedir(self, e: Estado, prefixo: str = "") -> Passo:
        item = self.frases[e.frase]
        dica, frase = item if isinstance(item, tuple) else ("", item)
        return Passo(f"{prefixo}Frase {e.frase + 1} de {len(self.frases)}. {dica}Repita: {frase}", True)

    def iniciar(self, session_id: str, nome: str) -> Passo:
        e = Estado(pessoa=slug(nome), nome=nome.strip())
        self._ativos[session_id] = e
        log.info("cadastro_voz_inicio", extra={"session_id": session_id, "pessoa": e.pessoa})
        return self._pedir(
            e,
            f"Vamos cadastrar a voz de {e.nome}. {e.nome}, fale perto do alto-falante e repita "
            "cada frase depois que eu terminar. Para desistir, diga cancelar. ",
        )

    async def responder(self, session_id: str, clip: str | None) -> Passo:
        e = self._ativos[session_id]
        e.quando = time.monotonic()
        prefixo = ""
        if clip:
            try:
                await self.cliente.adicionar_gravacao(e.pessoa, e.nome, clip)
                e.gravadas += 1
                e.frase, e.tentativas = e.frase + 1, 0
            except Exception as err:
                log.warning("cadastro_voz_falhou", extra={"session_id": session_id, "error": repr(err)})
                clip = None
        if not clip:
            e.tentativas += 1
            if e.tentativas < TENTATIVAS:
                return self._pedir(e, "Não consegui gravar essa. Vamos de novo. ")
            e.frase, e.tentativas = e.frase + 1, 0
            prefixo = "Essa não deu, vamos para a próxima. "
        if e.frase < len(self.frases):
            return self._pedir(e, prefixo or "Ótimo. ")
        del self._ativos[session_id]
        log.info("cadastro_voz_fim", extra={"session_id": session_id, "pessoa": e.pessoa, "gravadas": e.gravadas})
        if e.gravadas < 3:
            return Passo(
                f"{prefixo}Só consegui gravar {e.gravadas} frases, é pouco para reconhecer {e.nome}. "
                "Confira se o serviço de voz está ligado e tente de novo.",
                False,
            )
        texto = f"{prefixo}Pronto! Gravei {e.gravadas} frases de {e.nome}. A partir de agora eu reconheço a voz de {e.nome}."
        if self.ao_terminar:
            try:
                texto += " " + (await self.ao_terminar(e.nome)).strip()
            except Exception as err:
                log.warning("cadastro_voz_proximo_passo_falhou", extra={"error": repr(err)})
        return Passo(texto.strip(), False)


class VozDomain:
    """Tools do cadastro de voz para o agente de entrada."""

    name = "voz"
    instructions = (
        "Domínio voz: o assistente reconhece quem está falando pela voz. Quando pedirem para "
        "cadastrar uma pessoa nova (ou recadastrar, ou melhorar o reconhecimento de alguém), "
        "pergunte o nome da pessoa se ainda não souber e chame voz__cadastrar_voz. O sistema "
        "conduz as frases sozinho a partir daí. Para saber quem já está cadastrado, use "
        "voz__pessoas_cadastradas. Se o nome de alguém estiver errado (por exemplo, a grafia), "
        "corrija com voz__corrigir_nome. A transcrição pode errar a grafia de nomes: ao começar "
        "um cadastro, diga o nome como entendeu para a pessoa poder corrigir depois."
    )

    def __init__(self, cadastro: CadastroVoz) -> None:
        self.cadastro = cadastro

    async def __aenter__(self) -> "VozDomain":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def extra_context(self) -> str:
        return ""

    async def list_tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name="voz__cadastrar_voz",
                description=(
                    "Começa o cadastro da voz de uma pessoa. O sistema pede, uma a uma, frases para "
                    "a pessoa repetir e grava a voz dela. Precisa do nome da pessoa."
                ),
                input_schema={
                    "type": "object",
                    "properties": {"nome": {"type": "string", "description": "Nome da pessoa, como ela é chamada."}},
                    "required": ["nome"],
                    "additionalProperties": False,
                },
            ),
            ToolSpec(
                name="voz__corrigir_nome",
                description="Corrige o nome de uma pessoa já cadastrada (por exemplo, Tiago para Thiago). As amostras de voz continuam.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "nome_atual": {"type": "string", "description": "Nome como está cadastrado hoje."},
                        "nome_correto": {"type": "string", "description": "Nome com a grafia certa."},
                    },
                    "required": ["nome_atual", "nome_correto"],
                    "additionalProperties": False,
                },
            ),
            ToolSpec(
                name="voz__pessoas_cadastradas",
                description="Lista quem tem a voz cadastrada e quantas amostras cada um tem.",
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            ),
        ]

    async def call(self, name: str, args: dict[str, Any], ctx: Context) -> ToolResult:
        if name == "voz__pessoas_cadastradas":
            try:
                pessoas = await self.cadastro.cliente.pessoas()
            except Exception as e:
                return ToolResult(text=f"Serviço de voz indisponível: {type(e).__name__}", is_error=True)
            if not pessoas:
                return ToolResult(text="Ninguém cadastrado ainda.")
            return ToolResult(text="; ".join(f"{p['nome']}: {p['amostras']} amostras" for p in pessoas))
        if name == "voz__corrigir_nome":
            atual, correto = str(args.get("nome_atual") or ""), str(args.get("nome_correto") or "").strip()
            if not slug(correto):
                return ToolResult(text="Falta o nome correto.", is_error=True)
            try:
                pessoas = await self.cadastro.cliente.pessoas()
                alvo = next((p for p in pessoas if p["id"] == slug(atual) or p["nome"].lower() == atual.strip().lower()), None)
                if alvo is None:
                    nomes = ", ".join(p["nome"] for p in pessoas) or "ninguém"
                    return ToolResult(text=f"Não achei {atual}. Cadastrados: {nomes}.", is_error=True)
                await self.cadastro.cliente.renomear(alvo["id"], correto)
            except Exception as e:
                return ToolResult(text=f"Serviço de voz indisponível: {type(e).__name__}", is_error=True)
            return ToolResult(text=f"Nome corrigido: {alvo['nome']} agora é {correto}.")
        if name == "voz__cadastrar_voz":
            nome = str(args.get("nome") or "").strip()
            if not slug(nome):
                return ToolResult(text="Falta o nome da pessoa. Pergunte o nome.", is_error=True)
            if ctx.channel != "ha":
                return ToolResult(
                    text="O cadastro de voz só funciona falando com o alto-falante (Home Assistant), não por texto. Explique isso.",
                    is_error=True,
                )
            passo = self.cadastro.iniciar(ctx.session_id, nome)
            return ToolResult(text=passo.texto, resposta_final=passo.texto, continuar=passo.continuar)
        return ToolResult(text=f"Tool desconhecida: {name}", is_error=True)
