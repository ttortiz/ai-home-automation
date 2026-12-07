"""Testes da API HTTP: token, identidade e health."""

import pytest
from fastapi.testclient import TestClient

from app import main
from app.settings import get_settings


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/api.db")
    monkeypatch.setenv("API_TOKEN", "segredo-de-teste")
    monkeypatch.setenv("HA_URL", "http://127.0.0.1:9")  # porta fechada: HA "fora do ar"
    monkeypatch.setenv("HA_TOKEN", "")
    get_settings.cache_clear()
    with TestClient(main.app) as c:
        yield c
    get_settings.cache_clear()


def test_health_reports_degraded_without_ha(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["db"] is True
    assert body["ha"]["ok"] is False
    assert body["status"] == "degradado"


def test_messages_requires_token(client):
    r = client.post("/v1/messages", json={"channel": "web", "external_user_id": "thiago", "text": "oi"})
    assert r.status_code == 401


def test_unknown_user_is_forbidden(client):
    r = client.post(
        "/v1/messages",
        headers={"X-API-Key": "segredo-de-teste"},
        json={"channel": "web", "external_user_id": "intruso", "text": "oi"},
    )
    assert r.status_code == 403


def test_web_page(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "Casa IA" in r.text


def test_stream_sends_notice_then_final(client):
    """O endpoint em NDJSON repassa as falas intermediárias antes da resposta final."""

    async def fake_handle(msg, on_text=None):
        from app.contracts import Reply

        await on_text("Estou pesquisando.")
        return Reply(session_id="s1", text="Achei.")

    main.app.state.orchestrator.handle = fake_handle
    r = client.post(
        "/v1/messages/stream",
        headers={"X-API-Key": "segredo-de-teste"},
        json={"channel": "web", "external_user_id": "thiago", "text": "pesquisa algo"},
    )
    import json

    events = [json.loads(line) for line in r.text.splitlines() if line]
    assert [e["tipo"] for e in events] == ["fala", "fim"]
    assert events[0]["texto"] == "Estou pesquisando."
    assert events[1]["text"] == "Achei." and events[1]["session_id"] == "s1"


def test_stream_unknown_user(client):
    r = client.post(
        "/v1/messages/stream",
        headers={"X-API-Key": "segredo-de-teste"},
        json={"channel": "web", "external_user_id": "intruso", "text": "oi"},
    )
    assert '"tipo": "erro"' in r.text and "403" in r.text
