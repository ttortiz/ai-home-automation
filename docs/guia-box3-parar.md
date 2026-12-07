# Guia: botão de parar na tela do BOX-3

O firmware em [`esphome/esp32-s3-box-3.yaml`](../esphome/esp32-s3-box-3.yaml) é o oficial do Home Assistant com uma mudança: enquanto o BOX responde, aparece um botão vermelho de parar no meio da tela, e **um toque em qualquer parte da tela** corta a fala na hora. Fora da resposta, o toque não faz nada.

Para voltar ao oficial, refaça a etapa B3 do [guia do BOX-3](guia-box3.md).

## P1. ESPHome Device Builder

1. No HA: Configurações > Add-ons > Loja > **ESPHome Device Builder** > Instalar > Iniciar. Ligue "Mostrar na barra lateral".
2. Abra o ESPHome pela barra lateral. O BOX deve aparecer como descoberto: clique **Adopt** (ou **Take control**) > **Adopt**. Ele pede a rede Wi-Fi na primeira vez.
3. Quando ele oferecer instalar, **feche** sem instalar.

## P2. Guardar a chave e o Wi-Fi nos secrets

1. No cartão do BOX, clique **Edit** e copie o valor que aparece em `api:` > `encryption:` > `key:`.
2. Feche o editor e clique **Secrets** (canto de cima, à direita). Confira que existem `wifi_ssid` e `wifi_password`, e acrescente uma linha com a chave copiada:
   ```
   box3_api_key: "a chave copiada"
   ```
3. **Save**.

## P3. Trocar o firmware

1. No cartão do BOX, **Edit**. Apague tudo.
2. Abra `esphome/esp32-s3-box-3.yaml` no GitHub, clique **Raw**, selecione tudo, copie e cole no editor.
3. Não precisa mudar o nome: o firmware acrescenta o final do MAC sozinho, e o BOX continua `esp32-s3-box-3-bbc8d4`.
4. **Save** > **Install** > **Wirelessly**. A primeira compilação demora uns 10 minutos.
5. Se a instalação sem fio falhar, ligue o BOX no Mac pelo USB-C e use **Install** > **Plug into this computer** no Chrome.
6. Se o HA pedir a chave de criptografia do BOX, cole a mesma `box3_api_key`.

## P4. Testar

1. No dispositivo do BOX no HA, confira que o **Assistente** continua "Orquestrador de IA" e a wake word está **On device**.
2. Diga "Okay Nabu, me conta uma história". Quando ele começar a falar, a tela mostra o botão vermelho. Toque na tela: a fala para.

Se o toque não fizer nada, abra os logs do BOX no ESPHome (botão **Logs**) e me mande as linhas com `gt911`.
