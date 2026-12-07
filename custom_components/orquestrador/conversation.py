"""Agente de conversa que repassa cada frase ao orquestrador e devolve a resposta."""

import logging
import re
from typing import Literal

from homeassistant.components import conversation
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import intent
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .client import OrquestradorError, send_message
from .const import CONF_API_TOKEN, CONF_URL, CONF_USER_ID, DOMAIN

_LOGGER = logging.getLogger(__name__)

# Fim de frase: ponto, exclamação ou interrogação, seguidos de espaço ou fim do texto.
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")


def expects_reply(text: str) -> bool:
    """Se a resposta pede uma réplica, para o satélite reabrir o microfone.

    O modelo às vezes pergunta e ainda completa a frase ("Qual luz? A da sala ou a do quarto."),
    ou termina com aspas, parênteses ou emoji depois do "?". Por isso olha a última e a penúltima
    frase, e não só o último caractere.
    """
    sentences = [s for s in _SENTENCE_END.split(text.strip()) if s]
    return any("?" in s for s in sentences[-2:])


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([OrquestradorAgent(entry)])


class OrquestradorAgent(conversation.ConversationEntity, conversation.AbstractConversationAgent):
    """O pipeline Assist entrega o texto; o orquestrador decide e age pelo MCP do HA."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_features = conversation.ConversationEntityFeature.CONTROL

    def __init__(self, entry: ConfigEntry) -> None:
        self.entry = entry
        self._attr_unique_id = entry.entry_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="ai-home-automation",
            entry_type=DeviceEntryType.SERVICE,
        )
        # conversation_id do HA -> session_id do orquestrador. Some ao reiniciar o HA,
        # o que só faz a próxima frase começar uma conversa nova.
        self._sessions: dict[str, str] = {}

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        return MATCH_ALL

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        conversation.async_set_agent(self.hass, self.entry, self)

    async def async_will_remove_from_hass(self) -> None:
        conversation.async_unset_agent(self.hass, self.entry)
        await super().async_will_remove_from_hass()

    async def _async_handle_message(
        self, user_input: conversation.ConversationInput, chat_log: conversation.ChatLog
    ) -> conversation.ConversationResult:
        data = self.entry.data
        conv_id = chat_log.conversation_id
        try:
            reply = await send_message(
                async_get_clientsession(self.hass),
                data[CONF_URL], data[CONF_API_TOKEN], data[CONF_USER_ID],
                user_input.text, self._sessions.get(conv_id),
            )
            silent = bool(reply.get("silencio"))
            text = "" if silent else (reply.get("text") or "Pronto.")
            if sid := reply.get("session_id"):
                self._sessions[conv_id] = sid
        except OrquestradorError as err:
            _LOGGER.warning("Falha no orquestrador: %s", err)
            text = str(err)

        chat_log.async_add_assistant_content_without_tools(
            conversation.AssistantContent(agent_id=user_input.agent_id, content=text or None)
        )
        response = intent.IntentResponse(language=user_input.language)
        if text:
            # Sem fala (comando de parar), o pipeline não gera áudio e o satélite fica quieto.
            response.async_set_speech(text)
        return conversation.ConversationResult(
            response=response,
            conversation_id=conv_id,
            # Se a resposta for uma pergunta, o satélite volta a ouvir sem wake word.
            continue_conversation=expects_reply(text),
        )
