"""Testes do serviço de voz com um modelo falso: a "voz" de cada pessoa é a frequência
do tom, e o embedding é o espectro. Não baixa nada nem precisa de torch."""

import io
import wave

import numpy as np
import pytest
from fastapi.testclient import TestClient

from voz.audio import TAXA, para_wav
from voz.servico import Config, criar_app

TOK = {"X-API-Key": "tok"}


def tom(freq: float, segundos: float = 2.0) -> np.ndarray:
    t = np.arange(int(segundos * TAXA)) / TAXA
    return (0.3 * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def pcm(audio: np.ndarray) -> bytes:
    return (audio * 32767).astype("<i2").tobytes()


def espectro(audio: np.ndarray) -> np.ndarray:
    mag = np.abs(np.fft.rfft(audio[: TAXA]))
    return np.add.reduceat(mag, np.arange(0, len(mag) - 1, 50))


@pytest.fixture
def client(tmp_path):
    cfg = Config(api_token="tok", dados=tmp_path, limiar=0.8, margem=0.05, recentes=3)
    with TestClient(criar_app(cfg, carregar_modelo=lambda c: espectro)) as c:
        yield c


def falar(client, freq, segundos=2.0):
    r = client.post("/v1/identificar", content=pcm(tom(freq, segundos)), headers=TOK)
    assert r.status_code == 200
    return r.json()


def test_token_obrigatorio(client):
    assert client.post("/v1/identificar", content=b"").status_code == 401


def test_cadastro_pelas_falas_recentes_e_identificacao(client):
    r = falar(client, 200)
    assert r["falante"] is None and r["motivo"] == "ninguém cadastrado"
    assert client.post(f"/v1/pessoas/thiago/gravacoes/{r['clip']}", headers=TOK).status_code == 200
    r = falar(client, 1200)
    client.post(f"/v1/pessoas/leila/gravacoes/{r['clip']}?nome=Leila", headers=TOK)

    assert falar(client, 205)["nome"] == "Thiago"
    assert falar(client, 1215)["nome"] == "Leila"
    desconhecido = falar(client, 3500)
    assert desconhecido["falante"] is None and desconhecido["motivo"] == "voz não reconhecida"

    pessoas = client.get("/v1/pessoas", headers=TOK).json()
    assert pessoas == [{"id": "leila", "nome": "Leila", "amostras": 1}, {"id": "thiago", "nome": "Thiago", "amostras": 1}]


def test_guarda_so_as_ultimas_falas(client):
    for f in (200, 300, 400, 500):
        falar(client, f)
    itens = client.get("/v1/recentes", headers=TOK).json()
    assert len(itens) == 3 and "emb" not in itens[0]
    audio = client.get(f"/v1/recentes/{itens[0]['clip']}.wav", headers=TOK)
    assert audio.headers["content-type"] == "audio/wav"


def test_fala_curta_nao_e_identificada(client):
    assert falar(client, 200, segundos=0.3)["motivo"] == "fala curta demais"


def test_cadastro_por_arquivo_wav_estereo_44k(client):
    t = np.arange(11 * 44100) / 44100
    mono = (0.3 * np.sin(2 * np.pi * 200 * t)).astype(np.float32)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(2), w.setsampwidth(2), w.setframerate(44100)
        w.writeframes(np.repeat((mono * 32767).astype("<i2"), 2).tobytes())
    r = client.post("/v1/pessoas/thiago/arquivo", content=buf.getvalue(), headers=TOK)
    assert r.json()["amostras"] == 2  # 11 s viram dois trechos de 5 s; o último, de 1 s, é curto demais
    assert falar(client, 200)["nome"] == "Thiago"


def test_arquivo_invalido_e_id_invalido(client):
    assert client.post("/v1/pessoas/thiago/arquivo", content=b"nada", headers=TOK).status_code == 422
    r = falar(client, 200)
    assert client.post(f"/v1/pessoas/Thiago Ortiz/gravacoes/{r['clip']}", headers=TOK).status_code == 422


def test_cadastro_sobrevive_a_reinicio(tmp_path):
    cfg = Config(api_token="tok", dados=tmp_path, limiar=0.8, margem=0.05, recentes=3)
    with TestClient(criar_app(cfg, carregar_modelo=lambda c: espectro)) as c:
        r = falar(c, 200)
        c.post(f"/v1/pessoas/thiago/gravacoes/{r['clip']}", headers=TOK)
    with TestClient(criar_app(cfg, carregar_modelo=lambda c: espectro)) as c:
        assert falar(c, 200)["nome"] == "Thiago"
        assert c.delete("/v1/pessoas/thiago", headers=TOK).status_code == 200
        assert falar(c, 200)["falante"] is None


def test_renomear_mantem_amostras(client):
    r = falar(client, 200)
    client.post(f"/v1/pessoas/tiago/gravacoes/{r['clip']}?nome=Tiago", headers=TOK)
    r = client.post("/v1/pessoas/tiago/renomear?nome=Thiago", headers=TOK)
    assert r.json() == {"pessoa": "thiago", "nome": "Thiago"}
    assert client.get("/v1/pessoas", headers=TOK).json() == [{"id": "thiago", "nome": "Thiago", "amostras": 1}]
    assert falar(client, 200)["nome"] == "Thiago"
    assert client.post("/v1/pessoas/ninguem/renomear?nome=X", headers=TOK).status_code == 404


def _trecho(client, sid, freq, segundos=1.5, vol=0.3):
    audio = tom(freq, segundos) * (vol / 0.3)
    r = client.post(f"/v1/escuta/{sid}/trecho", content=pcm(audio), headers=TOK)
    assert r.status_code == 200
    return r.json()


def test_escuta_separa_quem_comecou_de_outra_voz(client):
    sid = client.post("/v1/escuta", headers=TOK).json()["escuta"]
    assert _trecho(client, sid, 200, vol=0.001)["estado"] == "silencio"
    assert _trecho(client, sid, 200)["estado"] == "referencia"
    assert _trecho(client, sid, 205)["estado"] == "alvo"
    assert _trecho(client, sid, 2500)["estado"] == "outra"  # a TV
    assert _trecho(client, sid, 200, vol=0.002)["estado"] == "silencio"
    assert client.delete(f"/v1/escuta/{sid}", headers=TOK).json() == {"ok": True}
    assert client.post(f"/v1/escuta/{sid}/trecho", content=pcm(tom(200)), headers=TOK).status_code == 404


def test_escuta_usa_o_perfil_de_quem_e_cadastrado(client):
    r = falar(client, 200)
    client.post(f"/v1/pessoas/thiago/gravacoes/{r['clip']}?nome=Thiago", headers=TOK)
    sid = client.post("/v1/escuta", headers=TOK).json()["escuta"]
    assert _trecho(client, sid, 200)["pessoa"] == "thiago"
    assert _trecho(client, sid, 200)["estado"] == "alvo"
