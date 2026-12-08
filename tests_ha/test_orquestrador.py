"""Testes da integração do HA contra um orquestrador falso (aioclient_mock)."""

from homeassistant import config_entries
from homeassistant.components import conversation
from homeassistant.core import Context
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.orquestrador.const import DOMAIN

URL = "http://orq.local:8000"
DATA = {"url": URL, "api_token": "tok", "external_user_id": "casa"}


async def test_config_flow_ok(hass, aioclient_mock):
    aioclient_mock.get(f"{URL}/health", json={"status": "ok"})
    aioclient_mock.post(f"{URL}/v1/messages", json={"session_id": "s1", "text": "ok"})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], DATA)
    assert result["type"] == "create_entry"
    assert result["data"]["url"] == URL


async def test_config_flow_bad_token(hass, aioclient_mock):
    aioclient_mock.get(f"{URL}/health", json={"status": "ok"})
    aioclient_mock.post(f"{URL}/v1/messages", status=401)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], DATA)
    assert result["type"] == "form"
    assert result["errors"] == {"base": "invalid_auth"}


async def test_config_flow_unreachable(hass, aioclient_mock):
    aioclient_mock.get(f"{URL}/health", status=500)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], DATA)
    assert result["errors"] == {"base": "cannot_connect"}


async def _setup(hass):
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "conversation", {})
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, title="Orquestrador de IA")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _nd(*events):
    import json

    return "".join(json.dumps(e) + "\n" for e in events)


def _agent_id(hass):
    return next(s.entity_id for s in hass.states.async_all("conversation") if "orquestrador" in s.entity_id)


async def test_conversation_forwards_and_keeps_session(hass, aioclient_mock):
    await _setup(hass)
    agent = _agent_id(hass)
    aioclient_mock.post(f"{URL}/v1/messages/stream", text=_nd({"tipo": "fim", "session_id": "s1", "text": "Qual luz?"}))

    r1 = await conversation.async_converse(hass, "apague a luz", None, Context(), "pt-BR", agent_id=agent)
    assert r1.response.speech["plain"]["speech"] == "Qual luz?"
    assert r1.continue_conversation is True
    sent = aioclient_mock.mock_calls[-1]
    assert sent[2] == {"channel": "ha", "external_user_id": "casa", "text": "apague a luz"}
    assert sent[3]["X-API-Key"] == "tok"

    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{URL}/v1/messages/stream", text=_nd({"tipo": "fim", "session_id": "s1", "text": "Apaguei a luz da sala."}))
    r2 = await conversation.async_converse(hass, "a da sala", r1.conversation_id, Context(), "pt-BR", agent_id=agent)
    assert r2.response.speech["plain"]["speech"] == "Apaguei a luz da sala."
    assert r2.continue_conversation is False
    assert aioclient_mock.mock_calls[-1][2]["session_id"] == "s1"


async def test_conversation_speaks_error_when_down(hass, aioclient_mock):
    await _setup(hass)
    aioclient_mock.post(f"{URL}/v1/messages/stream", status=500)
    r = await conversation.async_converse(hass, "oi", None, Context(), "pt-BR", agent_id=_agent_id(hass))
    assert "erro 500" in r.response.speech["plain"]["speech"]


import pytest
from custom_components.orquestrador.conversation import expects_reply


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Qual luz?", True),
        ("Qual luz? ", True),
        ("Qual luz? A da sala ou a do quarto.", True),
        ("Quer que eu ligue o ar em 22 graus? 🙂", True),
        ('Você disse "sala"?)', True),
        ("Liguei o ar. Está 23 graus na sala.", False),
        ("Pronto.", False),
        ("Perguntei ao HA? Não, já fiz. Liguei a TV. Mais alguma coisa não.", False),
    ],
)
def test_expects_reply(text, expected):
    assert expects_reply(text) is expected


async def test_conversation_stays_silent_on_stop(hass, aioclient_mock):
    await _setup(hass)
    aioclient_mock.post(f"{URL}/v1/messages/stream", text=_nd({"tipo": "fim", "session_id": "s1", "text": "", "silencio": True}))
    r = await conversation.async_converse(hass, "pare", None, Context(), "pt-BR", agent_id=_agent_id(hass))
    assert r.response.speech.get("plain", {}).get("speech", "") == ""
    assert r.continue_conversation is False


async def test_conversation_streams_notice_then_answer(hass, aioclient_mock):
    await _setup(hass)
    aioclient_mock.post(
        f"{URL}/v1/messages/stream",
        text=_nd(
            {"tipo": "fala", "texto": "Estou pesquisando mais profundamente."},
            {"tipo": "fim", "session_id": "s1", "text": "O Palmeiras venceu."},
        ),
    )
    r = await conversation.async_converse(hass, "quem ganhou?", None, Context(), "pt-BR", agent_id=_agent_id(hass))
    assert r.response.speech["plain"]["speech"] == "O Palmeiras venceu."
    assert r.continue_conversation is False


async def test_notice_ends_turn_and_answer_is_announced(hass, aioclient_mock):
    from pytest_homeassistant_custom_component.common import async_mock_service

    await _setup(hass)
    announce = async_mock_service(hass, "assist_satellite", "announce")
    hass.states.async_set("assist_satellite.box", "processing")
    aioclient_mock.post(
        f"{URL}/v1/messages/stream",
        text=_nd(
            {"tipo": "fala", "texto": "Estou pesquisando mais profundamente."},
            {"tipo": "fim", "session_id": "s1", "text": "O Palmeiras venceu."},
        ),
    )
    r = await conversation.async_converse(
        hass, "quem ganhou?", None, Context(), "pt-BR", agent_id=_agent_id(hass), satellite_id="assist_satellite.box"
    )
    # O aviso volta na hora, como fala deste pedido.
    assert r.response.speech["plain"]["speech"] == "Estou pesquisando mais profundamente."
    assert r.continue_conversation is False
    # A resposta só é anunciada depois que o satélite termina de falar o aviso.
    await hass.async_block_till_done(wait_background_tasks=False)
    import asyncio

    await asyncio.sleep(0.05)
    assert announce == []
    hass.states.async_set("assist_satellite.box", "idle")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(announce) == 1
    assert announce[0].data == {"entity_id": "assist_satellite.box", "message": "O Palmeiras venceu.", "preannounce": False}


async def test_announced_question_reopens_mic_and_keeps_session(hass, aioclient_mock):
    from pytest_homeassistant_custom_component.common import async_mock_service

    await _setup(hass)
    start = async_mock_service(hass, "assist_satellite", "start_conversation")
    hass.states.async_set("assist_satellite.box", "idle")
    aioclient_mock.post(
        f"{URL}/v1/messages/stream",
        text=_nd(
            {"tipo": "fala", "texto": "Estou pesquisando."},
            {"tipo": "fim", "session_id": "s9", "text": "Achei dois. Qual você quer?"},
        ),
    )
    await conversation.async_converse(
        hass, "procura", None, Context(), "pt-BR", agent_id=_agent_id(hass), satellite_id="assist_satellite.box"
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert start[0].data["start_message"] == "Achei dois. Qual você quer?"

    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{URL}/v1/messages/stream", text=_nd({"tipo": "fim", "session_id": "s9", "text": "Ok."}))
    # A réplica chega numa conversa nova do HA, mas continua a sessão do orquestrador.
    await conversation.async_converse(
        hass, "o primeiro", None, Context(), "pt-BR", agent_id=_agent_id(hass), satellite_id="assist_satellite.box"
    )
    assert aioclient_mock.mock_calls[-1][2]["session_id"] == "s9"


async def test_reconfigure_changes_url(hass, aioclient_mock):
    entry = await _setup(hass)
    new = "http://orq-novo.local:8000"
    aioclient_mock.get(f"{new}/health", json={"status": "ok"})
    aioclient_mock.post(f"{new}/v1/messages", json={"session_id": "s1", "text": "ok"})
    result = await entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**DATA, "url": new + "/"})
    assert result["type"] == "abort"
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["url"] == new


async def test_only_one_entry(hass, aioclient_mock):
    await _setup(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] == "abort"
    assert result["reason"] == "single_instance_allowed"
