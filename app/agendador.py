"""Lembretes, alarmes e ações da casa marcados para depois.

"Me lembra de tirar a roupa da máquina daqui a 10 minutos", "liga o ar do quarto
às 22h", "me acorda amanhã às 7". O assistente grava o pedido pela tool
lembretes__agendar e o Agendador entrega na hora certa.

Desempenho: o agendador não fica consultando o banco. Ele guarda em memória só a
hora do próximo agendamento e dorme até ela (acordando no máximo a cada minuto para
conferir o relógio, sem ir ao banco, porque o Mac mini pode dormir e o relógio pular).
O banco só é consultado quando essa hora chega, quando o app sobe ou quando um
agendamento é criado ou cancelado. Todas essas consultas usam o índice parcial
`ix_agendamentos_pendentes`, que só contém os pendentes: o histórico de feitos pode
crescer à vontade sem deixar nada mais lento.

Na hora:
- lembrete: manda o recado no Telegram da pessoa e/ou anuncia nos alto-falantes da casa
  (assist_satellite.announce do Home Assistant, como o BOX-3).
- ação: o assistente executa a instrução guardada, com as tools da casa, como se a
  pessoa tivesse pedido agora, e avisa o resultado no Telegram.
"""

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable
from zoneinfo import ZoneInfo

import httpx2
from sqlalchemy import delete, func, literal_column, select, update

from app.contracts import Context, ToolResult, ToolSpec
from app.db import Agendamento, Database

log = logging.getLogger(__name__)

DIAS = ["seg", "ter", "qua", "qui", "sex", "sab", "dom"]
DIAS_EXTENSO = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]
ONDE = ("telegram", "casa", "ambos")
TIPOS = ("lembrete", "alarme", "acao")
# O relógio é conferido pelo menos a cada minuto (só em memória, sem banco).
CONFERIR_S = 60.0
LOTE = 50
MAX_FUTURO = timedelta(days=400)
GUARDAR_HISTORICO = timedelta(days=90)
# "pendente" vai escrito na consulta, e não como parâmetro: o Postgres só usa um índice
# parcial quando consegue provar que a consulta cabe nele, e com parâmetro ($1) o plano
# genérico de um prepared statement (asyncpg) não prova. Literal, o índice vale sempre.
PENDENTE = Agendamento.status == literal_column("'pendente'")


def _utc(d: datetime) -> datetime:
    # O SQLite devolve datas sem fuso; o que gravamos é sempre UTC.
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def proxima_repeticao(depois_de: datetime, hora_local: datetime, dias: list[int], tz: ZoneInfo) -> datetime:
    """Próxima data, depois de `depois_de`, num dos `dias` da semana, no mesmo horário
    local de `hora_local`. Mantém o horário certo mesmo com mudança de fuso."""
    base = depois_de.astimezone(tz)
    h = hora_local.astimezone(tz)
    for i in range(0, 8):
        d = (base + timedelta(days=i)).date()
        if d.weekday() not in dias:
            continue
        c = datetime(d.year, d.month, d.day, h.hour, h.minute, tzinfo=tz)
        if c > depois_de:
            return c.astimezone(timezone.utc)
    raise ValueError("Sem dia para repetir.")


class AnuncioCasa:
    """Fala um texto nos satélites de voz do Home Assistant (assist_satellite.announce)."""

    def __init__(
        self, ha_url: str, token: str, satelites: list[str] | None = None, transport=None,
        som_alarme: Callable[[], str | None] | None = None,
    ) -> None:
        self.base = ha_url.rstrip("/")
        self.token = token
        self.satelites = satelites or []
        self.transport = transport
        # URL do som do alarme que o HA consegue baixar (/sons/alarme.wav deste serviço).
        self.som_alarme = som_alarme

    async def anunciar(self, texto: str, alarme: bool = False) -> list[str]:
        """Fala `texto`. Com `alarme`: fala, toca o alarme e fala de novo. Sem a URL do
        som, repete o texto com o toque padrão do HA antes de cada vez."""
        if not self.token:
            raise RuntimeError("HA_TOKEN não configurado.")
        headers = {"Authorization": f"Bearer {self.token}"}
        # O HA só responde quando o anúncio termina de tocar.
        async with httpx2.AsyncClient(timeout=90, transport=self.transport) as client:
            alvos = self.satelites
            if not alvos:
                r = await client.get(self.base + "/api/states", headers=headers)
                r.raise_for_status()
                alvos = [e["entity_id"] for e in r.json() if e.get("entity_id", "").startswith("assist_satellite.")]
            if not alvos:
                raise RuntimeError("Nenhum alto-falante (assist_satellite) no Home Assistant.")

            async def anuncio(**dados: Any) -> None:
                r = await client.post(
                    self.base + "/api/services/assist_satellite/announce",
                    headers=headers,
                    json={"entity_id": alvos, **dados},
                )
                r.raise_for_status()

            if not alarme:
                await anuncio(message=texto)
                return alvos
            som = self.som_alarme() if self.som_alarme else None
            await anuncio(message=texto)
            if som:
                await anuncio(media_id=som, preannounce=False)
                await anuncio(message=texto, preannounce=False)
            else:
                for _ in range(2):
                    await anuncio(message=texto)
        return alvos


@dataclass
class Entrega:
    """Por onde o agendador fala com as pessoas. Cada parte é opcional."""

    # (pessoa, texto) -> manda no Telegram. Erro se a pessoa não tiver Telegram.
    telegram: Callable[[str, str], Awaitable[Any]] | None = None
    # pessoa -> tem Telegram?
    tem_telegram: Callable[[str], bool] | None = None
    casa: AnuncioCasa | None = None


class Agendador:
    def __init__(
        self,
        db: Database,
        tz: str,
        entrega: Entrega,
        executar: Callable[[int, str | None, str], Awaitable[str]] | None = None,
        atraso_max_min: int = 30,
        agora: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self.db = db
        self.tz = ZoneInfo(tz)
        self.entrega = entrega
        # (user_id, pessoa, instrução) -> texto do que foi feito. É o orquestrador.
        self.executar = executar
        self.atraso_max = timedelta(minutes=atraso_max_min)
        self.agora = agora
        self._proximo: datetime | None = None
        self._recarregar = True
        self._acordar = asyncio.Event()
        self._tarefas: set[asyncio.Task] = set()

    # ---- criação, consulta e cancelamento (usados pela tool) ----

    async def criar(
        self, *, user_id: int, pessoa: str | None, canal: str, tipo: str, texto: str, onde: str,
        quando: datetime, repetir: list[int] | None = None,
    ) -> Agendamento:
        async with self.db.sessionmaker() as s:
            a = Agendamento(
                user_id=user_id, pessoa=pessoa, canal=canal, tipo=tipo, texto=texto, onde=onde,
                quando=quando.astimezone(timezone.utc), repetir=sorted(set(repetir or [])),
            )
            s.add(a)
            await s.commit()
        log.info("agendado", extra={"id": a.id, "tipo": tipo, "quando": a.quando.isoformat(), "pessoa": pessoa})
        # Sem ir ao banco: se este vem antes do próximo conhecido, passa a ser o próximo.
        if not self._recarregar and (self._proximo is None or a.quando < self._proximo):
            self._proximo = a.quando
        self._acordar.set()
        return a

    async def pendentes(self, pessoa: str | None = None) -> list[Agendamento]:
        async with self.db.sessionmaker() as s:
            q = select(Agendamento).where(PENDENTE)
            if pessoa:
                q = q.where(Agendamento.pessoa == pessoa)
            return list(await s.scalars(q.order_by(Agendamento.quando).limit(LOTE)))

    async def cancelar(self, ids: list[int], pessoa: str | None = None) -> list[int]:
        async with self.db.sessionmaker() as s:
            q = update(Agendamento).where(Agendamento.id.in_(ids), PENDENTE)
            if pessoa:
                q = q.where(Agendamento.pessoa == pessoa)
            feitos = list(await s.scalars(q.values(status="cancelado").returning(Agendamento.id)))
            await s.commit()
        if feitos:
            # O cancelado pode ser o próximo: na próxima volta relê o mínimo (pelo índice).
            self._recarregar = True
            self._acordar.set()
        return feitos

    # ---- laço ----

    async def iniciar(self) -> None:
        """Arruma o que ficou do último desligamento. Roda uma vez, ao subir."""
        async with self.db.sessionmaker() as s:
            # Caiu no meio da execução: não sabemos se terminou, então não repete.
            await s.execute(
                update(Agendamento)
                .where(Agendamento.status == "executando")
                .values(status="falhou", resultado="O orquestrador reiniciou durante a execução.")
            )
            await s.execute(
                delete(Agendamento).where(
                    Agendamento.status.in_(["feito", "falhou", "perdido", "cancelado"]),
                    Agendamento.criado_em < self.agora() - GUARDAR_HISTORICO,
                )
            )
            await s.commit()

    async def rodar(self) -> None:
        """Roda até ser cancelado."""
        try:
            await self.iniciar()
        except Exception:
            log.exception("agendador_iniciar_falhou")
        log.info("agendador_iniciado")
        while True:
            try:
                await self.passo()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("agendador_falhou")
                self._recarregar = True
                await asyncio.sleep(5)

    async def passo(self) -> None:
        """Uma volta do laço: executa o que venceu ou dorme até o próximo."""
        if self._recarregar:
            await self.ler_proximo()
        agora = self.agora()
        if self._proximo is not None and self._proximo <= agora:
            await self.executar_vencidos(agora)
            return
        # Sem nada pendente, dorme até alguém agendar; senão até a hora (ou 1 minuto).
        espera = None if self._proximo is None else min((self._proximo - agora).total_seconds(), CONFERIR_S)
        self._acordar.clear()
        try:
            await asyncio.wait_for(self._acordar.wait(), timeout=espera)
        except TimeoutError:
            pass

    async def ler_proximo(self) -> None:
        """A hora do próximo pendente. Pelo índice parcial: lê uma entrada só."""
        self._recarregar = False
        async with self.db.sessionmaker() as s:
            m = await s.scalar(select(func.min(Agendamento.quando)).where(PENDENTE))
        self._proximo = _utc(m) if m else None

    async def executar_vencidos(self, agora: datetime) -> None:
        async with self.db.sessionmaker() as s:
            vencidos = list(
                await s.scalars(
                    select(Agendamento)
                    .where(PENDENTE, Agendamento.quando <= agora)
                    .order_by(Agendamento.quando)
                    .limit(LOTE)
                )
            )
            ids = [a.id for a in vencidos]
            if ids:
                await s.execute(update(Agendamento).where(Agendamento.id.in_(ids)).values(status="executando"))
                await s.commit()
        self._recarregar = True
        for a in vencidos:
            # Em paralelo: uma ação lenta da casa não atrasa um lembrete.
            t = asyncio.create_task(self._executar(a, agora))
            self._tarefas.add(t)
            t.add_done_callback(self._tarefas.discard)

    async def aguardar_execucoes(self) -> None:
        """Para os testes: espera as execuções em andamento."""
        while self._tarefas:
            await asyncio.gather(*list(self._tarefas), return_exceptions=True)

    async def _executar(self, a: Agendamento, agora: datetime) -> None:
        quando = _utc(a.quando)
        atraso = agora - quando
        try:
            if atraso > self.atraso_max:
                status, resultado = await self._perdido(a, quando)
            elif a.tipo == "acao":
                status, resultado = await self._acao(a)
            else:
                status, resultado = await self._lembrete(a)
        except Exception as e:
            log.exception("agendamento_falhou", extra={"id": a.id})
            status, resultado = "falhou", f"Erro: {type(e).__name__}: {e}"
        valores: dict[str, Any] = {"status": status, "resultado": resultado[:4000], "executado_em": self.agora()}
        if a.repetir:
            # Repetição: a mesma linha volta a ficar pendente para a próxima vez.
            valores["status"] = "pendente"
            valores["quando"] = proxima_repeticao(max(agora, quando), quando, a.repetir, self.tz)
        async with self.db.sessionmaker() as s:
            await s.execute(update(Agendamento).where(Agendamento.id == a.id).values(**valores))
            await s.commit()
        log.info("agendamento_executado", extra={"id": a.id, "tipo": a.tipo, "status": status})
        if a.repetir:
            self._recarregar = True
            self._acordar.set()

    async def _lembrete(self, a: Agendamento) -> tuple[str, str]:
        return await self._entregar(a, a.texto.strip(), "⏰ ", alarme=a.tipo == "alarme")

    async def _entregar(
        self, a: Agendamento, texto: str, prefixo_telegram: str = "", alarme: bool = False
    ) -> tuple[str, str]:
        """Fala em casa e/ou manda no Telegram, conforme `a.onde`, com plano B no outro."""
        feitos, erros = [], []
        onde = a.onde
        if onde in ("telegram", "ambos") and not self._tem_telegram(a.pessoa):
            onde = "casa"  # sem Telegram, fala em casa
        if onde in ("casa", "ambos"):
            try:
                if not self.entrega.casa:
                    raise RuntimeError("anúncio em casa não configurado")
                await self.entrega.casa.anunciar(texto, alarme=alarme)
                feitos.append("casa")
            except Exception as e:
                erros.append(f"casa: {e}")
                if onde == "casa" and self._tem_telegram(a.pessoa):
                    onde = "telegram"  # o alto-falante falhou: avisa no celular
        if onde in ("telegram", "ambos"):
            try:
                await self.entrega.telegram(a.pessoa, f"{prefixo_telegram}{texto}")
                feitos.append("telegram")
            except Exception as e:
                erros.append(f"telegram: {e}")
        if not feitos:
            return "falhou", "Não consegui avisar. " + "; ".join(erros)
        return "feito", "Avisado por " + " e ".join(feitos) + (f" (falhas: {'; '.join(erros)})" if erros else "")

    async def _acao(self, a: Agendamento) -> tuple[str, str]:
        if self.executar is None:
            return "falhou", "Execução de ações não configurada."
        resposta = (await self.executar(a.user_id, a.pessoa, a.texto)).strip() or "Feito."
        # O resultado volta pelo mesmo caminho do pedido: pela voz, falado em casa.
        if a.onde == "telegram":
            # Só a resposta: a instrução guardada é para o assistente, não para a pessoa.
            await self._avisar(a, resposta)
        else:
            await self._entregar(a, resposta)
        return "feito", resposta

    async def _perdido(self, a: Agendamento, quando: datetime) -> tuple[str, str]:
        hora = self._hora(quando)
        if a.repetir:
            # Uma repetição perdida (ex.: o despertador de ontem) não vale mais: segue para a próxima.
            return "perdido", f"Pulado: era para {hora} e o orquestrador estava fora."
        if a.tipo == "acao":
            # Ligar o ar horas depois pode ser pior do que não ligar: não executa.
            msg = f"Não fiz a ação agendada para {hora} porque eu estava fora do ar: {a.texto}"
        else:
            msg = f"Lembrete atrasado (era para {hora}; eu estava fora do ar): {a.texto}"
        if not await self._avisar(a, msg):
            return "perdido", "Atrasado e sem Telegram para avisar."
        return ("perdido" if a.tipo == "acao" else "feito"), msg

    async def _avisar(self, a: Agendamento, texto: str) -> bool:
        if not self._tem_telegram(a.pessoa):
            return False
        try:
            await self.entrega.telegram(a.pessoa, texto)
            return True
        except Exception as e:
            log.warning("agendador_aviso_falhou", extra={"id": a.id, "error": str(e)})
            return False

    def _tem_telegram(self, pessoa: str | None) -> bool:
        return bool(pessoa and self.entrega.telegram and self.entrega.tem_telegram and self.entrega.tem_telegram(pessoa))

    def _hora(self, d: datetime) -> str:
        local = d.astimezone(self.tz)
        hoje = self.agora().astimezone(self.tz).date()
        if local.date() == hoje:
            dia = "hoje"
        elif local.date() == hoje + timedelta(days=1):
            dia = "amanhã"
        else:
            dia = f"{DIAS_EXTENSO[local.weekday()]}, {local:%d/%m}"
        return f"{dia} às {local:%H:%M}"

    def descrever(self, a: Agendamento) -> str:
        o = {"lembrete": "lembrete", "alarme": "alarme"}.get(a.tipo, "ação")
        rep = ""
        if a.repetir:
            rep = " (repete: todos os dias)" if len(a.repetir) == 7 else " (repete: " + ", ".join(DIAS[d] for d in a.repetir) + ")"
        para = f" para {a.pessoa}" if a.pessoa else ""
        return f"#{a.id} {o}{para}, {self._hora(_utc(a.quando))}{rep}, por {a.onde}: {a.texto}"


class LembretesDomain:
    """Tools para o assistente agendar, listar e cancelar lembretes e ações."""

    name = "lembretes"
    instructions = (
        "Domínio lembretes: você consegue fazer coisas depois. Use lembretes__agendar para "
        "\"me lembra de X daqui a 10 minutos\", \"me acorda amanhã às 7\" (alarme) ou para uma "
        "ação da casa no futuro, como \"liga o ar daqui a 10 minutos\" (tipo acao). Para tempo "
        "relativo use em_minutos; para um horário use data_hora no horário local (se o dia não foi "
        "dito, use hoje; se a tool disser que já passou, use amanhã). Numa ação, "
        "escreva em texto a instrução completa e sem ambiguidade, como você mesmo vai lê-la na "
        "hora (ex.: \"Ligue o ar-condicionado do quarto em 23 graus\"); se não estiver claro qual "
        "aparelho, pergunte antes de agendar. Não execute a ação agora. Num lembrete, texto é o "
        "recado pronto para a pessoa ouvir ou ler. Timer, alarme e despertador usam tipo alarme (toca um som de alarme em casa); despertador de todo dia usa repetir. Regra do timer: quando a mensagem inteira for só "
        "um tempo, sem mais nada e sem ser resposta a uma pergunta sua, agende na hora, sem "
        "perguntar nada. Uma duração (\"10 minutos\", \"meia hora\") é um timer: alarme com "
        "em_minutos e texto \"O timer de 10 minutos acabou.\". Um horário (\"6h30 da tarde\", "
        "\"às 7\") é um alarme: tipo alarme com data_hora nesse horário e texto \"Alarme das 18:30.\". "
        "Confirme só com \"Timer de 10 minutos marcado.\" ou \"Alarme marcado para 18:30.\". Depois de agendar, confirme numa frase curta com "
        "o horário que a tool devolveu. Para ver ou desmarcar, use lembretes__listar e "
        "lembretes__cancelar. Canal: por padrão o aviso sai pelo mesmo canal do pedido (pedido "
        "pela voz é falado nos alto-falantes; pelo Telegram, vai no Telegram). Por isso omita "
        "onde, a não ser que a pessoa peça outro canal com todas as letras (\"me lembra no "
        "Telegram\", \"me avisa pelo alto-falante\", \"nos dois\"). Ainda não dá para esperar um evento (\"quando a máquina terminar\"), "
        "só horário."
    )

    def __init__(self, agendador: Agendador) -> None:
        self.ag = agendador

    async def __aenter__(self) -> "LembretesDomain":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def extra_context(self) -> str:
        return ""

    async def list_tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name="lembretes__agendar",
                description=(
                    "Agenda um lembrete/alarme ou uma ação da casa para depois. Informe em_minutos "
                    "OU data_hora. Devolve o número e o horário confirmado."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "tipo": {"type": "string", "enum": list(TIPOS), "description": "lembrete (avisar alguém), alarme (timer ou despertador: avisa com toque de alarme) ou acao (fazer algo na casa)."},
                        "texto": {"type": "string", "description": "Lembrete: o recado. Ação: a instrução completa a executar."},
                        "em_minutos": {"type": "number", "description": "Daqui a quantos minutos (ex.: 10; 2 horas = 120)."},
                        "data_hora": {"type": "string", "description": "Horário local, AAAA-MM-DDTHH:MM (ex.: 2026-12-10T07:00)."},
                        "onde": {
                            "type": "string",
                            "enum": list(ONDE),
                            "description": (
                                "Só se a pessoa pedir outro canal explicitamente: telegram (celular), casa "
                                "(alto-falantes) ou ambos. Omitido = o mesmo canal em que ela pediu."
                            ),
                        },
                        "pessoa": {"type": "string", "description": "Para quem é, se não for quem está pedindo."},
                        "repetir": {
                            "type": "array",
                            "items": {"type": "string", "enum": DIAS},
                            "description": "Dias da semana para repetir no mesmo horário (ex.: todos os dias úteis). Omitir = uma vez.",
                        },
                    },
                    "required": ["tipo", "texto"],
                },
            ),
            ToolSpec(
                name="lembretes__listar",
                description="Lista os lembretes e ações agendados que ainda vão acontecer.",
                input_schema={"type": "object", "properties": {}},
            ),
            ToolSpec(
                name="lembretes__cancelar",
                description="Cancela agendamentos pelos números (veja com lembretes__listar).",
                input_schema={
                    "type": "object",
                    "properties": {"ids": {"type": "array", "items": {"type": "integer"}}},
                    "required": ["ids"],
                },
            ),
        ]

    async def call(self, name: str, args: dict[str, Any], ctx: Context) -> ToolResult:
        try:
            if name == "lembretes__agendar":
                return await self._agendar(args, ctx)
            if name == "lembretes__listar":
                itens = await self.ag.pendentes(ctx.pessoa)
                if not itens:
                    return ToolResult(text="Nada agendado.")
                return ToolResult(text="\n".join(self.ag.descrever(a) for a in itens))
            if name == "lembretes__cancelar":
                ids = [int(i) for i in args.get("ids") or []]
                if not ids:
                    return ToolResult(text="Diga quais números cancelar.", is_error=True)
                feitos = await self.ag.cancelar(ids, ctx.pessoa)
                if not feitos:
                    return ToolResult(text="Nenhum desses está pendente.", is_error=True)
                return ToolResult(text="Cancelado: " + ", ".join(f"#{i}" for i in feitos) + ".")
        except ValueError as e:
            return ToolResult(text=str(e), is_error=True)
        return ToolResult(text=f"Tool desconhecida: {name}", is_error=True)

    async def _agendar(self, args: dict[str, Any], ctx: Context) -> ToolResult:
        tipo = str(args.get("tipo") or "lembrete")
        if tipo not in TIPOS:
            raise ValueError("tipo deve ser lembrete ou acao.")
        texto = str(args.get("texto") or "").strip()
        if not texto:
            raise ValueError("Falta o texto.")
        agora = self.ag.agora()
        if args.get("em_minutos") is not None:
            minutos = float(args["em_minutos"])
            if minutos <= 0:
                raise ValueError("em_minutos precisa ser maior que zero.")
            quando = agora + timedelta(minutes=minutos)
        elif args.get("data_hora"):
            try:
                d = datetime.fromisoformat(str(args["data_hora"]))
            except ValueError:
                raise ValueError("data_hora inválida; use AAAA-MM-DDTHH:MM.")
            quando = (d if d.tzinfo else d.replace(tzinfo=self.ag.tz)).astimezone(timezone.utc)
        else:
            raise ValueError("Informe em_minutos ou data_hora.")
        repetir = []
        for r in args.get("repetir") or []:
            if r not in DIAS:
                raise ValueError(f"Dia inválido em repetir: {r}.")
            repetir.append(DIAS.index(r))
        if repetir and quando.astimezone(self.ag.tz).weekday() not in repetir:
            quando = proxima_repeticao(quando, quando, repetir, self.ag.tz)
        if quando <= agora:
            if repetir:
                quando = proxima_repeticao(agora, quando, repetir, self.ag.tz)
            else:
                raise ValueError(f"Esse horário já passou (agora são {agora.astimezone(self.ag.tz):%H:%M}).")
        if quando - agora > MAX_FUTURO:
            raise ValueError("Longe demais: agende para no máximo um ano.")

        pessoa = str(args.get("pessoa") or "").strip() or ctx.pessoa
        onde = args.get("onde")
        if onde not in ONDE:
            # Padrão: o mesmo canal do pedido. Pela voz, fala em casa; por texto, no celular.
            onde = "casa" if ctx.channel == "ha" else "telegram"
        if tipo != "acao" and onde != "casa" and not self.ag._tem_telegram(pessoa):
            onde = "casa"
        a = await self.ag.criar(
            user_id=ctx.user_id, pessoa=pessoa, canal=ctx.channel, tipo=tipo, texto=texto, onde=onde,
            quando=quando, repetir=repetir,
        )
        return ToolResult(text="Agendado: " + self.ag.descrever(a))
