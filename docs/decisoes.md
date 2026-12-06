# Decisões

Registro curto das decisões do projeto, mais recentes primeiro. Complementa o [documento de visão](visao.md).

## 2026-12-05: Primeira versão do orquestrador

Claude (Anthropic) como provedor de LLM, escolhido pelo Thiago. As demais decisões desta versão, tomadas sem revisão e reversíveis, estão em [revisar.md](revisar.md).

## 2026-11-30: Agente de voz no Home Assistant antes do orquestrador

Primeiro um agente de IA respondendo por voz, montado só com configuração do Home Assistant: integração oficial de LLM como agente de conversa do Assist, com "Prefer handling commands locally" ligado. Nada se perde depois: as entidades expostas são as mesmas que o MCP oferece ao orquestrador, as instruções do agente migram para o repositório e o pipeline de voz continua. Na Fase 5 só o agente de conversa é trocado pelo orquestrador.

## 2026-11-29: Ajustes à arquitetura

1. **Um único orquestrador com tools por domínio.** Sem agentes separados na v1. O domínio casa é o conjunto de tools do MCP do HA. Agentes Pessoal e Compras saem do roadmap até haver motivo concreto.
2. **Fase 1 em paralelo com a Fase 2.** O inventário Zigbee não bloqueia o orquestrador; basta um recorte de 3 a 5 entidades de teste.
3. **Modo "IA fora do ar".** O Assist local do HA é o plano B para comandos básicos.
4. **OrbStack em vez de Docker Desktop**, por causa dos 16 GB de RAM divididos com a VM do HA.
5. **Recuperação após queda de energia.** Login automático do macOS (FileVault desligado), religamento automático e auto-start da VM.
6. **Escopo pelas entidades expostas ao Assist.** É o controle de acesso da IA na v1. Fechaduras, alarme e portão ficam fora.
7. **Log de cada ação executada desde o início** (tabela `actions`).
8. **Identidade de usuário e canal nos contratos desde cedo** (tabelas `users` e `identities`). Nenhum canal aberto, como WhatsApp, sem isso.
9. **Voz e Alexa pelo pipeline do HA**, com o orquestrador como agente de conversa do HA. Conversa livre via Alexa exige skill própria e fica para avaliar.
10. **Clima pela entidade de clima do HA**, sem integração nova.

Sugestões menores mantidas: memória só de sessão na v1, 15 a 20 frases de teste em português desde o início, custo registrado por chamada e estado do projeto fora do documento de visão.

## 2026-11-29: Integração com o Home Assistant

- Usar o MCP Server oficial do HA (core desde 2025.2) em `/api/mcp/assist` (conjunto Device control).
- Usuário dedicado `orquestrador`, não administrador. Read-only ligado na etapa de consultas.
- A ser validado: autenticação com long-lived access token como `Authorization: Bearer`. A documentação atual descreve OAuth 2.0 com PKCE; OAuth é o plano B.
