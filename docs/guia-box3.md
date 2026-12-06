# Guia: ESP32-S3-BOX-3B como satélite de voz

Objetivo: falar "Okay Nabu" perto do BOX-3B, o Home Assistant entender a frase e, no fim, quem responder ser o orquestrador (Claude + MCP do HA).

A ordem foi pensada para ter voz funcionando cedo: primeiro o BOX responde com o agente do próprio HA (etapas B1 a B4), depois trocamos o agente pelo orquestrador (B5 a B8). Se algo der errado no orquestrador, o BOX continua funcionando com o agente local.

## Antes de começar

- Mac com **Chrome ou Edge** (o Safari não tem Web Serial).
- Cabo **USB-C com dados**, ligado **direto no BOX**, não na base azul (dock).
- Senha do Wi-Fi **2,4 GHz**. O BOX não conecta em 5 GHz.
- Fala para texto e texto para fala definidos (B1).

## B1. Fala para texto e texto para fala

Escolha uma das duas:

- **Home Assistant Cloud** (pago, mensal): Configurações > Home Assistant Cloud > entrar ou assinar. Depois disso o Cloud aparece como opção de fala nos assistentes. Melhor português e nada pesa na VM.
- **Local, sem assinatura:** Configurações > Add-ons > Loja > instale **Whisper** e **Piper**. No Whisper, idioma `pt` e modelo `small-int8` (o `tiny` erra muito em português). No Piper, uma voz `pt_BR` (por exemplo `pt_BR-faber-medium`). Inicie os dois e aceite as integrações **Wyoming** que o HA descobrir.

Pronto quando: em Configurações > Assistentes de voz, ao editar um assistente, a fala para texto e o texto para fala oferecem português.

## B2. Assistente de voz inicial (agente do próprio HA)

1. Configurações > Assistentes de voz > **Adicionar assistente** (ou edite o existente).
2. Nome: `Casa`. Idioma: **Português (Brasil)**.
3. Agente de conversa: **Home Assistant**.
4. Fala para texto e texto para fala: as do B1, em português.
5. Salve e marque como **preferido**.
6. Na aba **Expor**, deixe expostas só as entidades de teste (como no [guia de voz](guia-voz.md), V1).

Teste pelo ícone do Assist (canto superior direito): "acenda a luz da sala".

## B3. Gravar o firmware no BOX-3B

1. No Mac, abra no Chrome: https://www.home-assistant.io/voice_control/s3_box_voice_assistant/
2. Clique em **Connect** **antes** de ligar o cabo. Ligue o BOX pelo USB-C e escolha a porta nova que aparecer (algo como `cu.usbmodem…`).
3. **Install Voice Assistant** > **Install**. Espere terminar (uns 2 minutos) e clique **Next**.
4. Escolha a rede 2,4 GHz, digite a senha e **Connect**.
5. Clique **Add to Home Assistant**. Se o link abrir `homeassistant.local:8123` e não carregar, troque por `http://192.168.0.28` (mantendo o resto do endereço).

Se a porta não aparecer: segure o botão **Boot** (lado esquerdo, em cima), toque no **Reset** (lado esquerdo, embaixo), solte o Boot e clique Connect de novo.

## B4. Adotar no Home Assistant e escolher a wake word

1. Configurações > Dispositivos e serviços. O **ESPHome** deve mostrar o BOX como descoberto. Clique **Configurar** > **Enviar**. Escolha a área (por exemplo Sala).
2. Abra o dispositivo do BOX (ESPHome > dispositivos > o BOX):
   - **Assistente:** `Casa` (ou "preferido").
   - **Wake word engine location:** **On device** (mais rápido).
   - **Wake word:** `Okay Nabu` (as outras opções no aparelho são "Hey Jarvis" e "Alexa").
3. Diga "Okay Nabu" e depois "acenda a luz da sala". A tela do BOX mostra ouvindo, pensando e respondendo.

Pronto quando: o BOX acende a luz e responde em português. Daqui em diante é só trocar o cérebro.

## B5. Atualizar o orquestrador no Mac mini

O orquestrador precisa conhecer o "usuário" da voz (`Casa (voz)`, canal `ha`, já em `config/assistente.yaml`).

```
cd "/Users/homeassistant/Projetos/Home Automation/ai-home-automation"
git fetch origin
git checkout claude/project-thread-e517yw   # depois do merge, use main
docker compose up -d --build
curl http://localhost:8000/health
```

Descubra o IP do Mac mini na rede (o HA vai usar esse endereço):

```
ipconfig getifaddr en0   # Wi-Fi; se estiver no cabo, en1
```

Teste do ponto de vista da voz (troque o token):

```
curl -s http://localhost:8000/v1/messages -H "X-API-Key: SEU_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"channel":"ha","external_user_id":"casa","text":"quais luzes estão acesas?"}'
```

Se a resposta disser que a casa está indisponível, falta o `HA_TOKEN` ou o MCP Server no HA (ver [o que revisar](revisar.md)).

## B6. Instalar a integração "Orquestrador de IA" no HA

1. No HA: Configurações > Add-ons > Loja > instale **Terminal & SSH** (ou "Advanced SSH & Web Terminal"), inicie e abra a interface web.
2. Cole:

```
cd /tmp && wget -O ai.tar.gz https://github.com/ttortiz/ai-home-automation/archive/refs/heads/claude/project-thread-e517yw.tar.gz \
  && tar xzf ai.tar.gz && mkdir -p /config/custom_components \
  && cp -r ai-home-automation-*/custom_components/orquestrador /config/custom_components/ \
  && ls /config/custom_components/orquestrador
```

3. Configurações > Sistema > **Reiniciar** o Home Assistant.

### Atualizações sem Terminal (HACS)

Depois que o código estiver na `main`, dá para instalar e atualizar pelo HACS em vez do comando acima:

1. Instale o [HACS](https://hacs.xyz/docs/use/) se ainda não tiver.
2. HACS > ⋮ > **Repositórios personalizados** > `https://github.com/ttortiz/ai-home-automation`, tipo **Integração**.
3. Procure "Orquestrador de IA" no HACS > **Baixar** > reinicie o HA.

Quando houver código novo, a atualização aparece em Configurações > Atualizações: é só instalar e reiniciar.

## B7. Configurar a integração

Configurações > Dispositivos e serviços > **Adicionar integração** > **Orquestrador de IA**:

- **Endereço:** `http://IP_DO_MAC:8000` (o IP do B5).
- **API_TOKEN:** o mesmo do `.env`.
- **Identidade:** `casa`.

A integração testa o `/health` e manda uma frase curta para validar token e identidade. Se der "Não consegui abrir /health", o HA não está alcançando o Mac: confira o IP e se o firewall do macOS bloqueia a porta 8000.

## B8. Assistente "Casa IA" com o orquestrador

1. Configurações > Assistentes de voz > **Adicionar assistente**. Nome: `Casa IA`. Idioma: Português (Brasil).
2. Agente de conversa: **Orquestrador de IA**.
3. Ligue **Prefer handling commands locally**: "acenda a luz" fica instantâneo pelo HA e só o que ele não entende vai ao Claude.
4. Fala: as mesmas do B1.
5. No dispositivo do BOX, troque **Assistente** para `Casa IA`.

Teste: "Okay Nabu, apague as luzes e me diga se vai chover amanhã". Se o orquestrador fizer uma pergunta, o BOX volta a ouvir sem precisar da wake word.

## Problemas comuns

- **O BOX não ouve a wake word:** confira se está em "On device" e se o assistente escolhido tem idioma definido. Reinicie o BOX pelo botão Reset.
- **Responde "Não consegui falar com o orquestrador":** o container parou ou o IP do Mac mudou. Reserve o IP do Mac no roteador.
- **Demora:** primeiro teste o mesmo pedido na página `http://localhost:8000`. Se lá também demora, é o Claude; se não, é a fala (Whisper na VM costuma ser o gargalo).
- Guia oficial de problemas: https://www.home-assistant.io/voice_control/troubleshooting_the_s3_box/
