# ai-home-automation

Orquestrador de IA para a casa e, depois, outras áreas do dia a dia.

O Home Assistant é a fonte da verdade da casa e roda numa VM UTM no Mac mini. Este serviço recebe pedidos em linguagem natural, usa o Claude para decidir o que fazer e age na casa pelas tools que o MCP Server oficial do Home Assistant expõe, descobertas a cada pedido.

## Arquitetura

```
pedido ─► agente de entrada (Haiku, rápido)
            ├─ tools da casa (MCP do HA) ─► resolve na mesma chamada
            └─ pesquisa__perguntar ─► agente de pesquisa (Sonnet + busca na web)
```

O agente de entrada é o orquestrador: um assistente geral que já tem as tools da casa. Comandos da casa, que são a maioria, custam uma chamada de modelo rápido. Especialistas entram como tools e só são acionados quando o pedido sai da casa e precisa de informação atual; aí há uma segunda chamada, num caso que tolera mais espera. Ver [decisões](docs/decisoes.md).

## Estado

- **Agente de voz no próprio HA:** configuração manual, ver [guia de voz](docs/guia-voz.md).
- **Satélite de voz ESP32-S3-BOX-3B:** ver [guia do BOX-3](docs/guia-box3.md). A integração `custom_components/orquestrador` faz do orquestrador o agente de conversa do Assist.
- **Quem está falando (opcional):** serviço `voz` local que identifica o Thiago ou a Leila pela voz, sem trocar a transcrição. Ver [guia](docs/guia-identificar-falante.md).
- **Integrações pessoais:** MCPs de cada pessoa (agenda, e-mail) em `config/pessoal.yaml`, fora do Git, escolhidos por quem está falando. Ver [guia](docs/guia-integracoes-pessoais.md).
- **Google Agenda (opcional):** cada pessoa conecta a própria agenda pelo Telegram; o assistente lê e marca compromissos. Ver [guia](docs/guia-google.md).
- **Lembretes, alarmes e ações agendadas:** "me lembra daqui a 10 minutos", "liga o ar às 22h", "me acorda amanhã às 7". Avisa no Telegram ou nos alto-falantes da casa. Ver [decisões](docs/decisoes.md).
- **Canais de aviso no HA:** entidades `notify` para o Telegram de cada pessoa e para os alto-falantes, para usar em qualquer automação ("umidade abaixo de 40%, avisa no Telegram"). Ver [guia](docs/guia-avisos.md).
- **Telegram (opcional):** conversar com o assistente por texto de fora de casa e receber avisos no celular, do assistente ou de automações do HA. Ver [guia](docs/guia-telegram.md).
- **Orquestrador (este código):** API, página de teste, Postgres, log de ações e domínio casa via MCP. Falta a chave do Claude e o token do HA para o primeiro fluxo real. Ver [o que revisar](docs/revisar.md).

## Como rodar no Mac mini

Pré-requisitos: OrbStack e git.

```
cp .env.example .env        # preencha ANTHROPIC_API_KEY, HA_URL, HA_TOKEN e API_TOKEN
cp config/pessoal.example.yaml config/pessoal.yaml   # quem mora na casa (fora do Git)
./scripts/deploy.sh         # docker compose up -d --build, gravando a versão do commit
curl http://localhost:8000/health
```

Para conferir se a atualização entrou, pergunte ao assistente "qual é a sua versão?". Ele responde com o commit e a data; o `/health` mostra o mesmo em `versao`.

Página de teste: `http://localhost:8000`. Em Configuração, cole o `API_TOKEN` e, em Usuário, o `web` da pessoa no `config/pessoal.yaml`.

## Desenvolvimento

```
uv sync
uv run pytest
```

Testes do serviço de voz (num venv à parte, sem torch): `pip install fastapi httpx numpy pytest` e `cd voz && pytest`.

Testes da integração do HA (precisa de `pip install pytest-homeassistant-custom-component` num venv à parte): `PYTHONPATH=. pytest tests_ha`.

Os testes usam um LLM falso, SQLite e um servidor MCP local; não gastam API nem mexem na casa. Para comparar modelos com pedidos reais: `uv run python scripts/frases.py` (gasta tokens).

## Estrutura

```
app/
  main.py               FastAPI: /health, /v1/messages, /v1/notificacoes, página de teste
  orchestrator.py       agente de entrada: laço LLM + tools, histórico, log de ações, custo
  contracts.py          InboundMessage, Reply, ToolProvider, LLMClient
  llm/anthropic_client.py
  domains/casa.py       tools do MCP do Home Assistant
  agents/pesquisa.py    agente de pesquisa com busca na web, exposto como tool
  db.py                 users, identities, sessions, messages, actions, agendamentos
  channels/web/         página de teste
  channels/telegram.py  bot do Telegram (long polling), notificações e a tool notificar__
  agendador.py          lembretes, alarmes e ações agendadas: tools lembretes__ e o laço que entrega na hora
  cadastro.py           cadastro da pessoa: código para conectar o Telegram e ficha de dados
  domains/agenda.py     agenda do Google pelo MCP oficial (leitura e escrita) ou por iCal (só leitura)
  google.py             login do Google por pessoa (OAuth, colando o retorno no Telegram)
voz/                    serviço de identificação de voz (container próprio, opcional)
custom_components/
  orquestrador/         integração do HA: agente de conversa que repassa ao orquestrador
                        fala para texto que identifica quem fala
                        e canais de aviso (notify) para Telegram e alto-falantes
config/assistente.yaml  instruções e preços, sem dados pessoais
config/pessoal.yaml     quem mora na casa, por onde fala (web, Telegram) e integrações, com segredos
                        (fora do Git; ver pessoal.example.yaml)
app/domains/mcp.py      domínio genérico sobre um servidor MCP
app/pessoal.py          escolhe as integrações de quem está pedindo
docs/                   visão, decisões, guia de voz, o que revisar
```

## Segredos

Nada de token, chave de API ou senha no Git. Configuração local fica em `.env`, que está no `.gitignore`.
