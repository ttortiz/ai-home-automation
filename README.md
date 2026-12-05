# ai-home-automation

Orquestrador de agentes de IA para automação residencial e, depois, outras áreas do dia a dia.

O Home Assistant é a fonte da verdade da casa e roda numa VM UTM no Mac mini. Este repositório guarda o núcleo que conversa com ele: um orquestrador único, com tools por domínio, que consome dinamicamente o MCP Server oficial do Home Assistant.

## Estado

Ainda sem código. A primeira entrega é um agente de IA por voz configurado no próprio Home Assistant (Assist com integração de LLM). O orquestrador vem em seguida e assume esse papel.

## Documentos

- [Visão e arquitetura](docs/visao.md)
- [Decisões](docs/decisoes.md)

## Stack prevista

- Python 3.12 com `uv`, FastAPI
- PostgreSQL
- Docker Compose no OrbStack (Mac mini)
- Cliente MCP oficial (`mcp`) apontando para `/api/mcp/assist` do Home Assistant

## Segredos

Nada de token, chave de API ou senha no Git. Configuração local fica em `.env`, que está no `.gitignore`.
