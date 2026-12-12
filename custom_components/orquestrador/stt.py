"""Fala para texto que repassa o áudio à transcrição de sempre e, em paralelo,
pergunta ao serviço de voz quem está falando.

No assistente de voz, escolha esta entidade como fala para texto. A transcrição
continua sendo a configurada nas opções (HA Cloud por padrão), com o mesmo tempo
de resposta. Com a identificação desligada, ela só repassa o áudio.
"""

import logging
from collections.abc import AsyncIterable

from homeassistant.components import stt
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import (
    CONF_ALVO_FIM_S,
    CONF_API_TOKEN,
    CONF_IDENTIFICAR,
    CONF_STT_BASE,
    CONF_URL,
    CONF_VOZ_URL,
    DEFAULT_ALVO_FIM_S,
    DEFAULT_STT_BASE,
    DOMAIN,
)
from .escuta import Escuta
from .voz import identificar, url_padrao

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([OrquestradorSTT(entry)])


class OrquestradorSTT(stt.SpeechToTextEntity):
    _attr_has_entity_name = True
    _attr_name = "Fala com identificação de voz"

    def __init__(self, entry: ConfigEntry) -> None:
        self.entry = entry
        self._attr_unique_id = f"{entry.entry_id}_stt"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)}, entry_type=DeviceEntryType.SERVICE)

    def _base(self) -> stt.SpeechToTextEntity | None:
        entity_id = self.entry.options.get(CONF_STT_BASE) or DEFAULT_STT_BASE
        base = stt.async_get_speech_to_text_entity(self.hass, entity_id)
        if base is None or base is self:
            return None
        return base

    # O que a transcrição de base aceita (idiomas, formatos) vale para esta entidade.
    @property
    def supported_languages(self) -> list[str]:
        return (b := self._base()) and b.supported_languages or []

    @property
    def supported_formats(self) -> list[stt.AudioFormats]:
        return (b := self._base()) and b.supported_formats or []

    @property
    def supported_codecs(self) -> list[stt.AudioCodecs]:
        return (b := self._base()) and b.supported_codecs or []

    @property
    def supported_bit_rates(self) -> list[stt.AudioBitRates]:
        return (b := self._base()) and b.supported_bit_rates or []

    @property
    def supported_sample_rates(self) -> list[stt.AudioSampleRates]:
        return (b := self._base()) and b.supported_sample_rates or []

    @property
    def supported_channels(self) -> list[stt.AudioChannels]:
        return (b := self._base()) and b.supported_channels or []

    async def async_process_audio_stream(
        self, metadata: stt.SpeechMetadata, stream: AsyncIterable[bytes]
    ) -> stt.SpeechResult:
        base = self._base()
        if base is None:
            _LOGGER.error("Transcrição de base não encontrada: %s", self.entry.options.get(CONF_STT_BASE) or DEFAULT_STT_BASE)
            return stt.SpeechResult(None, stt.SpeechResultState.ERROR)

        opts = self.entry.options
        pcm_mono_16 = (
            metadata.codec == stt.AudioCodecs.PCM
            and metadata.bit_rate == stt.AudioBitRates.BITRATE_16
            and metadata.channel == stt.AudioChannels.CHANNEL_MONO
        )
        falantes = self.entry.runtime_data
        identificar_ligado = bool(opts.get(CONF_IDENTIFICAR))
        if not pcm_mono_16 or not (identificar_ligado or falantes.ignorar_outras_vozes):
            return await base.internal_async_process_audio_stream(metadata, stream)

        hass, data = self.hass, self.entry.data
        url = opts.get(CONF_VOZ_URL) or url_padrao(data[CONF_URL])
        taxa = int(metadata.sample_rate)
        escuta = (
            Escuta(hass, url, data[CONF_API_TOKEN], taxa, float(opts.get(CONF_ALVO_FIM_S, DEFAULT_ALVO_FIM_S)))
            if falantes.ignorar_outras_vozes
            else None
        )
        audio = bytearray()

        async def copia():
            # O áudio segue para a transcrição sem esperar nada; só guardamos uma cópia.
            try:
                async for chunk in stream:
                    audio.extend(chunk)
                    yield chunk
                    if escuta:
                        escuta.alimentar(chunk)
                        if escuta.encerrar:
                            # Só sobrou outra voz (TV): para de ouvir e a transcrição fecha.
                            break
            finally:
                if escuta:
                    escuta.fechar()
                if identificar_ligado:
                    # Fim da fala: identifica em paralelo com o fim da transcrição.
                    falantes.iniciar(
                        hass.async_create_background_task(
                            identificar(async_get_clientsession(hass), url, data[CONF_API_TOKEN], bytes(audio), taxa),
                            "orquestrador_identificar_falante",
                        )
                    )

        return await base.internal_async_process_audio_stream(metadata, copia())
