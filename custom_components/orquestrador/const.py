"""Constantes da integração Orquestrador de IA."""

DOMAIN = "orquestrador"

CONF_URL = "url"
CONF_API_TOKEN = "api_token"
CONF_USER_ID = "external_user_id"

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

# Escuta só de quem começou a falar: encerra a escuta quando, depois de a pessoa
# falar, só sobra outra voz (TV, outra pessoa) por este tempo.
CONF_ALVO_FIM_S = "alvo_fim_s"
DEFAULT_ALVO_FIM_S = 1.0
# Trechos de 1,5 s comparados a cada 0,5 s.
ALVO_JANELA_S = 1.5
ALVO_PASSO_S = 0.5
