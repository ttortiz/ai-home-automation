"""Configuração vinda do ambiente (.env) e do arquivo YAML do assistente."""

import re
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from dotenv import dotenv_values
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
    personal_file: Path = Path("config/pessoal.env")
    max_tool_rounds: int = 8
    log_level: str = "INFO"
    timezone: str = "UTC"

    @property
    def ha_mcp_url(self) -> str:
        return self.ha_url.rstrip("/") + self.ha_mcp_path


@lru_cache
def get_settings() -> Settings:
    return Settings()


# Placeholders no YAML: ${NOME} ou ${NOME:-padrão}. Os valores vêm de config/pessoal.env,
# arquivo só com dados pessoais, fora do Git (modelo em config/pessoal.example.env).
_PLACEHOLDER = re.compile(r"\$\{([A-Z0-9_]+)(?::-([^}]*))?\}")


def expand_placeholders(text: str, values: Mapping[str, str]) -> str:
    def repl(m: re.Match) -> str:
        name, default = m.group(1), m.group(2)
        if values.get(name):
            return values[name]
        if default is not None:
            return default
        raise ValueError(f"Placeholder ${{{name}}} sem valor: defina {name} em config/pessoal.env")

    return _PLACEHOLDER.sub(repl, text)


def load_assistant_config(path: Path, personal_file: Path = Path("config/pessoal.env")) -> dict[str, Any]:
    values = {k: v for k, v in dotenv_values(personal_file).items() if v} if personal_file.exists() else {}
    text = expand_placeholders(path.read_text(encoding="utf-8"), values)
    return yaml.safe_load(text) or {}
