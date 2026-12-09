# Para o Thiago revisar

Decisões que tomei sozinho na noite de 05/12 e o que depende de você. Tudo aqui é reversível.

## Pendências (só você pode fazer)

- [ ] **Chave da API do Claude:** criar em console.anthropic.com e definir um teto de gasto mensal.
- [ ] **Agente de voz no HA:** seguir o [guia de voz](guia-voz.md), etapas V1 a V7. Inclui escolher Home Assistant Cloud ou Whisper + Piper.
- [ ] **Token do HA para o orquestrador:** criar o usuário `orquestrador` (não administrador), entrar com ele, Perfil > Segurança > Tokens de acesso de longa duração > Criar. Colar em `HA_TOKEN` no `.env` do Mac mini.
- [ ] **MCP Server no HA:** Configurações > Dispositivos e serviços > Adicionar integração > Model Context Protocol Server. Deixar "Read-only" ligado no começo.
- [ ] **Chave no `.env`:** colar a chave em `ANTHROPIC_API_KEY` no `.env` do Mac mini e rodar `docker compose up -d`.
- [ ] **Testar a página:** abrir `http://localhost:8000` no Mac mini, colar o `API_TOKEN` do `.env` em Configuração e perguntar "quais luzes estão acesas?".
- [ ] **IPv4 fixo na VM** (opcional, recomendado): ver a decisão 1 abaixo.

## Decisões tomadas por mim

| # | Decisão | Por quê | Como reverter |
|---|---|---|---|
| 1 | Containers falam com o HA pelo IPv6 atual, com `network_mode: host` | A VM só tem IPv6 e a rede padrão dos containers não alcança IPv6 | Dar IPv4 fixo à VM, trocar `HA_URL` no `.env` e tirar `network_mode: host` do compose |
| 2 | Agente de entrada `claude-haiku-5-5` com esforço `low`; agente de pesquisa `claude-sonnet-5-5` (decidido com o Thiago em 07/12) | Comandos da casa precisam de resposta rápida e barata; pesquisa precisa de mais qualidade e é rara | `LLM_MODEL` e `PESQUISA_MODEL` no `.env`. Se o Haiku errar comandos, voltar `LLM_MODEL` para `claude-sonnet-5-5` |
| 3 | Fallback automático do lado do servidor ligado | Se o modelo recusar um pedido por política, a API tenta outro modelo na mesma chamada. O Haiku não tem fallback, então vale só para o agente de pesquisa (ou para o de entrada, se voltar ao Sonnet) | `LLM_USE_FALLBACKS=false` |
| 4 | Tabelas criadas no startup, sem Alembic por enquanto | Menos peças na v1; não há dados a migrar ainda | Adicionar Alembic na primeira mudança de schema |
| 5 | API protegida por um token compartilhado (`API_TOKEN`) no header `X-API-Key` | Simples e suficiente na rede local | Trocar por login quando houver acesso remoto |
| 6 | Pessoas e canais (`web`, `telegram`) em `config/pessoal.yaml`, fora do Git (desde 08/12) | Identidade desde o início, sem dados pessoais no repositório; qualquer outro é recusado com 403 | Adicionar pessoas e canais no `pessoal.yaml` |
| 7 | Uma sessão MCP por pedido | Simples; reaproveitar conexão só se a latência incomodar | Manter a sessão aberta entre pedidos |
| 8 | SDKs atuais: `anthropic` 2.x e `mcp` 2.x | São as versões publicadas hoje; a API do MCP mudou nomes na 2.x | Fixar versões menores no `pyproject.toml` |
| 9 | Porta 8000 no Mac mini, só na rede local | Sem exposição à internet, como o documento de visão pede | `--port` no Dockerfile |

## Ainda não validado

- **Anúncio no BOX-3 (lembretes e alarmes em casa, 09/12).** Usa `assist_satellite.announce` pela API REST do HA com o `HA_TOKEN`. Testado só com um HA falso. Para testar: pelo Telegram, "me lembra de beber água daqui a 1 minuto, em casa". Se não falar, veja no log `agendamento_executado` e o `resultado` na tabela `agendamentos`; o lembrete cai no Telegram como plano B.

- **Autenticação do MCP com token de longa duração.** A documentação do HA só descreve OAuth. O código envia `Authorization: Bearer <HA_TOKEN>`. Testei contra um servidor MCP local, não contra o HA. Se o HA recusar, o `/health` continua ok, mas as respostas vão dizer que a casa está indisponível e o log mostra `ha_mcp_connect_failed`. Plano B: OAuth.
- **Chamadas reais ao Claude.** Sem a chave, só testei com um LLM falso.
