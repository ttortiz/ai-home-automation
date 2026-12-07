"""Ponte entre a transcrição e o agente de conversa para saber quem falou.

A entidade de fala para texto inicia uma identificação quando o áudio termina; o
agente de conversa, logo depois, pega o resultado. Uma casa tem um pedido de voz
por vez, então basta guardar a identificação mais recente.
"""

import asyncio
import logging
import time
from urllib.parse import urlsplit, urlunsplit

import aiohttp

from .const import VOZ_PORTA, VOZ_TIMEOUT_S

_LOGGER = logging.getLogger(__name__)

# Uma identificação mais velha que isso não é da frase que está chegando.
_VALIDADE_S = 30


def url_padrao(orquestrador_url: str) -> str:
    """Mesmo host do orquestrador, na porta do serviço de voz."""
    p = urlsplit(orquestrador_url)
    host = p.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    return urlunsplit((p.scheme or "http", f"{host}:{VOZ_PORTA}", "", "", ""))


async def identificar(
    session: aiohttp.ClientSession, url: str, api_token: str, audio: bytes, sample_rate: int
) -> str | None:
    """Nome de quem falou, ou None se não reconheceu ou se o serviço falhou.
    Nunca levanta: a voz tem que funcionar mesmo com o serviço fora do ar."""
    try:
        async with session.post(
            url.rstrip("/") + "/v1/identificar",
            params={"sample_rate": str(sample_rate)},
            data=audio,
            headers={"X-API-Key": api_token, "Content-Type": "application/octet-stream"},
            timeout=aiohttp.ClientTimeout(total=VOZ_TIMEOUT_S),
        ) as resp:
            if resp.status >= 400:
                _LOGGER.warning("Serviço de voz respondeu com erro %s", resp.status)
                return None
            data = await resp.json()
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
        _LOGGER.warning("Serviço de voz indisponível: %s", err)
        return None
    _LOGGER.debug("Identificação de voz: %s", data)
    return data.get("nome")


class Falantes:
    def __init__(self) -> None:
        self._tarefa: asyncio.Future[str | None] | None = None
        self._quando = 0.0

    def iniciar(self, tarefa: "asyncio.Future[str | None]") -> None:
        self._tarefa, self._quando = tarefa, time.monotonic()

    async def obter(self, espera_s: float) -> str | None:
        """Consome a identificação mais recente, esperando no máximo `espera_s`."""
        tarefa, self._tarefa = self._tarefa, None
        if tarefa is None or time.monotonic() - self._quando > _VALIDADE_S:
            return None
        try:
            return await asyncio.wait_for(asyncio.shield(tarefa), espera_s)
        except asyncio.TimeoutError:
            _LOGGER.debug("Identificação de voz não terminou a tempo")
            return None
        except Exception:  # noqa: BLE001 - nunca derruba a conversa
            return None
