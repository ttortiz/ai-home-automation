"""Canais de aviso para as automações do HA, como entidades notify.

- notify.<orquestrador>_telegram_<pessoa> e ..._telegram_todos: mensagem no Telegram,
  enviada pelo orquestrador (o bot e quem tem Telegram ficam no pessoal.yaml de lá).
- notify.<orquestrador>_alto_falantes: o HA fala o texto nos satélites de voz
  (assist_satellite.announce), sem passar pelo orquestrador.

Numa automação: action notify.send_message, com a entidade do canal como alvo.
"""

import logging
import unicodedata

from homeassistant.components.notify import NotifyEntity, NotifyEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, PlatformNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .client import OrquestradorError, enviar_telegram, pessoas_telegram
from .const import CONF_API_TOKEN, CONF_URL, DOMAIN

_LOGGER = logging.getLogger(__name__)


def _slug(texto: str) -> str:
    s = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()
    return "_".join("".join(c if c.isalnum() else " " for c in s).split())


def _juntar(message: str, title: str | None) -> str:
    return f"{title}\n{message}" if title else message


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    entidades: list[NotifyEntity] = [AltoFalantes(entry)]
    try:
        pessoas = await pessoas_telegram(async_get_clientsession(hass), entry.data[CONF_URL])
    except OrquestradorError as err:
        # O orquestrador pode subir depois do HA: o HA tenta de novo sozinho, sem
        # derrubar o agente de conversa.
        raise PlatformNotReady(str(err)) from err
    if pessoas:
        entidades.append(Telegram(entry, "todos", "Telegram (todos)"))
        entidades += [Telegram(entry, nome, f"Telegram {nome}") for nome in pessoas]
    else:
        _LOGGER.info("Telegram desligado no orquestrador; só o canal dos alto-falantes")
    async_add_entities(entidades)


class _Canal(NotifyEntity):
    _attr_has_entity_name = True
    _attr_supported_features = NotifyEntityFeature.TITLE

    def __init__(self, entry: ConfigEntry) -> None:
        self.entry = entry
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="ai-home-automation",
            entry_type=DeviceEntryType.SERVICE,
        )


class Telegram(_Canal):
    _attr_icon = "mdi:send"

    def __init__(self, entry: ConfigEntry, pessoa: str, nome: str) -> None:
        super().__init__(entry)
        self.pessoa = pessoa
        self._attr_name = nome
        self._attr_unique_id = f"{entry.entry_id}_telegram_{_slug(pessoa)}"

    async def async_send_message(self, message: str, title: str | None = None) -> None:
        try:
            await enviar_telegram(
                async_get_clientsession(self.hass),
                self.entry.data[CONF_URL],
                self.entry.data[CONF_API_TOKEN],
                self.pessoa,
                _juntar(message, title),
            )
        except OrquestradorError as err:
            raise HomeAssistantError(str(err)) from err


class AltoFalantes(_Canal):
    """Fala o aviso em todos os satélites de voz (hoje, o BOX-3)."""

    _attr_icon = "mdi:speaker-message"
    _attr_name = "Alto-falantes"

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry)
        self._attr_unique_id = f"{entry.entry_id}_alto_falantes"

    async def async_send_message(self, message: str, title: str | None = None) -> None:
        alvos = self.hass.states.async_entity_ids("assist_satellite")
        if not alvos:
            raise HomeAssistantError("Nenhum alto-falante (assist_satellite) no Home Assistant.")
        await self.hass.services.async_call(
            "assist_satellite",
            "announce",
            {"entity_id": alvos, "message": _juntar(message, title)},
            blocking=True,
        )
