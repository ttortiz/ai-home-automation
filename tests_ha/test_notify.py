"""Canais de aviso (entidades notify): Telegram pelo orquestrador e alto-falantes pelo HA."""

import pytest
from homeassistant.core import ServiceCall
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.orquestrador.const import DOMAIN

URL = "http://orq.local:8000"
DATA = {"url": URL, "api_token": "tok", "external_user_id": "casa"}


async def _setup(hass, aioclient_mock, telegram=("Thiago", "Leila")):
    aioclient_mock.get(f"{URL}/health", json={"status": "ok", "telegram": list(telegram) if telegram else None})
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, title="Orquestrador de IA")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _notify(hass):
    return sorted(e for e in hass.states.async_entity_ids("notify") if "orquestrador" in e)


async def test_cria_um_canal_por_pessoa(hass, aioclient_mock):
    await _setup(hass, aioclient_mock)
    assert _notify(hass) == [
        "notify.orquestrador_de_ia_alto_falantes",
        "notify.orquestrador_de_ia_telegram_leila",
        "notify.orquestrador_de_ia_telegram_thiago",
        "notify.orquestrador_de_ia_telegram_todos",
    ]


async def test_sem_telegram_so_alto_falantes(hass, aioclient_mock):
    await _setup(hass, aioclient_mock, telegram=None)
    assert _notify(hass) == ["notify.orquestrador_de_ia_alto_falantes"]


async def test_telegram_manda_pelo_orquestrador(hass, aioclient_mock):
    await _setup(hass, aioclient_mock)
    aioclient_mock.post(f"{URL}/v1/notificacoes", json={"enviada_para": ["Leila"]})
    await hass.services.async_call(
        "notify", "send_message",
        {"entity_id": "notify.orquestrador_de_ia_telegram_leila", "message": "Umidade em 35%.", "title": "Casa"},
        blocking=True,
    )
    chamada = [c for c in aioclient_mock.mock_calls if str(c[1]).endswith("/v1/notificacoes")][-1]
    assert chamada[2] == {"pessoa": "Leila", "texto": "Casa\nUmidade em 35%."}
    assert chamada[3]["X-API-Key"] == "tok"


async def test_telegram_erro_vira_erro_do_ha(hass, aioclient_mock):
    await _setup(hass, aioclient_mock)
    aioclient_mock.post(f"{URL}/v1/notificacoes", status=404, json={"detail": "Não sei mandar para 'X'."})
    with pytest.raises(HomeAssistantError, match="Não sei mandar"):
        await hass.services.async_call(
            "notify", "send_message",
            {"entity_id": "notify.orquestrador_de_ia_telegram_todos", "message": "oi"},
            blocking=True,
        )


async def test_alto_falantes_anuncia_em_todos_os_satelites(hass, aioclient_mock):
    await _setup(hass, aioclient_mock)
    hass.states.async_set("assist_satellite.box3_sala", "idle")
    chamadas: list[ServiceCall] = async_mock_service(hass, "assist_satellite", "announce")
    await hass.services.async_call(
        "notify", "send_message",
        {"entity_id": "notify.orquestrador_de_ia_alto_falantes", "message": "A umidade baixou."},
        blocking=True,
    )
    assert chamadas[0].data == {"entity_id": ["assist_satellite.box3_sala"], "message": "A umidade baixou."}


async def test_alto_falantes_sem_satelite(hass, aioclient_mock):
    await _setup(hass, aioclient_mock)
    with pytest.raises(HomeAssistantError, match="Nenhum alto-falante"):
        await hass.services.async_call(
            "notify", "send_message",
            {"entity_id": "notify.orquestrador_de_ia_alto_falantes", "message": "oi"},
            blocking=True,
        )


async def test_orquestrador_fora_nao_derruba_o_agente(hass, aioclient_mock):
    aioclient_mock.get(f"{URL}/health", status=500)
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, title="Orquestrador de IA")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.async_entity_ids("conversation")
    assert _notify(hass) == []
