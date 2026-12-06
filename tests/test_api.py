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
