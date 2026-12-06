# Guia: agente de IA por voz no Home Assistant

Passo a passo para ter o Claude respondendo por voz aos comandos da casa, só com configuração do HA (etapas V1 a V7 do plano). Leva uns 20 minutos. Tudo é feito na interface do HA (`http://homeassistant.local/`), com um usuário administrador.

## Antes de começar

- **Chave da API do Claude.** Crie em [console.anthropic.com](https://console.anthropic.com) > API Keys. Guarde no gerenciador de senhas. A mesma chave pode ir no `.env` do orquestrador, ou você cria uma segunda só para ele (melhor para separar custos).
- **Limite de gasto.** No Console, em Billing ou Limits, defina um teto mensal antes de usar.

## V1. Expor as entidades de teste ao Assist

1. Configurações > Assistentes de voz > aba **Expor**.
2. Desmarque tudo que estiver exposto e que não for de teste.
3. Exponha 3 a 5 entidades com nome e área claros (por exemplo "Luz da sala", área Sala) e a **entidade de clima** (`weather.*`).
4. Não exponha fechaduras, alarme nem portão.

Pronto quando: a lista de expostas tem só essas entidades.

## V2. Adicionar a integração Anthropic

1. Configurações > Dispositivos e serviços > **Adicionar integração** > procure **Anthropic**.
2. Cole a chave da API.
3. Na integração criada, abra o agente de conversa (ou "Adicionar agente de conversa") e configure:
   - **Controlar o Home Assistant:** marque **Assist**.
   - **Modelo:** desmarque "recomendado" se quiser escolher; para começar, o padrão serve. Se quiser igualar ao orquestrador, `claude-sonnet-5-5`.
   - **Instruções:** cole o texto abaixo.

```
Você é o assistente da casa do Thiago e da Leila. Responda sempre em português do Brasil,
de forma curta e natural, como se fosse falar em voz alta: uma ou duas frases, sem listas
nem formatação. Nunca invente estados de dispositivos. Se um pedido for ambíguo,
pergunte antes de agir. Para previsão do tempo, use a entidade de clima.
```

Pronto quando: a integração aparece em Dispositivos e serviços sem erro.

## V3. Reconhecimento e síntese de fala

Recomendação: **Home Assistant Cloud** (pago, o mais simples e com bom português).

1. Configurações > Home Assistant Cloud > entre ou assine.
2. Em Assistentes de voz, o Cloud aparece como opção de fala para texto e texto para fala.

Alternativa local, sem assinatura: instale os add-ons **Whisper** e **Piper** (Configurações > Add-ons > Loja), escolha o idioma português em cada um e adicione as integrações Wyoming que o HA oferecer. Atenção: o Whisper pode ficar lento dentro da VM.

## V4. Criar o assistente "Casa IA"

1. Configurações > Assistentes de voz > **Adicionar assistente**.
2. Nome: Casa IA. Idioma: Português (Brasil).
3. **Agente de conversa:** o da Anthropic criado no V2.
4. Ligue **"Prefer handling commands locally"** (tratar comandos localmente primeiro). Comandos simples ficam rápidos e funcionam mesmo se a API cair.
5. Fala para texto e texto para fala: as do V3, em português. Escolha uma voz.
6. Salve e marque como **assistente preferido**.

## V5. Testar por texto

Abra o Assist (ícone de conversa no canto superior direito) e teste:

- "Apague a luz da sala"
- "Vai chover amanhã?"
- "Apague as luzes e me diga se vai chover"

Se ele inventar ou errar, ajuste as instruções do V2 ou os nomes e áreas das entidades.

## V6. Testar por voz no iPhone ou iPad

No app Home Assistant, toque no Assist e segure o microfone. No iOS não há palavra de ativação; é apertar para falar.

## V7. Opcional: ESP32-S3-BOX-3

Siga o [tutorial oficial do HA](https://www.home-assistant.io/voice_control/s3_box_voice_assistant/) para instalar o firmware de voz pelo ESPHome e escolha o assistente "Casa IA".

## Depois: trocar o agente pelo orquestrador

Quando o orquestrador estiver validado, uma pequena integração customizada no HA faz dele o agente de conversa do Casa IA. O pipeline de voz e as entidades expostas continuam os mesmos.
