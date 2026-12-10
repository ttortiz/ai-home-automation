"""Cliente HTTP mínimo da API do orquestrador."""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import aiohttp

from .const import CHANNEL, TIMEOUT_S


class OrquestradorError(Exception):
    """Falha ao falar com o orquestrador. A mensagem é dita ao usuário."""


async def send_message(
    session: aiohttp.ClientSession,
    url: str,
    api_token: str,
    user_id: str,
    text: str,
    session_id: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"channel": CHANNEL, "external_user_id": user_id, "text": text}
    if session_id:
        payload["session_id"] = session_id
    try:
        async with session.post(
            url.rstrip("/") + "/v1/messages",
            json=payload,
            headers={"X-API-Key": api_token},
            timeout=aiohttp.ClientTimeout(total=TIMEOUT_S),
        ) as resp:
            if resp.status == 401:
                raise OrquestradorError("O token do orquestrador está errado.")
            if resp.status == 403:
                raise OrquestradorError("O orquestrador não reconhece o Home Assistant como usuário.")
            if resp.status >= 400:
                raise OrquestradorError(f"O orquestrador respondeu com erro {resp.status}.")
            return await resp.json()
    except asyncio.TimeoutError as err:
        raise OrquestradorError("O orquestrador demorou demais para responder.") from err
    except aiohttp.ClientError as err:
        raise OrquestradorError("Não consegui falar com o orquestrador.") from err


async def stream_message(
    session: aiohttp.ClientSession,
    url: str,
    api_token: str,
    user_id: str,
    text: str,
    session_id: str | None = None,
    falante: str | None = None,
    voz_clip: str | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Como send_message, mas devolve os eventos do orquestrador à medida que chegam:
    {"tipo": "fala", "texto": ...} para falas intermediárias e {"tipo": "fim", ...} no final."""
    payload: dict[str, Any] = {"channel": CHANNEL, "external_user_id": user_id, "text": text}
    if session_id:
        payload["session_id"] = session_id
    if falante is not None:
        payload["falante"] = falante
    if voz_clip:
        payload["voz_clip"] = voz_clip
    try:
        async with session.post(
            url.rstrip("/") + "/v1/messages/stream",
            json=payload,
            headers={"X-API-Key": api_token},
            timeout=aiohttp.ClientTimeout(total=TIMEOUT_S),
        ) as resp:
            if resp.status == 401:
                raise OrquestradorError("O token do orquestrador está errado.")
            if resp.status >= 400:
                raise OrquestradorError(f"O orquestrador respondeu com erro {resp.status}.")
            async for raw in resp.content:
                line = raw.decode("utf-8").strip()
                if not line:
                    continue
                event = json.loads(line)
                if event.get("tipo") == "erro":
                    if event.get("status") == 403:
                        raise OrquestradorError("O orquestrador não reconhece o Home Assistant como usuário.")
                    raise OrquestradorError(event.get("texto") or "Erro no orquestrador.")
                yield event
    except asyncio.TimeoutError as err:
        raise OrquestradorError("O orquestrador demorou demais para responder.") from err
    except aiohttp.ClientError as err:
        raise OrquestradorError("Não consegui falar com o orquestrador.") from err


async def check_health(session: aiohttp.ClientSession, url: str) -> bool:
    try:
        async with session.get(
            url.rstrip("/") + "/health", timeout=aiohttp.ClientTimeout(total=10)
        ) as resp:
            return resp.status == 200
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return False


async def pessoas_telegram(session: aiohttp.ClientSession, url: str) -> list[str] | None:
    """Quem pode receber mensagem no Telegram, pelo /health do orquestrador.
    None se o Telegram não estiver ligado lá. Erro se o orquestrador não responder."""
    try:
        async with session.get(
            url.rstrip("/") + "/health", timeout=aiohttp.ClientTimeout(total=10)
        ) as resp:
            if resp.status >= 400:
                raise OrquestradorError(f"O orquestrador respondeu com erro {resp.status}.")
            return (await resp.json()).get("telegram")
    except (aiohttp.ClientError, asyncio.TimeoutError) as err:
        raise OrquestradorError("Não consegui falar com o orquestrador.") from err


async def enviar_telegram(
    session: aiohttp.ClientSession, url: str, api_token: str, pessoa: str, texto: str
) -> list[str]:
    """Manda uma mensagem no Telegram pelo orquestrador (POST /v1/notificacoes)."""
    try:
        async with session.post(
            url.rstrip("/") + "/v1/notificacoes",
            json={"pessoa": pessoa, "texto": texto},
            headers={"X-API-Key": api_token},
            timeout=aiohttp.ClientTimeout(total=TIMEOUT_S),
        ) as resp:
            if resp.status == 401:
                raise OrquestradorError("O token do orquestrador está errado.")
            if resp.status == 404:
                raise OrquestradorError((await resp.json()).get("detail") or "Pessoa sem Telegram.")
            if resp.status >= 400:
                raise OrquestradorError(f"O orquestrador respondeu com erro {resp.status}.")
            return (await resp.json()).get("enviada_para", [])
    except asyncio.TimeoutError as err:
        raise OrquestradorError("O orquestrador demorou demais para responder.") from err
    except aiohttp.ClientError as err:
        raise OrquestradorError("Não consegui falar com o orquestrador.") from err
