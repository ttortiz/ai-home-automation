"""API HTTP do núcleo: /health, /v1/messages e a página de teste."""

import asyncio
import hmac
import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from app.agendador import Agendador, AnuncioCasa, Entrega, LembretesDomain
from app.agents.pesquisa import WEB_SEARCH, PesquisaAgent
from app.agents.voz import CadastroVoz, VozClient, VozDomain
from app.cadastro import CadastroDomain, Convites, Ficha
from app.channels.telegram import NotificarDomain, Notificador, TelegramApi, TelegramChannel
from app.contracts import InboundMessage, Reply
from app.db import Database
from app.google import GoogleAuth
from app.domains.casa import CasaDomain, ha_reachable
from app.llm.anthropic_client import AnthropicLLM
from app.orchestrator import Orchestrator, UnknownIdentity
from app.pessoal import ConfigPessoal, slug
from app.som import alarme_wav, endereco_visto_por
from app.settings import Settings, get_settings, load_assistant_config

WEB_PAGE = Path(__file__).parent / "channels" / "web" / "index.html"
_STD_ATTRS = set(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data = {"ts": self.formatTime(record), "level": record.levelname, "logger": record.name, "msg": record.getMessage()}
        data.update({k: v for k, v in record.__dict__.items() if k not in _STD_ATTRS})
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        return json.dumps(data, ensure_ascii=False, default=str)


def setup_logging(level: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=level, handlers=[handler], force=True)
    # O httpx2 loga a URL de cada pedido, e a da Bot API do Telegram tem o token do bot.
    logging.getLogger("httpx2").setLevel(logging.WARNING)


def build_orchestrator(
    settings: Settings, db: Database, config: dict, pessoal: ConfigPessoal, notificador: Notificador | None = None,
    cadastro_pessoa: CadastroDomain | None = None, agendador: Agendador | None = None,
) -> Orchestrator:
    llm = AnthropicLLM(
        model=settings.llm_model,
        effort=settings.llm_effort,
        max_tokens=settings.llm_max_tokens,
        use_fallbacks=settings.llm_use_fallbacks,
    )
    casa_instructions = (config.get("dominios") or {}).get("casa", {}).get("instrucoes", "")
    pesquisa_llm = AnthropicLLM(
        model=settings.pesquisa_model,
        effort=settings.pesquisa_effort,
        max_tokens=settings.llm_max_tokens,
        use_fallbacks=settings.llm_use_fallbacks,
        server_tools=[WEB_SEARCH],
    )

    cadastro = CadastroVoz(VozClient(settings.voz_url, settings.api_token)) if settings.voz_enabled else None
    if cadastro and cadastro_pessoa:
        # Depois da voz, o próximo passo de uma pessoa nova é conectar o Telegram.
        async def depois_da_voz(nome: str) -> str:
            p = pessoal.pessoa(nome)
            if p and p.telegram:
                return "Para revisar seus outros dados, diga: atualizar meus dados."
            return "Agora vamos conectar seu Telegram. " + cadastro_pessoa.passo_a_passo(nome, voz=True)

        cadastro.ao_terminar = depois_da_voz

    def providers():
        # Ordem fixa: a lista de tools faz parte do prefixo do cache.
        items = [CasaDomain(settings.ha_mcp_url, settings.ha_token, casa_instructions)]
        if cadastro:
            items.append(VozDomain(cadastro))
        if notificador and notificador.api:
            items.append(NotificarDomain(notificador))
        if agendador:
            items.append(LembretesDomain(agendador))
        if cadastro_pessoa:
            items.append(cadastro_pessoa)
        if settings.pesquisa_enabled:
            items.append(PesquisaAgent(pesquisa_llm))
        return items

    tz = ZoneInfo(settings.timezone)
    return Orchestrator(
        db, llm, providers, config,
        max_rounds=settings.max_tool_rounds,
        today=lambda: datetime.now(tz).date(),
        version=settings.app_version,
        cadastro=cadastro,
        pessoal=pessoal,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    setup_logging(settings.log_level)
    config = load_assistant_config(settings.assistant_config)
    db = Database(settings.database_url)
    await db.create_all()
    await db.seed_users(config.get("usuarios", []))
    app.state.settings = settings
    app.state.db = db
    google = (
        GoogleAuth(settings.google_client_id, settings.google_client_secret)
        if settings.google_client_id and settings.google_client_secret else None
    )
    pessoal = ConfigPessoal(
        settings.pessoal_config, settings.timezone, google=google, google_agenda_url=settings.google_agenda_mcp_url
    )
    telegram = TelegramApi(settings.telegram_bot_token) if settings.telegram_bot_token else None
    app.state.notificador = Notificador(telegram, pessoal)
    convites, ficha, cadastro_pessoa = Convites(), None, None
    if telegram:
        voz = VozClient(settings.voz_url, settings.api_token) if settings.voz_enabled else None

        async def voz_cadastrada(nome: str) -> bool | None:
            if voz is None:
                return None
            return any(slug(p["nome"]) == slug(nome) or p["id"] == slug(nome) for p in await voz.pessoas())

        ficha = Ficha(pessoal, voz_cadastrada, google=google)
        cadastro_pessoa = CadastroDomain(pessoal, convites, ficha, telegram, lambda: telegram.username)
    notificador = app.state.notificador

    def tem_telegram(nome: str) -> bool:
        p = pessoal.pessoa(nome)
        return bool(telegram and p and p.telegram is not None)

    def som_alarme() -> str | None:
        base = settings.orquestrador_url.rstrip("/") or endereco_visto_por(settings.ha_url, 8000)
        return f"{base}/sons/alarme.wav" if base else None

    satelites = [s.strip() for s in settings.anuncio_satelites.split(",") if s.strip()]
    agendador = Agendador(
        db,
        settings.timezone,
        Entrega(
            telegram=notificador.enviar if telegram else None,
            tem_telegram=tem_telegram,
            casa=AnuncioCasa(settings.ha_url, settings.ha_token, satelites, som_alarme=som_alarme),
        ),
        atraso_max_min=settings.agendador_atraso_max_min,
    )
    app.state.agendador = agendador
    app.state.orchestrator = build_orchestrator(
        settings, db, config, pessoal, notificador, cadastro_pessoa, agendador
    )
    agendador.executar = app.state.orchestrator.executar_agendado
    tarefas = [asyncio.create_task(agendador.rodar())]
    if not settings.api_token:
        logging.getLogger(__name__).warning("api_token_missing")
    if telegram:
        bot = TelegramChannel(
            telegram, app.state.orchestrator, pessoal, db, settings.telegram_sessao_min, convites=convites, ficha=ficha
        )
        tarefas.append(asyncio.create_task(bot.rodar()))
    yield
    for t in tarefas:
        t.cancel()
    await asyncio.gather(*tarefas, return_exceptions=True)
    if telegram:
        await telegram.fechar()
    await db.dispose()


app = FastAPI(title="ai-home-automation", lifespan=lifespan)


def require_token(x_api_key: str = Header(default="")) -> None:
    expected = app.state.settings.api_token
    if not expected:
        raise HTTPException(503, "API_TOKEN não configurado no servidor.")
    if not hmac.compare_digest(x_api_key, expected):
        raise HTTPException(401, "Token inválido.")


@app.get("/health")
async def health():
    s: Settings = app.state.settings
    db_ok = await app.state.db.ping()
    ha = await ha_reachable(s.ha_url)
    checks = {
        "db": db_ok,
        "ha": ha,
        "ha_token_configurado": bool(s.ha_token),
        "llm_chave_configurada": bool(os.environ.get("ANTHROPIC_API_KEY")),
        "api_token_configurado": bool(s.api_token),
        "versao": s.app_version,
        "modelo": s.llm_model,
        "modelo_pesquisa": s.pesquisa_model if s.pesquisa_enabled else None,
        "telegram": [p.nome for p in app.state.notificador.destinos()] if s.telegram_bot_token else None,
        "google_agenda": bool(s.google_client_id and s.google_client_secret),
    }
    status = "ok" if db_ok and ha["ok"] else "degradado"
    return {"status": status, **checks}


@app.post("/v1/messages", response_model=Reply, dependencies=[Depends(require_token)])
async def post_message(msg: InboundMessage) -> Reply:
    try:
        return await app.state.orchestrator.handle(msg)
    except UnknownIdentity:
        raise HTTPException(403, "Usuário desconhecido neste canal.")


@app.post("/v1/messages/stream", dependencies=[Depends(require_token)])
async def post_message_stream(msg: InboundMessage) -> StreamingResponse:
    """Igual a /v1/messages, mas em NDJSON: falas intermediárias chegam assim que
    acontecem ({"tipo": "fala", "texto": ...}) e a resposta final vem por último
    ({"tipo": "fim", ...Reply}). O HA usa isso para falar o aviso de pesquisa
    enquanto o especialista trabalha."""
    queue: asyncio.Queue[dict | None] = asyncio.Queue()

    async def on_text(text: str) -> None:
        await queue.put({"tipo": "fala", "texto": text})

    async def run() -> None:
        try:
            reply = await app.state.orchestrator.handle(msg, on_text=on_text)
            await queue.put({"tipo": "fim", **reply.model_dump(mode="json")})
        except UnknownIdentity:
            await queue.put({"tipo": "erro", "status": 403, "texto": "Usuário desconhecido neste canal."})
        except Exception:
            logging.getLogger(__name__).exception("stream_failed")
            await queue.put({"tipo": "erro", "status": 500, "texto": "Erro interno no orquestrador."})
        finally:
            await queue.put(None)

    task = asyncio.create_task(run())

    async def lines():
        try:
            while (item := await queue.get()) is not None:
                yield json.dumps(item, ensure_ascii=False) + "\n"
        finally:
            await task

    return StreamingResponse(lines(), media_type="application/x-ndjson")


class Notificacao(BaseModel):
    pessoa: str = Field(examples=["Leila", "todos"], min_length=1, max_length=60)
    texto: str = Field(min_length=1, max_length=4000)


@app.post("/v1/notificacoes", dependencies=[Depends(require_token)])
async def post_notificacao(n: Notificacao):
    """Manda uma mensagem no Telegram para alguém da casa. Feito para automações do
    Home Assistant (rest_command) avisarem no celular."""
    try:
        para = await app.state.notificador.enviar(n.pessoa, n.texto)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        logging.getLogger(__name__).warning("notificacao_falhou", extra={"error": str(e)})
        raise HTTPException(502, "O Telegram não aceitou a mensagem.")
    return {"enviada_para": para}


@app.get("/sons/alarme.wav", include_in_schema=False)
async def som_do_alarme():
    """Sem token: o Home Assistant baixa daqui o toque dos timers e alarmes."""
    return Response(alarme_wav(), media_type="audio/wav")


@app.get("/", include_in_schema=False)
async def web_page():
    return FileResponse(WEB_PAGE)
