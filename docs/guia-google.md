# Guia: Google Agenda com leitura e escrita

Com isso, cada pessoa faz login no Google pelo Telegram, e o assistente passa a ler, marcar, mudar e desmarcar compromissos na agenda principal dela.

O login usa um "app" do Google criado uma vez, por quem cuida da casa. Sem ele (`GOOGLE_CLIENT_ID` vazio), o cadastro pede o endereço iCal da agenda, que só permite leitura.

## 1. Criar o app no Google Cloud (uma vez, uns 10 minutos)

1. Abra [console.cloud.google.com](https://console.cloud.google.com) com uma conta Google sua e crie um projeto (ex.: "Casa").
2. **Ative a API:** menu > APIs e serviços > Biblioteca > procure "Google Calendar API" > Ativar.
3. **Tela de consentimento:** menu > Google Auth Platform (ou "Tela de permissão OAuth") > Começar.
   - Nome do app: "Casa"; e-mail de suporte: o seu.
   - Público: **Externo**.
   - Contato: o seu e-mail. Aceite os termos e crie.
4. **Publique o app:** em Público, clique em **Publicar app** e confirme, para ficar "Em produção".
   Isso é importante: em "Teste", o Google derruba o login de cada pessoa a cada 7 dias. Não precisa pedir a verificação do Google. Com o app sem verificação, o login mostra um aviso, e o passo a passo do bot ensina a passar por ele.
5. **Crie o cliente:** em Clientes > Criar cliente > Tipo de aplicativo: **App para computador** > nome "Orquestrador" > Criar.
6. Copie o **ID do cliente** e a **chave secreta do cliente** para o `.env` do Mac mini:

```
GOOGLE_CLIENT_ID=123...apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=GOCSPX-...
```

7. Rode `./scripts/deploy.sh`. O `/health` mostra `"google_agenda": true`.

## 2. Cada pessoa conecta a agenda

No Telegram: "atualizar meus dados" (ou `/dados`). Se a agenda ainda não estiver conectada, o bot manda um link e o passo a passo:

1. Abrir o link e entrar com a conta Google.
2. Se aparecer "O Google não verificou este app", tocar em Avançado e continuar.
3. Permitir o acesso à Agenda.
4. Vai abrir uma página que não carrega, com endereço começando por `http://127.0.0.1`. É normal. Copiar esse endereço inteiro e colar no Telegram.

O bot troca esse código por um token de longa duração, grava no campo `google_token` da pessoa no `config/pessoal.yaml` e apaga a mensagem com o endereço.

Quem já tinha o endereço iCal passa a usar o Google com escrita depois de fazer o login; o `agenda_ical` pode ser apagado do arquivo.

## O que o assistente faz na agenda

- "O que eu tenho amanhã?", "tenho algo na sexta à tarde?"
- "Marca dentista quinta às 15h": cria o evento (1 hora, se ninguém disser a duração).
- "Muda o dentista para as 16h": procura o evento e altera.
- "Desmarca o dentista": pede confirmação antes de apagar.

Cada pessoa só mexe na própria agenda, escolhida por quem está falando (voz reconhecida ou Telegram).

## Segurança

- O `google_token` dá acesso à agenda da pessoa: fica só no `pessoal.yaml`, fora do Git e da imagem.
- Para desconectar: apagar o `google_token` do arquivo e remover o acesso em [myaccount.google.com/permissions](https://myaccount.google.com/permissions).
- Se o login parar de funcionar (por exemplo, a senha do Google mudou), "atualizar meus dados" refaz o login.
