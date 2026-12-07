# Guia: "stop" no meio da resposta do BOX-3

O firmware oficial do ESP32-S3-BOX-3 para de ouvir enquanto fala, porque o microfone e o alto-falante dividem o mesmo barramento de áudio. O firmware em [`esphome/esp32-s3-box-3-stop.yaml`](../esphome/esp32-s3-box-3-stop.yaml) resolve isso. Ele é baseado num firmware da comunidade, com áudio full duplex e cancelamento de eco, e oferece:

- **"Stop"** (em inglês) no meio da resposta: corta a fala e encerra o pedido.
- **"Okay Nabu"** no meio da resposta: corta e começa a ouvir de novo.
- Ganho do alto-falante e do microfone ajustáveis pelo HA.

Não é oficial. Para voltar ao oficial, refaça a etapa B3 do [guia do BOX-3](guia-box3.md).

## S1. ESPHome Device Builder

1. No HA: Configurações > Add-ons > **ESPHome Device Builder**. Instale, se ainda não tiver, ou atualize. Ele precisa ser a versão **2026.5 ou mais nova**.
2. Abra o add-on. Se o BOX aparecer como descoberto, clique **Adopt** (ou **Take control**) e confirme. O ESPHome cria um arquivo para o BOX e um `secrets.yaml` com o Wi-Fi.

## S2. Guardar a chave atual

1. No add-on, clique **Edit** no BOX.
2. Copie o valor de `key:` dentro de `api:` > `encryption:`. É ele que mantém o HA conectado ao BOX sem precisar adotar de novo.

## S3. Trocar o firmware

1. Ainda no editor do BOX, apague tudo e cole o conteúdo de `esphome/esp32-s3-box-3-stop.yaml` (no GitHub, botão **Raw**, depois selecionar tudo e copiar).
2. Procure `key: !secret api_key_voice_assistant` e troque por `key: "<a chave copiada no S2>"`.
3. Confira que `secrets.yaml` (botão **Secrets** no canto de cima) tem `wifi_ssid` e `wifi_password`. Se não tiver, adicione.
4. **Save** e **Install** > **Wirelessly**. A primeira compilação demora (de 10 a 20 minutos).
5. Se a instalação sem fio falhar, ligue o BOX no Mac pelo USB-C e use **Install** > **Plug into this computer** no Chrome.

## S4. Conferir e testar

1. No HA, abra o dispositivo do BOX e confira:
   - **Assistente:** Orquestrador de IA.
   - **Wake word engine location:** On device.
   - **Speaker gain:** 4 (recomendação do autor).
2. Diga "Okay Nabu, me conta uma história comprida" e, no meio da resposta, diga **"stop"**. A fala deve parar na hora.
3. Diga "Okay Nabu" no meio de outra resposta. Ele deve cortar e voltar a ouvir.

Se o "stop" disparar sozinho ou não pegar, me conte com que volume estava.
