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

# Identificação de quem fala (opções da integração).
CONF_IDENTIFICAR = "identificar_falante"
CONF_VOZ_URL = "voz_url"
CONF_STT_BASE = "stt_base"
# Transcrição de verdade, para onde o áudio é repassado. A do HA Cloud por padrão.
DEFAULT_STT_BASE = "stt.home_assistant_cloud"
VOZ_PORTA = 8100
# Quanto o agente de conversa espera pelo resultado da identificação. Ela roda em
# paralelo com o fim da transcrição, então normalmente já terminou.
VOZ_ESPERA_S = 1.5
VOZ_TIMEOUT_S = 5
