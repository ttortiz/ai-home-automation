"""Configuração vinda do ambiente (.env) e do arquivo YAML do assistente."""

import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Banco
    database_url: str = "postgresql+asyncpg://nucleo:nucleo@localhost:5432/nucleo"

    # Home Assistant. Endereço vem do .env (HA_URL); sem padrão ligado a uma casa.
    ha_url: str = "http://homeassistant.local:8123"
    ha_mcp_path: str = "/api/mcp/assist"
    ha_token: str = ""

    # Claude. A chave pode vir de ANTHROPIC_API_KEY, lida pelo próprio SDK.
    llm_model: str = "claude-sonnet-5-5"
    llm_effort: str = "low"
    llm_max_tokens: int = 16000
    llm_use_fallbacks: bool = True

    # Acesso à API: token compartilhado enviado no header X-API-Key.
    api_token: str = ""

    assistant_config: Path = Path("config/assistente.yaml")
    max_tool_rounds: int = 8
    log_level: str = "INFO"
    timezone: str = "UTC"

    @property
    def ha_mcp_url(self) -> str:
        return self.ha_url.rstrip("/") + self.ha_mcp_path


@lru_cache
def get_settings() -> Settings:
    return Settings()


def load_assistant_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        example = path.with_name(path.stem + ".example" + path.suffix)
        logging.getLogger(__name__).warning("assistant_config_missing", extra={"path": str(path), "using": str(example)})
        path = example
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}
