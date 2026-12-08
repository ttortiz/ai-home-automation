"""Os testes nunca usam os segredos do .env do Mac mini.

O Settings lê o .env, e variáveis de ambiente ganham dele. Sem isto, rodar os testes no
Mac mini ligava o bot de verdade (@ortizhomebot) e mandava mensagens de teste para a casa.
"""

import os

for _chave in (
    "TELEGRAM_BOT_TOKEN",
    "ANTHROPIC_API_KEY",
    "HA_TOKEN",
    "GOOGLE_CLIENT_ID",
    "GOOGLE_CLIENT_SECRET",
    "API_TOKEN",
):
    os.environ[_chave] = ""
os.environ["VOZ_ENABLED"] = "false"
