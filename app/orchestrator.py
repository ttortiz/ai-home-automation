"""Orquestrador: o agente de entrada.

Um laço de LLM (modelo rápido) com as tools de todos os domínios ativos. Pedidos da
casa se resolvem direto pelas tools do HA; agentes especialistas, como o de
pesquisa, também aparecem como tools e só são acionados quando o pedido sai da casa.
"""

import asyncio
import logging
import time
from contextlib import AsyncExitStack
from datetime import date
from typing import Any, Awaitable, Callable

from sqlalchemy import select

from app.contracts import ActionLog, Context, InboundMessage, LLMClient, LLMResponse, Reply, ToolCall, ToolProvider, ToolResult, ToolSpec
from app.db import Action, ChatSession, Database, Message, User, resolve_user
from app.llm.anthropic_client import LLMError
from app.turns import CONTINUE_TEXT, confirmacao_direta, is_cut_off, is_stop, strip_offer

log = logging.getLogger(__name__)

CANAL_AGENDADOR = "agendador"
SEM_NO_AGENDADOR = frozenset({"lembretes", "voz", "cadastro"})

WEEKDAYS = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]


class UnknownIdentity(Exception):
    pass


class Orchestrator:
    def __init__(
        self,
        db: Database,
        llm: LLMClient,
        providers: Callable[[], list[ToolProvider]],
        config: dict[str, Any],
        max_rounds: int = 8,
        today: Callable[[], date] = date.today,
        version: str = "",
        cadastro=None,
        pessoal=None,
    ) -> None:
        self.db = db
        self.llm = llm
        self.providers = providers  # fábrica: uma instância nova por pedido
        self.config = config
        self.max_rounds = max_rounds
        self.today = today
        self.version = version
        # Cadastro de voz por conversa (app.agents.voz.CadastroVoz), se o serviço de voz estiver ligado.
        self.cadastro = cadastro
        # Integrações por pessoa (app.pessoal.ConfigPessoal), escolhidas por quem pede.
        self.pessoal = pessoal
        # Toda tool já vista, por nome, para declarar as que estão no histórico de uma
        # conversa mas não valem para quem pede agora (outra pessoa falou antes).
        self._specs: dict[str, ToolSpec] = {}
        # Últimas tools vistas por domínio. Se um domínio cair no meio de uma
        # conversa, o histórico ainda tem tool_use dele e a API exige que essas
        # tools continuem declaradas; as chamadas então voltam com erro.
        self._tool_cache: dict[str, list] = {}
        self._pessoal_versao: float | None = None

    async def handle(
        self, msg: InboundMessage, on_text: Callable[[str], Awaitable[None]] | None = None
    ) -> Reply:
        """Atende um pedido. `on_text` recebe falas intermediárias (por exemplo, o aviso
        de que vai pesquisar), para o canal falar enquanto o resto é processado."""
        start = time.monotonic()
        reply = await self._handle(msg, on_text)
        log.info(
            "request_done",
            extra={
                "session_id": reply.session_id,
                "falante": msg.falante,
                "duration_ms": int((time.monotonic() - start) * 1000),
                "tools": [a.tool for a in reply.actions],
            },
        )
        return reply

    async def _sincronizar_pessoas(self) -> None:
        """Quem mora na casa e por onde fala (web, Telegram) vem do pessoal.yaml, fora
        do Git. Quando o arquivo muda, os usuários e identidades novos vão para o banco,
        sem reiniciar. Identidades removidas do arquivo continuam no banco."""
        if not self.pessoal:
            return
        versao = self.pessoal.versao
        if versao is not None and versao != self._pessoal_versao:
            await self.db.seed_users(self.pessoal.usuarios())
            self._pessoal_versao = versao

    async def _handle(self, msg: InboundMessage, on_text=None) -> Reply:
        await self._sincronizar_pessoas()
        async with self.db.sessionmaker() as db:
            user_id = await resolve_user(db, msg.channel, msg.external_user_id)
            if user_id is None:
                raise UnknownIdentity(f"{msg.channel}:{msg.external_user_id}")

            chat = await db.get(ChatSession, msg.session_id) if msg.session_id else None
            if chat is None or chat.user_id != user_id:
                chat = ChatSession(user_id=user_id, channel=msg.channel)
                db.add(chat)
                await db.flush()
            ctx = Context(user_id=user_id, session_id=chat.id, channel=msg.channel, external_id=msg.external_user_id)

            if is_stop(msg.text):
                # Nada vai para o histórico: é como se a frase não tivesse sido dita.
                # Com `resposta_ao_parar` vazio, o canal fica em silêncio.
                await db.commit()
                if self.cadastro and self.cadastro.cancelar(chat.id):
                    return Reply(session_id=chat.id, text="Cadastro de voz cancelado.")
                log.info("stop_command", extra={"session_id": chat.id})
                ack = (self.config.get("resposta_ao_parar") or "").strip()
                return Reply(session_id=chat.id, text=ack, silencio=not ack)

            if self.cadastro and self.cadastro.ativo(chat.id):
                # Cadastro de voz em andamento: esta fala é a repetição de uma frase.
                # O roteiro é fixo, então não passa pelo LLM.
                passo = await self.cadastro.responder(chat.id, msg.voz_clip)
                db.add(Message(session_id=chat.id, role="user", content=[{"type": "text", "text": msg.text}]))
                db.add(Message(session_id=chat.id, role="assistant", content=[{"type": "text", "text": passo.texto}]))
                await db.commit()
                return Reply(session_id=chat.id, text=passo.texto, continuar=passo.continuar)

            rows = await db.scalars(select(Message).where(Message.session_id == chat.id).order_by(Message.id))
            history: list[dict[str, Any]] = [{"role": m.role, "content": m.content} for m in rows]
            if msg.falante:
                text = f"[Falando: {msg.falante}] {msg.text}"
            elif msg.falante == "":
                # A identificação rodou e não reconheceu: o LLM não pode deduzir quem é
                # pelo histórico, onde outra pessoa pode ter falado antes.
                text = f"[Falando: voz não reconhecida] {msg.text}"
            else:
                text = msg.text
            user_msg = {"role": "user", "content": [{"type": "text", "text": text}]}
            history.append(user_msg)
            db.add(Message(session_id=chat.id, role="user", content=user_msg["content"]))
            await db.commit()

            canal = (self.config.get("canais") or {}).get(msg.channel) or {}
            if canal.get("frase_cortada", True) and is_cut_off(msg.text):
                # Frase cortada: pede o resto sem gastar uma chamada ao LLM. O pedaço
                # seguinte chega nesta mesma conversa e o LLM junta as partes.
                db.add(Message(session_id=chat.id, role="assistant", content=[{"type": "text", "text": CONTINUE_TEXT}]))
                await db.commit()
                log.info("cut_off", extra={"session_id": chat.id})
                return Reply(session_id=chat.id, text=CONTINUE_TEXT)

            extra = []
            if self.pessoal:
                if msg.falante:
                    extra = self.pessoal.providers(msg.falante, identificado=True)
                    ctx.pessoa = self._nome_pessoa(msg.falante)
                elif msg.falante == "":
                    extra = self.pessoal.providers(None, identificado=False)
                else:
                    user = await db.get(User, user_id)
                    extra = self.pessoal.providers(user.name if user else None, identificado=True)
                    ctx.pessoa = self._nome_pessoa(user.name if user else None)

            text, actions, continuar = await self._responder(db, ctx, history, extra, canal, on_text)
            return Reply(session_id=chat.id, text=text, actions=actions, continuar=continuar)

    def _nome_pessoa(self, nome: str | None) -> str | None:
        if not self.pessoal or not nome:
            return None
        busca = getattr(self.pessoal, "pessoa", None)
        if busca is None:
            return nome
        p = busca(nome)
        return p.nome if p else None

    async def _responder(self, db, ctx, history, extra, canal, on_text=None, sem: set[str] = frozenset()):
        actions: list[ActionLog] = []
        async with AsyncExitStack() as stack:
            tools, owner, notes = await self._open_providers(stack, extra, sem)
            if canal.get("instrucoes"):
                notes.insert(0, str(canal["instrucoes"]).strip())
            tools = self._with_history_tools(tools, history)
            system = self._system_prompt(notes)
            text, continuar = await self._loop(db, ctx, system, history, tools, owner, actions, on_text)
        await db.commit()
        # Sem "Quer mais alguma coisa?" no fim: na voz, isso reabre o microfone à toa.
        return strip_offer(text), actions, continuar

    async def executar_agendado(self, user_id: int, pessoa: str | None, instrucao: str) -> str:
        """Executa uma ação que alguém agendou antes (app/agendador.py), numa conversa
        nova, com as tools de quem agendou. Devolve o que o assistente respondeu."""
        canal = (self.config.get("canais") or {}).get(CANAL_AGENDADOR) or {}
        async with self.db.sessionmaker() as db:
            chat = ChatSession(user_id=user_id, channel=CANAL_AGENDADOR)
            db.add(chat)
            await db.flush()
            ctx = Context(user_id=user_id, session_id=chat.id, channel=CANAL_AGENDADOR, pessoa=pessoa)
            quem = f" por {pessoa}" if pessoa else ""
            user_msg = {"role": "user", "content": [{"type": "text", "text": f"[Ação agendada{quem}] {instrucao}"}]}
            db.add(Message(session_id=chat.id, role="user", content=user_msg["content"]))
            await db.commit()
            extra = self.pessoal.providers(pessoa, identificado=True) if self.pessoal and pessoa else []
            # Sem agendar de novo (evita laço) e sem cadastros, que pedem conversa.
            text, actions, _ = await self._responder(db, ctx, [user_msg], extra, canal, sem=SEM_NO_AGENDADOR)
        log.info("agendado_executado", extra={"session_id": ctx.session_id, "tools": [a.tool for a in actions]})
        return text

    def _with_history_tools(self, tools: list[ToolSpec], history: list[dict[str, Any]]) -> list[ToolSpec]:
        """A API exige declaradas as tools usadas no histórico. Se a agenda do Thiago
        foi usada e agora quem fala é a Leila (ou alguém não reconhecido), as tools dele
        continuam declaradas, mas a chamada volta como indisponível."""
        declared = {t.name for t in tools}
        used = {
            b.get("name")
            for m in history if m["role"] == "assistant" and isinstance(m["content"], list)
            for b in m["content"] if isinstance(b, dict) and b.get("type") == "tool_use"
        }
        missing = sorted(n for n in used - declared if n)
        return tools + [
            self._specs.get(n) or ToolSpec(name=n, description="Indisponível agora.", input_schema={"type": "object"})
            for n in missing
        ]

    async def _open_providers(self, stack: AsyncExitStack, extra: list | None = None, sem: set[str] = frozenset()):
        tools, owner, notes = [], {}, []
        for provider in [*self.providers(), *(extra or [])]:
            if provider.name in sem:
                continue
            try:
                await stack.enter_async_context(provider)
                specs = await provider.list_tools()
                extra = await provider.extra_context()
            except Exception as e:
                log.warning("domain_unavailable", extra={"domain": provider.name, "error": repr(e)})
                notes.append(
                    f"O domínio '{provider.name}' está indisponível agora ({type(e).__name__}). "
                    "Se o pedido depender dele, diga isso claramente e não invente resultados."
                )
                tools.extend(self._tool_cache.get(provider.name, []))
                continue
            self._tool_cache[provider.name] = specs
            self._specs.update({t.name: t for t in specs})
            tools.extend(specs)
            owner.update({t.name: provider for t in specs})
            if provider.instructions:
                notes.append(provider.instructions.strip())
            if extra:
                notes.append(f"Contexto fornecido pelo domínio '{provider.name}':\n{extra}")
        return tools, owner, notes

    def _system_prompt(self, notes: list[str]) -> str:
        d = self.today()
        parts = [self.config.get("system", "").strip()]
        nomes = self.pessoal.nomes() if self.pessoal else []
        if nomes:
            parts.append("Moram na casa: " + ", ".join(nomes) + ".")
        parts.extend(notes)
        if self.version:
            parts.append(
                f"Sua versão (do orquestrador) é: {self.version}. Se perguntarem qual é a sua "
                "versão, diga exatamente essa versão, falando a data por extenso."
            )
        parts.append(f"Hoje é {WEEKDAYS[d.weekday()]}, {d.isoformat()}.")
        return "\n\n".join(p for p in parts if p)

    async def _loop(self, db, ctx, system, history, tools, owner, actions, on_text=None) -> tuple[str, bool]:
        last: LLMResponse | None = None
        warned = False
        for rodada in range(self.max_rounds):
            try:
                last = await self.llm.complete(system, history, tools)
            except LLMError as e:
                return f"Não consegui pensar na resposta agora: {e}", False
            if not last.content:
                # Recusa antes de qualquer saída: nada a guardar no histórico.
                break
            history.append({"role": "assistant", "content": last.content})
            db.add(
                Message(
                    session_id=ctx.session_id,
                    role="assistant",
                    content=last.content,
                    model=last.model,
                    input_tokens=last.input_tokens,
                    output_tokens=last.output_tokens,
                    cache_read_tokens=last.cache_read_tokens,
                    cache_write_tokens=last.cache_write_tokens,
                    cost_usd=self._cost(last),
                )
            )
            await db.commit()
            if not last.tool_calls:
                break
            if last.stop_reason != "tool_use":
                # Resposta cortada no meio de uma chamada: fecha cada tool_use com
                # um erro para o histórico continuar válido na próxima rodada.
                skipped = [(c, ToolResult(text="Não executado.", is_error=True)) for c in last.tool_calls]
                tool_msg = self.llm.tool_results_message(skipped)
                db.add(Message(session_id=ctx.session_id, role="user", content=tool_msg["content"]))
                await db.commit()
                break
            slow = any(getattr(owner.get(c.name), "slow", False) for c in last.tool_calls)
            notice = (self.config.get("aviso_pesquisa") or "").strip()
            if slow and notice and on_text and not warned:
                # Um especialista vai demorar: avisa antes, para a pessoa não ficar no silêncio.
                warned = True
                await on_text(notice)
            results = await asyncio.gather(*(self._run_tool(db, ctx, owner, c, actions) for c in last.tool_calls))
            tool_msg = self.llm.tool_results_message(list(zip(last.tool_calls, results)))
            history.append(tool_msg)
            db.add(Message(session_id=ctx.session_id, role="user", content=tool_msg["content"]))
            await db.commit()
            if rodada == 0 and (direta := confirmacao_direta(last.tool_calls, results)):
                # Ligar/desligar que o HA confirmou logo na primeira rodada: a frase sai
                # pronta, sem uma segunda chamada ao LLM só para escrevê-la (~1 s a menos).
                # Pedidos com mais passos ("desliga o ar e me diz a temperatura") costumam
                # vir com as tools juntas, e aí outra tool tira o atalho.
                db.add(Message(session_id=ctx.session_id, role="assistant", content=[{"type": "text", "text": direta}]))
                await db.commit()
                log.info("confirmacao_direta", extra={"session_id": ctx.session_id})
                return direta, False
            final = next((r for r in results if r.resposta_final), None)
            if final:
                # A tool já decidiu o que falar (ex.: primeira frase do cadastro de voz).
                db.add(Message(session_id=ctx.session_id, role="assistant", content=[{"type": "text", "text": final.resposta_final}]))
                await db.commit()
                return final.resposta_final, final.continuar
        else:
            return (last.text if last and last.text else "") or "Precisei de passos demais para esse pedido e parei.", False
        return (last.text if last else "") or "Pronto.", False

    async def _run_tool(self, db, ctx: Context, owner, call: ToolCall, actions: list[ActionLog]) -> ToolResult:
        provider = owner.get(call.name)
        start = time.monotonic()
        if provider is None:
            result = ToolResult(text=f"Tool indisponível agora: {call.name}", is_error=True)
        else:
            try:
                result = await provider.call(call.name, call.arguments, ctx)
            except Exception as e:
                result = ToolResult(text=f"Erro inesperado: {e}", is_error=True)
        ms = int((time.monotonic() - start) * 1000)
        if result.usage:
            log.info(
                "specialist_usage",
                extra={
                    "session_id": ctx.session_id,
                    "domain": provider.name if provider else "?",
                    "models": sorted({u.model for u in result.usage}),
                    "input_tokens": sum(u.input_tokens for u in result.usage),
                    "output_tokens": sum(u.output_tokens for u in result.usage),
                    "cost_usd": round(sum(self._cost(u) for u in result.usage), 6),
                },
            )
        entry = ActionLog(
            domain=provider.name if provider else "?",
            tool=call.name,
            arguments=call.arguments,
            status="error" if result.is_error else "ok",
            result=result.text[:4000],
            duration_ms=ms,
        )
        actions.append(entry)
        db.add(Action(session_id=ctx.session_id, user_id=ctx.user_id, channel=ctx.channel, **entry.model_dump()))
        log.info("action", extra={"session_id": ctx.session_id, **entry.model_dump(exclude={"result"})})
        return result

    def _cost(self, r: LLMResponse) -> float:
        p = (self.config.get("precos_usd_por_milhao") or {}).get(r.model) or {}
        if not p:
            return 0.0
        return (
            r.input_tokens * p.get("input", 0)
            + r.output_tokens * p.get("output", 0)
            + r.cache_read_tokens * p.get("cache_read", 0)
            + r.cache_write_tokens * p.get("cache_write", 0)
        ) / 1_000_000
