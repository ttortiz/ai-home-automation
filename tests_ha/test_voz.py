"""Fala para texto com identificação de voz: repassa o áudio à transcrição de base e
manda o nome de quem falou ao orquestrador."""

import json
from unittest.mock import patch

from homeassistant.components import conversation, stt
from homeassistant.core import Context
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.orquestrador.const import DOMAIN
from custom_components.orquestrador.voz import url_padrao

URL = "http://orq.local:8000"
VOZ = "http://orq.local:8100"
DATA = {"url": URL, "api_token": "tok", "external_user_id": "casa"}
META = stt.SpeechMetadata(
    language="pt-BR",
    format=stt.AudioFormats.WAV,
    codec=stt.AudioCodecs.PCM,
    bit_rate=stt.AudioBitRates.BITRATE_16,
    sample_rate=stt.AudioSampleRates.SAMPLERATE_16000,
    channel=stt.AudioChannels.CHANNEL_MONO,
)


class FakeCloud:
    """Faz o papel do STT do HA Cloud: lê o áudio todo e devolve o texto."""

    supported_languages = ["pt-BR"]
    supported_formats = [stt.AudioFormats.WAV]
    supported_codecs = [stt.AudioCodecs.PCM]
    supported_bit_rates = [stt.AudioBitRates.BITRATE_16]
    supported_sample_rates = [stt.AudioSampleRates.SAMPLERATE_16000]
    supported_channels = [stt.AudioChannels.CHANNEL_MONO]

    def __init__(self):
        self.audio = b""

    async def internal_async_process_audio_stream(self, metadata, stream):
        async for chunk in stream:
            self.audio += chunk
        return stt.SpeechResult("apague a luz", stt.SpeechResultState.SUCCESS)


async def _setup(hass, options):
    assert await async_setup_component(hass, "conversation", {})
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, options=options, title="Orquestrador de IA")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    ours = next(s.entity_id for s in hass.states.async_all("stt"))
    entity = hass.data[stt.DATA_COMPONENT].get_entity(ours)
    return entry, entity


async def _stream():
    for _ in range(3):
        yield b"\x01\x00" * 8000


def _agent_id(hass):
    return next(s.entity_id for s in hass.states.async_all("conversation") if "orquestrador" in s.entity_id)


def _nd(*events):
    return "".join(json.dumps(e) + "\n" for e in events)


async def _falar_e_conversar(hass, entity, cloud):
    original = stt.async_get_speech_to_text_entity
    with patch.object(stt, "async_get_speech_to_text_entity", lambda h, eid: cloud if eid == "stt.home_assistant_cloud" else original(h, eid)):
        assert entity.supported_languages == ["pt-BR"]
        result = await entity.internal_async_process_audio_stream(META, _stream())
    assert result.text == "apague a luz"
    assert cloud.audio == b"\x01\x00" * 24000
    return await conversation.async_converse(hass, result.text, None, Context(), "pt-BR", agent_id=_agent_id(hass))


async def test_identifica_e_manda_o_nome_ao_orquestrador(hass, aioclient_mock):
    _, entity = await _setup(hass, {"identificar_falante": True, "voz_url": VOZ, "stt_base": "stt.home_assistant_cloud"})
    aioclient_mock.post(f"{VOZ}/v1/identificar", json={"falante": "thiago", "nome": "Thiago", "score": 0.7, "clip": "abc123"})
    aioclient_mock.post(f"{URL}/v1/messages/stream", text=_nd({"tipo": "fim", "session_id": "s1", "text": "Pronto, Thiago."}))

    r = await _falar_e_conversar(hass, entity, FakeCloud())
    assert r.response.speech["plain"]["speech"] == "Pronto, Thiago."
    voz_call, orq_call = aioclient_mock.mock_calls
    assert len(voz_call[2]) == 48000  # o áudio inteiro foi para o serviço de voz
    assert voz_call[3]["X-API-Key"] == "tok"
    assert orq_call[2] == {"channel": "ha", "external_user_id": "casa", "text": "apague a luz", "falante": "Thiago", "voz_clip": "abc123"}


async def test_desligado_so_repassa_o_audio(hass, aioclient_mock):
    _, entity = await _setup(hass, {"identificar_falante": False, "voz_url": VOZ})
    aioclient_mock.post(f"{URL}/v1/messages/stream", text=_nd({"tipo": "fim", "session_id": "s1", "text": "Pronto."}))
    await _falar_e_conversar(hass, entity, FakeCloud())
    assert [str(c[1]) for c in aioclient_mock.mock_calls] == [f"{URL}/v1/messages/stream"]
    assert "falante" not in aioclient_mock.mock_calls[0][2]


async def test_servico_de_voz_fora_do_ar_nao_atrapalha(hass, aioclient_mock):
    _, entity = await _setup(hass, {"identificar_falante": True, "voz_url": VOZ})
    aioclient_mock.post(f"{VOZ}/v1/identificar", status=500)
    aioclient_mock.post(f"{URL}/v1/messages/stream", text=_nd({"tipo": "fim", "session_id": "s1", "text": "Pronto."}))
    r = await _falar_e_conversar(hass, entity, FakeCloud())
    assert r.response.speech["plain"]["speech"] == "Pronto."
    assert "falante" not in aioclient_mock.mock_calls[-1][2]


async def test_texto_digitado_vai_sem_falante(hass, aioclient_mock):
    await _setup(hass, {"identificar_falante": True, "voz_url": VOZ})
    aioclient_mock.post(f"{URL}/v1/messages/stream", text=_nd({"tipo": "fim", "session_id": "s1", "text": "Oi."}))
    await conversation.async_converse(hass, "oi", None, Context(), "pt-BR", agent_id=_agent_id(hass))
    assert "falante" not in aioclient_mock.mock_calls[-1][2]


async def test_opcoes(hass):
    entry, _ = await _setup(hass, {})
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == "form"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"identificar_falante": True, "voz_url": VOZ, "stt_base": "stt.home_assistant_cloud"}
    )
    assert result["type"] == "create_entry"
    assert entry.options["identificar_falante"] is True


def test_url_padrao():
    assert url_padrao("http://192.168.0.10:8000") == "http://192.168.0.10:8100"
    assert url_padrao("http://[2804:14d::100b]:8000/") == "http://[2804:14d::100b]:8100"


async def test_cadastro_de_voz_mantem_o_microfone_aberto(hass, aioclient_mock):
    _, entity = await _setup(hass, {"identificar_falante": True, "voz_url": VOZ})
    aioclient_mock.post(f"{VOZ}/v1/identificar", json={"falante": None, "nome": None, "clip": "c9"})
    aioclient_mock.post(
        f"{URL}/v1/messages/stream",
        text=_nd({"tipo": "fim", "session_id": "s1", "text": "Ótimo. Frase 2 de 8. Repita: O cachorro latiu.", "continuar": True}),
    )
    r = await _falar_e_conversar(hass, entity, FakeCloud())
    assert r.continue_conversation is True
    assert aioclient_mock.mock_calls[-1][2]["voz_clip"] == "c9"
    # Identificou e não reconheceu: vai vazio, para o orquestrador saber que não é ninguém conhecido.
    assert aioclient_mock.mock_calls[-1][2]["falante"] == ""
