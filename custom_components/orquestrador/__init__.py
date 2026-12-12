"""Orquestrador de IA: agente de conversa do HA que repassa o pedido ao orquestrador,
fala para texto que identifica quem está falando e ignora outras vozes (opcionais),
o interruptor dessa escuta e canais de aviso
(Telegram e alto-falantes) como entidades notify."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .voz import Falantes

PLATFORMS = [Platform.CONVERSATION, Platform.NOTIFY, Platform.STT, Platform.SWITCH]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    # A fala para texto deixa aqui quem falou; o agente de conversa pega logo depois.
    entry.runtime_data = Falantes()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
