"""Canal Telegram: conversar com o assistente por texto, de qualquer lugar.

O bot usa long polling (getUpdates): o Mac mini pergunta ao Telegram se há mensagens
novas, então nada precisa ficar exposto à internet. Só conversa quem tem o ID do
Telegram em config/pessoal.yaml; qualquer outra pessoa recebe o próprio ID e mais
nada.

Também é por aqui que o assistente e o Home Assistant mandam notificações para o
celular de cada pessoa (ver Notificador).
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import httpx2
from sqlalchemy import func, select

from app.contracts import Context, InboundMessage, ToolResult, ToolSpec
from app.db import ChatSession, Message, resolve_user
from app.orchestrator import UnknownIdentity
from app.pessoal import ConfigPessoal, Pessoa, slug

log = logging.getLogger(__name__)

CANAL = "telegram"
LIMITE = 4096  # caracteres por mensagem no Telegram
POLL_S = 50  # long polling: o Telegram segura a conexão até chegar algo
NOVA = {"/start", "/nova", "/novo"}
DADOS = {"/dados", "/meusdados"}


def partes(texto: str, limite: int = LIMITE) -> list[str]:
    """Quebra textos longos em mensagens, de preferência numa quebra de linha."""
    out = []
    while len(texto) > limite:
        corte = texto.rfind("\n", 0, limite)
        if corte < limite // 2:
            corte = texto.rfind(" ", 0, limite)
        if corte < limite // 2:
            corte = limite
        out.append(texto[:corte].rstrip())
        texto = texto[corte:].lstrip()
    if texto:
        out.append(texto)
    return out


class TelegramApi:
    """O mínimo da Bot API que o assistente usa."""

    def __init__(self, token: str, transport: httpx2.AsyncBaseTransport | None = None) -> None:
        self.base = f"https://api.telegram.org/bot{token}/"
        self.client = httpx2.AsyncClient(timeout=POLL_S + 15, transport=transport)
        self.username = ""  # preenchido por quem_sou() quando o bot sobe

    async def _call(self, metodo: str, **params: Any) -> Any:
        r = await self.client.post(self.base + metodo, json=params)
        data = r.json()
        if not data.get("ok"):
            # Nunca loga a URL: ela contém o token do bot.
            raise TelegramError(metodo, r.status_code, str(data.get("description", "")))
        return data.get("result")

    async def updates(self, offset: int | None, timeout: int = POLL_S) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"timeout": timeout, "allowed_updates": ["message"]}
        if offset is not None:
            params["offset"] = offset
        return await self._call("getUpdates", **params)

    async def enviar(self, chat_id: int, texto: str) -> None:
        # Texto puro: o Markdown do Telegram quebra com caracteres comuns em respostas.
        for parte in partes(texto):
            await self._call("sendMessage", chat_id=chat_id, text=parte)

    async def digitando(self, chat_id: int) -> None:
        await self._call("sendChatAction", chat_id=chat_id, action="typing")

    async def apagar(self, chat_id: int, message_id: int) -> None:
        await self._call("deleteMessage", chat_id=chat_id, message_id=message_id)

    async def quem_sou(self) -> str:
        me = await self._call("getMe")
        self.username = "@" + me["username"] if me.get("username") else ""
        return self.username

    async def sem_webhook(self) -> None:
        # getUpdates não funciona se o bot tiver um webhook configurado.
        await self._call("deleteWebhook")

    async def fechar(self) -> None:
        await self.client.aclose()


class TelegramError(Exception):
    def __init__(self, metodo: str, status: int, descricao: str) -> None:
        super().__init__(f"{metodo}: {status} {descricao}")
        self.status = status


@dataclass
class Sessao:
    id: str
    ultima: float


class TelegramChannel:
    def __init__(
        self, api: TelegramApi, orquestrador, pessoal: ConfigPessoal, db, sessao_min: int = 30,
        convites=None, ficha=None,
    ) -> None:
        self.api = api
        # Cadastro (app.cadastro): códigos para conectar o Telegram e o roteiro de dados.
        self.convites = convites
        self.ficha = ficha
        self.orquestrador = orquestrador
        self.pessoal = pessoal
        self.db = db
        self.sessao_s = sessao_min * 60
        self.sessoes: dict[int, Sessao] = {}
        self.travas: dict[int, asyncio.Lock] = {}
        self.tarefas: set[asyncio.Task] = set()

    async def rodar(self) -> None:
        """Laço de long polling. Roda até ser cancelado."""
        offset = None
        espera = 1.0
        try:
            await self.api.sem_webhook()
            await self.api.quem_sou()
        except Exception as e:
            log.warning("telegram_setup_failed", extra={"error": str(e)})
        log.info("telegram_started", extra={"bot": self.api.username})
        while True:
            try:
                updates = await self.api.updates(offset)
                espera = 1.0
            except asyncio.CancelledError:
                raise
            except Exception as e:
                # Sem internet, Telegram fora ou outro processo usando o mesmo bot (409).
                log.warning("telegram_poll_failed", extra={"error": str(e)})
                await asyncio.sleep(espera)
                espera = min(espera * 2, 60)
                continue
            for u in updates:
                offset = u["update_id"] + 1
                t = asyncio.create_task(self.tratar(u))
                self.tarefas.add(t)
                t.add_done_callback(self.tarefas.discard)

    async def tratar(self, update: dict[str, Any]) -> None:
        msg = update.get("message") or {}
        chat = msg.get("chat") or {}
        de = msg.get("from") or {}
        if chat.get("type") != "private" or "id" not in de:
            return  # grupos e canais ficam de fora
        chat_id, user_id = chat["id"], de["id"]
        try:
            pessoa = self.pessoal.por_telegram(user_id)
            if pessoa is None:
                await self._desconhecido(chat_id, user_id, (msg.get("text") or "").strip())
                return
            texto = (msg.get("text") or "").strip()
            if not texto:
                await self.api.enviar(chat_id, "Por enquanto eu só entendo mensagens de texto.")
                return
            async with self.travas.setdefault(chat_id, asyncio.Lock()):
                if self.ficha and texto.split()[0].split("@")[0].lower() in DADOS:
                    await self.api.enviar(chat_id, self.ficha.iniciar(chat_id, pessoa))
                elif self.ficha and self.ficha.ativo(chat_id):
                    # Roteiro de dados em andamento: a mensagem é a resposta, sem LLM.
                    r = await self.ficha.responder(chat_id, texto)
                    if r.apagar_mensagem and "message_id" in msg:
                        try:
                            await self.api.apagar(chat_id, msg["message_id"])
                        except Exception as e:
                            log.warning("telegram_delete_failed", extra={"error": str(e)})
                    await self.api.enviar(chat_id, r.texto)
                else:
                    await self._conversar(chat_id, user_id, pessoa, texto)
        except Exception:
            log.exception("telegram_handle_failed", extra={"telegram_id": user_id})
            try:
                await self.api.enviar(chat_id, "Tive um problema para responder agora. Tenta de novo daqui a pouco?")
            except Exception:
                pass

    async def _desconhecido(self, chat_id: int, user_id: int, texto: str) -> None:
        convite = self.convites.usar(texto) if self.convites else None
        if convite is None:
            log.warning("telegram_unknown_user", extra={"telegram_id": user_id})
            await self.api.enviar(
                chat_id,
                "Ainda não conheço você. Se está se cadastrando, diga ao alto-falante da casa "
                "\"Okay Nabu, conectar meu Telegram\" e mande aqui o código que ele falar. "
                f"(Seu ID do Telegram é {user_id}.)",
            )
            return
        self.pessoal.atualizar(convite.pid, {"telegram": user_id}, nome=convite.nome)
        log.info("telegram_conectado", extra={"pessoa": convite.pid, "telegram_id": user_id})
        texto = f"Oi, {convite.nome}! Seu Telegram está conectado. Agora você pode falar comigo por aqui."
        pessoa = self.pessoal.por_telegram(user_id)
        if self.ficha and pessoa:
            texto += "\n\n" + self.ficha.iniciar(chat_id, pessoa)
        await self.api.enviar(chat_id, texto)

    async def _conversar(self, chat_id: int, user_id: int, pessoa: Pessoa, texto: str) -> None:
        if texto.split()[0].split("@")[0].lower() in NOVA:
            # Id vazio: a próxima mensagem começa conversa nova, sem buscar a anterior no banco.
            self.sessoes[chat_id] = Sessao("", 0.0)
            await self.api.enviar(chat_id, f"Oi, {pessoa.nome}! Pode falar.")
            return

        agora = time.monotonic()
        s = self.sessoes.get(chat_id)
        if s is None:
            # Depois de reiniciar o orquestrador (um deploy), a conversa da memória se perde:
            # retoma a última do banco, se ela teve mensagem há menos de TELEGRAM_SESSAO_MIN.
            sessao = await self._sessao_do_banco(user_id)
        else:
            sessao = s.id if s.id and agora - s.ultima < self.sessao_s else None

        async def avisar(t: str) -> None:
            await self.api.enviar(chat_id, t)

        digitando = asyncio.create_task(self._digitando(chat_id))
        try:
            reply = await self.orquestrador.handle(
                InboundMessage(channel=CANAL, external_user_id=str(user_id), text=texto[:4000], session_id=sessao),
                on_text=avisar,
            )
        except UnknownIdentity:
            # Ex.: o nome no pessoal.yaml foi trocado e a identidade antiga é de outro usuário.
            log.error("telegram_identity_mismatch", extra={"telegram_id": user_id, "pessoa": pessoa.id})
            await self.api.enviar(chat_id, "Não consegui confirmar quem é você. Veja o log do orquestrador.")
            return
        finally:
            digitando.cancel()
        self.sessoes[chat_id] = Sessao(reply.session_id, time.monotonic())
        if reply.text and not reply.silencio:
            await self.api.enviar(chat_id, reply.text)

    async def _sessao_do_banco(self, user_id: int) -> str | None:
        sessionmaker = getattr(self.db, "sessionmaker", None)
        if sessionmaker is None:
            return None
        try:
            async with sessionmaker() as db:
                uid = await resolve_user(db, CANAL, str(user_id))
                if uid is None:
                    return None
                ultima = (
                    await db.execute(
                        select(ChatSession.id, func.max(Message.created_at).label("quando"))
                        .join(Message, Message.session_id == ChatSession.id)
                        .where(ChatSession.user_id == uid, ChatSession.channel == CANAL)
                        .group_by(ChatSession.id)
                        .order_by(func.max(Message.created_at).desc())
                        .limit(1)
                    )
                ).first()
        except Exception:
            log.warning("telegram_sessao_do_banco_falhou", exc_info=True)
            return None
        if ultima is None or ultima.quando is None:
            return None
        quando = ultima.quando if ultima.quando.tzinfo else ultima.quando.replace(tzinfo=timezone.utc)
        if (datetime.now(timezone.utc) - quando).total_seconds() >= self.sessao_s:
            return None
        log.info("telegram_sessao_retomada", extra={"session_id": ultima.id})
        return ultima.id

    async def _digitando(self, chat_id: int) -> None:
        # O "digitando..." some depois de 5 s; renova enquanto o assistente pensa.
        try:
            while True:
                await self.api.digitando(chat_id)
                await asyncio.sleep(4.5)
        except asyncio.CancelledError:
            raise
        except Exception:
            pass


class Notificador:
    """Manda mensagens no Telegram para as pessoas da casa, pelo nome."""

    def __init__(self, api: TelegramApi | None, pessoal: ConfigPessoal) -> None:
        self.api = api
        self.pessoal = pessoal

    def destinos(self) -> list[Pessoa]:
        return self.pessoal.com_telegram() if self.api else []

    async def enviar(self, pessoa: str, texto: str) -> list[str]:
        """Envia para uma pessoa (nome ou id do pessoal.yaml) ou "todos". Devolve
        para quem foi. Erro se a pessoa não tiver Telegram."""
        if self.api is None:
            raise LookupError("O Telegram não está configurado (TELEGRAM_BOT_TOKEN).")
        todos = self.destinos()
        if slug(pessoa) == "todos":
            alvo = todos
        else:
            p = self.pessoal.pessoa(pessoa)
            if p is None or p.telegram is None:
                nomes = ", ".join(x.nome for x in todos) or "ninguém"
                raise LookupError(f"Não sei mandar mensagem para '{pessoa}'. Com Telegram: {nomes}.")
            alvo = [p]
        if not alvo:
            raise LookupError("Ninguém tem Telegram no config/pessoal.yaml.")
        for p in alvo:
            await self.api.enviar(p.telegram, texto)
        log.info("notificacao_enviada", extra={"para": [p.id for p in alvo]})
        return [p.nome for p in alvo]


class NotificarDomain:
    """Tool para o assistente mandar mensagem no celular de alguém da casa."""

    name = "notificar"
    instructions = (
        "Domínio notificar: a tool notificar__enviar_mensagem manda uma mensagem no Telegram "
        "para alguém da casa (por exemplo, \"avisa a Leila que o jantar está pronto\" ou "
        "\"me manda essa receita no celular\"). Escreva a mensagem já pronta para a pessoa ler, "
        "dizendo de quem é o recado quando fizer sentido. Para avisar num horário futuro, use "
        "lembretes__agendar, não esta tool. Você ainda não consegue esperar um evento acontecer "
        "para avisar depois (\"me avisa quando a máquina terminar\"): diga isso e sugira uma "
        "automação no Home Assistant."
    )

    def __init__(self, notificador: Notificador) -> None:
        self.notificador = notificador

    async def __aenter__(self) -> "NotificarDomain":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def extra_context(self) -> str:
        return ""

    async def list_tools(self) -> list[ToolSpec]:
        # Nomes fixos na descrição (e não em enum), para a lista de tools não mudar
        # quando alguém entra no pessoal.yaml e o cache de prompt continuar valendo.
        return [
            ToolSpec(
                name="notificar__enviar_mensagem",
                description=(
                    "Envia uma mensagem de texto no Telegram para uma pessoa da casa, pelo nome, "
                    "ou para \"todos\". Quem está pedindo também pode ser o destino (\"me manda...\")."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "pessoa": {"type": "string", "description": "Nome da pessoa (ex.: Leila) ou \"todos\"."},
                        "texto": {"type": "string", "description": "A mensagem, pronta para ser lida."},
                    },
                    "required": ["pessoa", "texto"],
                },
            )
        ]

    async def call(self, name: str, args: dict[str, Any], ctx: Context) -> ToolResult:
        if name != "notificar__enviar_mensagem":
            return ToolResult(text=f"Tool desconhecida: {name}", is_error=True)
        texto = str(args.get("texto") or "").strip()
        if not texto:
            return ToolResult(text="A mensagem está vazia.", is_error=True)
        try:
            para = await self.notificador.enviar(str(args.get("pessoa") or ""), texto)
        except LookupError as e:
            return ToolResult(text=str(e), is_error=True)
        except Exception as e:
            return ToolResult(text=f"Não consegui enviar pelo Telegram: {type(e).__name__}", is_error=True)
        return ToolResult(text=f"Mensagem enviada para {', '.join(para)}.")
