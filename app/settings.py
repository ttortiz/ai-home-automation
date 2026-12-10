"""Configuração vinda do ambiente (.env) e do arquivo YAML do assistente."""

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Banco
    database_url: str = "postgresql+asyncpg://nucleo:nucleo@localhost:5432/nucleo"

    # Home Assistant. O endereço real fica no .env (HA_URL).
    ha_url: str = "http://homeassistant.local:8123"
    ha_mcp_path: str = "/api/mcp/assist"
    ha_token: str = ""

    # Claude. A chave pode vir de ANTHROPIC_API_KEY, lida pelo próprio SDK.
    # Agente de entrada: modelo rápido, porque atende os comandos da casa por voz.
    llm_model: str = "claude-haiku-5-5"
    llm_effort: str = "low"
    llm_max_tokens: int = 16000
    llm_use_fallbacks: bool = True  # ignorado no Haiku, que não tem fallback

    # Agente de pesquisa (web search), acionado pelo agente de entrada como tool.
    pesquisa_enabled: bool = True
    pesquisa_model: str = "claude-sonnet-5-5"
    pesquisa_effort: str = "low"

    # Serviço de identificação de voz (container `voz`). Ligado, o assistente ganha
    # as tools de cadastro de voz por conversa.
    voz_enabled: bool = False
    # O serviço escuta em "::" (IPv6), como o app; 127.0.0.1 é recusado dentro do container.
    voz_url: str = "http://[::1]:8100"

    # Telegram: conversar com o assistente por texto e receber notificações no celular.
    # Token do bot criado no @BotFather; vazio desliga o canal.
    telegram_bot_token: str = ""
    # Mensagens com menos que isso de intervalo continuam a mesma conversa.
    telegram_sessao_min: int = 30

    # Login do Google para a agenda com leitura e escrita pelo MCP do Google Calendar
    # (cliente OAuth "App para computador"; ver docs/guia-google.md). Vazio: iCal, só leitura.
    google_client_id: str = ""
    google_client_secret: str = ""
    # Servidor MCP da agenda. O oficial do Google; com um gateway de MCPs, aponte para ele.
    google_agenda_mcp_url: str = "https://calendarmcp.googleapis.com/mcp/v1"

    # Acesso à API: token compartilhado enviado no header X-API-Key.
    api_token: str = ""

    # Versão do código em execução, gravada na imagem pelo scripts/deploy.sh.
    app_version: str = "desconhecida"

    assistant_config: Path = Path("config/assistente.yaml")
    # Integrações por pessoa, com segredos. Fora do Git (ver config/pessoal.example.yaml).
    pessoal_config: Path = Path("config/pessoal.yaml")
    # Lembretes e ações agendadas (app/agendador.py).
    # Alto-falantes onde os lembretes "em casa" são anunciados, separados por vírgula
    # (ex.: assist_satellite.box_3_sala). Vazio = todos os assist_satellite do HA.
    anuncio_satelites: str = ""
    # Se o orquestrador estava fora na hora, até quantos minutos de atraso ainda executa.
    # Mais que isso: lembrete chega no Telegram avisando do atraso; ação não é feita.
    agendador_atraso_max_min: int = 30
    # Como o HA alcança este serviço (ex.: http://192.168.0.10:8000), para baixar o som do
    # alarme. Vazio = descobre sozinho pela rota até o HA_URL, na porta 8000.
    orquestrador_url: str = ""
    max_tool_rounds: int = 8
    log_level: str = "INFO"
    timezone: str = "America/Sao_Paulo"

    @property
    def ha_mcp_url(self) -> str:
        return self.ha_url.rstrip("/") + self.ha_mcp_path


@lru_cache
def get_settings() -> Settings:
    return Settings()


def load_assistant_config(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}
