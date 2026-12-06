"""Constantes da integração Orquestrador de IA."""

DOMAIN = "orquestrador"

CONF_URL = "url"
CONF_API_TOKEN = "api_token"
CONF_USER_ID = "external_user_id"

DEFAULT_URL = "http://192.168.0.10:8000"
DEFAULT_USER_ID = "casa"

# Canal com que o HA se identifica para o orquestrador (config/assistente.yaml).
CHANNEL = "ha"

# Tempo máximo esperando o orquestrador. Pedidos com várias tools podem levar alguns segundos.
TIMEOUT_S = 60
