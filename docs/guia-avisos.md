# Guia: canais de aviso nas automações do Home Assistant

A integração do orquestrador (versão 0.7.0 em diante) cria no HA uma entidade `notify` para cada canal de aviso. Assim, qualquer automação pode avisar no Telegram ou nos alto-falantes da casa, sem `rest_command` e sem YAML no `configuration.yaml`.

| Entidade | O que faz |
|---|---|
| `notify.orquestrador_de_ia_telegram_thiago` (uma por pessoa) | Mensagem no Telegram daquela pessoa |
| `notify.orquestrador_de_ia_telegram_todos` | Mensagem no Telegram de todos que têm Telegram |
| `notify.orquestrador_de_ia_alto_falantes` | O HA fala o texto em todos os satélites de voz (hoje, o BOX-3) |

As de Telegram saem pelo bot do orquestrador e só aparecem se o Telegram estiver ligado lá (`TELEGRAM_BOT_TOKEN`). A dos alto-falantes é o próprio HA chamando `assist_satellite.announce`, então funciona mesmo com o orquestrador fora do ar. Os nomes exatos podem variar: em **Configurações → Dispositivos e serviços → Entidades**, busque por "orquestrador".

## Instalar

1. No Mac mini, rode `./scripts/deploy.sh` (o orquestrador precisa estar no ar quando o HA carregar a integração, para saber quem tem Telegram).
2. No HA, atualize a integração "Orquestrador de IA" pelo HACS para a 0.7.0 e reinicie o HA.
3. Confira as entidades novas como no passo acima.

Se o orquestrador estiver fora quando o HA subir, o HA tenta de novo sozinho; o agente de conversa não é afetado. Quando alguém novo ganhar Telegram no `pessoal.yaml`, recarregue a integração (**⋮ → Recarregar**) para aparecer o canal dessa pessoa.

## Exemplo: umidade baixa

Pela interface: **Automações → Criar automação**.

- **Quando:** Entidade → Valor numérico, escolha o sensor de umidade e preencha "Abaixo de" (ex.: 40).
- **Então faça:** **Notificações → Enviar uma mensagem de notificação**, escolha o canal (ex.: "Orquestrador de IA Telegram Thiago" ou "Orquestrador de IA Alto-falantes") e escreva a mensagem.

Em YAML:

```yaml
alias: Umidade baixa na sala
triggers:
  - trigger: numeric_state
    entity_id: sensor.umidade_sala
    below: 40
actions:
  - action: notify.send_message
    target:
      entity_id:
        - notify.orquestrador_de_ia_telegram_thiago
        - notify.orquestrador_de_ia_alto_falantes
    data:
      message: "A umidade da sala está em {{ states('sensor.umidade_sala') }}%."
```

Dá para mandar para mais de um canal de uma vez, listando várias entidades. O campo `title` é opcional; se vier, vai numa linha antes da mensagem.

## Cuidados

- O aviso nos alto-falantes interrompe o que o BOX-3 estiver falando e toca a qualquer hora. Para avisos de madrugada, ponha uma condição de horário na automação.
- Se o envio falhar (Telegram fora, pessoa sem Telegram, nenhum satélite), a ação da automação dá erro e aparece no rastreamento dela.
