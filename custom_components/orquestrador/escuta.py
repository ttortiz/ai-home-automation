"""Escuta só de quem começou a falar.

Com a TV ligada, o detector de fim de fala do HA continua ouvindo vozes e a escuta
não acaba. Aqui, enquanto o áudio segue para a transcrição, trechos de 1,5 s (um a
cada 0,5 s) vão para o serviço de voz, que compara cada um com a voz do começo da
fala. Quando, depois de a pessoa ter falado, só sobra outra voz por `fim_s`
segundos, a escuta é encerrada.

As comparações rodam em paralelo e nunca atrasam o áudio. Se o serviço falhar, a
escuta segue normal, como se isso estivesse desligado.
"""

import asyncio
import logging

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import ALVO_JANELA_S, ALVO_PASSO_S, VOZ_TIMEOUT_S

_LOGGER = logging.getLogger(__name__)


async def _post(session: aiohttp.ClientSession, url: str, token: str, **kw) -> dict | None:
    try:
        async with session.post(
            url, headers={"X-API-Key": token}, timeout=aiohttp.ClientTimeout(total=VOZ_TIMEOUT_S), **kw
        ) as resp:
            if resp.status >= 400:
                _LOGGER.warning("Escuta: serviço de voz respondeu %s", resp.status)
                return None
            return await resp.json()
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
        _LOGGER.warning("Escuta: serviço de voz indisponível: %s", err)
        return None


class Escuta:
    def __init__(self, hass: HomeAssistant, url: str, token: str, sample_rate: int, fim_s: float) -> None:
        self.hass, self.url, self.token = hass, url.rstrip("/"), token
        self.sample_rate, self.fim_s = sample_rate, fim_s
        self.janela = int(ALVO_JANELA_S * sample_rate) * 2
        self.passo = int(ALVO_PASSO_S * sample_rate) * 2
        self._buf = bytearray()
        self._proximo = self.janela  # posição (em bytes no buffer) onde fecha o próximo trecho
        self._n = 0
        self._resultados: dict[int, str] = {}
        self._avaliado = 0
        self._falou = False
        self._outra = 0
        self.falhou = False
        self.encerrar = False
        self.trechos: list[str] = []  # para log e testes
        self._sessao = async_get_clientsession(hass)
        self._sid = hass.async_create_background_task(self._abrir(), "orquestrador_escuta_abrir")

    async def _abrir(self) -> str | None:
        res = await _post(self._sessao, f"{self.url}/v1/escuta", self.token)
        if not res:
            self.falhou = True
            return None
        return res["escuta"]

    def alimentar(self, chunk: bytes) -> None:
        if self.falhou or self.encerrar:
            return
        self._buf.extend(chunk)
        while len(self._buf) >= self._proximo:
            trecho = bytes(self._buf[self._proximo - self.janela : self._proximo])
            idx, self._n = self._n, self._n + 1
            self._proximo += self.passo
            self.hass.async_create_background_task(self._comparar(idx, trecho), "orquestrador_escuta_trecho")
        # Só o último trecho importa: descarta o resto para não crescer.
        sobra = len(self._buf) - self.janela
        if sobra > 0:
            del self._buf[:sobra]
            self._proximo -= sobra

    async def _comparar(self, idx: int, trecho: bytes) -> None:
        sid = await self._sid
        if sid is None or self.falhou:
            return
        res = await _post(
            self._sessao, f"{self.url}/v1/escuta/{sid}/trecho", self.token,
            params={"sample_rate": str(self.sample_rate)}, data=trecho,
        )
        if res is None:
            self.falhou = True
            return
        self._resultados[idx] = res.get("estado", "silencio")
        self._avaliar()

    def _avaliar(self) -> None:
        # Em ordem: um trecho pode responder antes do anterior.
        while self._avaliado in self._resultados:
            estado = self._resultados.pop(self._avaliado)
            self._avaliado += 1
            self.trechos.append(estado)
            if estado in ("referencia", "alvo"):
                self._falou, self._outra = True, 0
            elif estado == "outra" and self._falou:
                self._outra += 1
            # Silêncio não conta: uma pausa para pensar não encerra a escuta.
            if self._falou and self._outra * ALVO_PASSO_S >= self.fim_s and not self.encerrar:
                self.encerrar = True
                _LOGGER.info("Escuta encerrada: só outra voz depois da fala (%s)", " ".join(self.trechos))

    def fechar(self) -> None:
        async def _fim():
            sid = await self._sid
            if sid:
                try:
                    async with self._sessao.delete(
                        f"{self.url}/v1/escuta/{sid}", headers={"X-API-Key": self.token},
                        timeout=aiohttp.ClientTimeout(total=VOZ_TIMEOUT_S),
                    ):
                        pass
                except (aiohttp.ClientError, asyncio.TimeoutError):
                    pass

        self.hass.async_create_background_task(_fim(), "orquestrador_escuta_fim")
