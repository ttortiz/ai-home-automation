"""Agente de conversa que repassa cada frase ao orquestrador e devolve a resposta."""

import asyncio
import logging
import re
import time
from collections.abc import AsyncIterator
from typing import Literal

from homeassistant.components import conversation
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import intent
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .client import OrquestradorError, stream_message
from .const import CONF_API_TOKEN, CONF_URL, CONF_USER_ID, DOMAIN, VOZ_ESPERA_S

_LOGGER = logging.getLogger(__name__)

# Depois do aviso, espera o satélite terminar de falar antes de dar a resposta.
IDLE_WAIT_S = 30
IDLE_POLL_S = 0.25
# Sessão guardada para a réplica quando a resposta (anunciada) termina em pergunta.
HANDOFF_TTL_S = 120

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
        # satélite -> (session_id, quando): a resposta anunciada que termina em pergunta
        # reabre o microfone numa conversa nova do HA; a réplica continua esta sessão.
        self._handoff: dict[str, tuple[str, float]] = {}

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        return MATCH_ALL

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        conversation.async_set_agent(self.hass, self.entry, self)

    async def async_will_remove_from_hass(self) -> None:
        conversation.async_unset_agent(self.hass, self.entry)
        await super().async_will_remove_from_hass()

    def _session_for(self, conv_id: str, satellite_id: str | None) -> str | None:
        if sid := self._sessions.get(conv_id):
            return sid
        if satellite_id and (handoff := self._handoff.pop(satellite_id, None)):
            sid, when = handoff
            if time.monotonic() - when < HANDOFF_TTL_S:
                self._sessions[conv_id] = sid
                return sid
        return None

    async def _async_handle_message(
        self, user_input: conversation.ConversationInput, chat_log: conversation.ChatLog
    ) -> conversation.ConversationResult:
        data = self.entry.data
        conv_id = chat_log.conversation_id
        satellite_id = user_input.satellite_id
        # Quem falou e o id da gravação, se a fala veio pela entidade com identificação ligada.
        voz = await self.entry.runtime_data.obter(VOZ_ESPERA_S)
        events = stream_message(
            async_get_clientsession(self.hass),
            data[CONF_URL], data[CONF_API_TOKEN], data[CONF_USER_ID],
            user_input.text, self._session_for(conv_id, satellite_id),
            (voz.get("nome") or "") if voz else None, voz.get("clip") if voz else None,
        )
        continuar = False

        text = ""
        try:
            async for event in events:
                if event.get("tipo") == "fala" and event.get("texto") and satellite_id:
                    # Fala intermediária (ex.: "Estou pesquisando..."): encerra o pedido
                    # agora com ela, para o satélite falar já, e a resposta de verdade
                    # é anunciada no satélite quando o orquestrador terminar.
                    text = event["texto"]
                    self.hass.async_create_background_task(
                        self._announce_later(events, conv_id, satellite_id),
                        f"{DOMAIN}_resposta_{conv_id}",
                    )
                    return self._result(user_input, chat_log, text, keep_listening=False)
                if event.get("tipo") == "fim":
                    text = self._final_text(event, conv_id)
                    continuar = bool(event.get("continuar"))
        except OrquestradorError as err:
            _LOGGER.warning("Falha no orquestrador: %s", err)
            text = str(err)
        # Se a resposta for uma pergunta, o satélite volta a ouvir sem wake word.
        # O orquestrador também pode pedir isso (cadastro de voz, frase a frase).
        keep = bool(text) and (continuar or expects_reply(text))
        return self._result(user_input, chat_log, text, keep_listening=keep)

    def _final_text(self, event: dict, conv_id: str) -> str:
        if sid := event.get("session_id"):
            self._sessions[conv_id] = sid
        if event.get("silencio"):
            return ""
        return event.get("text") or "Pronto."

    def _result(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        text: str,
        keep_listening: bool,
    ) -> conversation.ConversationResult:
        if text:
            chat_log.async_add_assistant_content_without_tools(
                conversation.AssistantContent(agent_id=user_input.agent_id, content=text)
            )
        response = intent.IntentResponse(language=user_input.language)
        if text:
            # Sem fala (comando de parar), o pipeline não gera áudio e o satélite fica quieto.
            response.async_set_speech(text)
        return conversation.ConversationResult(
            response=response,
            conversation_id=chat_log.conversation_id,
            continue_conversation=keep_listening,
        )

    async def _announce_later(
        self, events: AsyncIterator[dict], conv_id: str, satellite_id: str
    ) -> None:
        text, continuar = "", False
        try:
            async for event in events:
                if event.get("tipo") == "fim":
                    text = self._final_text(event, conv_id)
                    continuar = bool(event.get("continuar"))
        except OrquestradorError as err:
            _LOGGER.warning("Falha no orquestrador: %s", err)
            text = str(err)
        if not text:
            return
        await self._wait_idle(satellite_id)
        question = continuar or expects_reply(text)
        if question and (sid := self._sessions.get(conv_id)):
            self._handoff[satellite_id] = (sid, time.monotonic())
        try:
            if question:
                await self.hass.services.async_call(
                    "assist_satellite", "start_conversation",
                    {"entity_id": satellite_id, "start_message": text, "preannounce": False},
                    blocking=True,
                )
            else:
                await self.hass.services.async_call(
                    "assist_satellite", "announce",
                    {"entity_id": satellite_id, "message": text, "preannounce": False},
                    blocking=True,
                )
        except HomeAssistantError as err:
            _LOGGER.warning("Não consegui falar a resposta no satélite %s: %s", satellite_id, err)

    async def _wait_idle(self, satellite_id: str) -> None:
        """Espera o satélite acabar de falar o aviso, para a resposta não cortá-lo."""
        deadline = time.monotonic() + IDLE_WAIT_S
        while time.monotonic() < deadline:
            state = self.hass.states.get(satellite_id)
            if state is None or state.state == "idle":
                return
            await asyncio.sleep(IDLE_POLL_S)
