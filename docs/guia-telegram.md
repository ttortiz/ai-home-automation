# Guia: conversar pelo Telegram e receber avisos no celular

Com o Telegram ligado, dá para:

- **Conversar com o assistente por texto, de qualquer lugar.** É o mesmo assistente da voz, com a casa, a pesquisa e as integrações pessoais de quem está escrevendo.
- **Pedir para avisar alguém:** "avisa a Leila que o jantar está pronto" ou "me manda essa receita". O assistente usa a tool `notificar__enviar_mensagem`.
- **Receber avisos do Home Assistant** (máquina de lavar terminou, porta aberta…) por uma automação que chama o orquestrador.

O bot usa long polling: o Mac mini pergunta ao Telegram se há mensagens novas. Nada fica exposto à internet e não precisa de HA Cloud nem de abrir porta no roteador.

## 1. Criar o bot (5 minutos)

1. No Telegram, abra uma conversa com **@BotFather** e mande `/newbot`.
2. Escolha um nome (ex.: "Casa") e um usuário terminado em `bot` (ex.: `casa_thiago_bot`).
3. O BotFather responde com um token como `123456:ABC-DEF...`. Cole em `TELEGRAM_BOT_TOKEN` no `.env` do Mac mini.
4. Rode `./scripts/deploy.sh`.

O token dá controle total do bot: trate como senha.

## 2. Liberar quem pode conversar

1. Cada pessoa abre o bot no Telegram e manda qualquer mensagem.
2. O bot responde "Ainda não conheço você. Seu ID do Telegram é 123456789…".
3. Coloque esse número no `config/pessoal.yaml`, no campo `telegram` da pessoa:

```yaml
pessoas:
  thiago:
    nome: Thiago
    telegram: 123456789
  leila:
    nome: Leila
    telegram: 987654321
```

O orquestrador relê o arquivo sozinho; não precisa reiniciar. Quem não está no arquivo só recebe o próprio ID, e mensagens em grupos são ignoradas.

Confira em `http://localhost:8000/health`: o campo `telegram` lista quem pode receber mensagens.

## Como a conversa funciona

- Mensagens com menos de 30 minutos de intervalo continuam a mesma conversa (`TELEGRAM_SESSAO_MIN`). `/nova` começa uma conversa do zero.
- O assistente sabe quem está escrevendo pelo ID do Telegram, então "minha agenda" é a agenda de quem escreveu.
- As respostas podem ser um pouco mais longas que na voz. As instruções do canal ficam em `config/assistente.yaml`, em `canais.telegram`.
- Por enquanto, só texto. Áudio e foto recebem um aviso.

Segurança: quem tiver o celular de vocês destravado com o Telegram aberto controla a casa como vocês. Fechaduras, alarme e portão continuam fora do que o assistente enxerga, e ações que abrem ou destrancam algo pedem confirmação.

## Avisos do Home Assistant

O orquestrador tem `POST /v1/notificacoes`, com o mesmo `API_TOKEN` da página de teste. No `configuration.yaml` do HA:

```yaml
rest_command:
  avisar:
    url: "http://[IPv6-do-Mac-mini]:8000/v1/notificacoes"
    method: POST
    headers:
      X-API-Key: !secret orquestrador_api_token
    content_type: "application/json"
    payload: '{"pessoa": "{{ pessoa }}", "texto": "{{ texto }}"}'
```

E numa automação:

```yaml
action:
  - action: rest_command.avisar
    data:
      pessoa: todos        # ou Thiago, Leila
      texto: "A máquina de lavar terminou."
```

Use o mesmo endereço que a integração do orquestrador já usa no HA. `pessoa` aceita o nome ou `todos`.

## Ainda não faz

- **"Me avisa quando…"**: o assistente ainda não consegue ficar esperando um evento para avisar depois. Ele diz isso e sugere uma automação no HA. É o próximo passo natural.
- **Mensagens de voz no Telegram.**
