# Guia: Google Agenda com leitura e escrita (MCP do Google Calendar)

Com isso, cada pessoa faz login no Google pelo Telegram, e o assistente passa a ler, marcar, mudar e desmarcar compromissos na agenda dela.

O assistente usa o **servidor MCP oficial do Google Calendar** (`https://calendarmcp.googleapis.com/mcp/v1`), que roda no próprio Google: nada novo para subir no Mac mini. O orquestrador guarda o login de cada pessoa e abre o MCP com o token dela a cada pedido, então cada um só mexe na própria agenda.

O login usa um "app" do Google criado uma vez, por quem cuida da casa. Sem ele (`GOOGLE_CLIENT_ID` vazio), o cadastro pede o endereço iCal da agenda, que só permite leitura.

## 1. Criar o app no Google Cloud (uma vez, uns 10 minutos)

1. Abra [console.cloud.google.com](https://console.cloud.google.com) com uma conta Google sua e crie um projeto (ex.: "Casa").
2. **Ative as duas APIs:** menu > APIs e serviços > Biblioteca. Procure e ative:
   - **Google Calendar API**
   - **Calendar MCP API** (o servidor MCP; aparece como `calendarmcp.googleapis.com`)

   Com o `gcloud`: `gcloud services enable calendar-json.googleapis.com calendarmcp.googleapis.com --project=SEU_PROJETO`.
3. **Tela de consentimento:** menu > Google Auth Platform (ou "Tela de permissão OAuth") > Começar.
   - Nome do app: "Casa"; e-mail de suporte: o seu.
   - Público: **Externo**.
   - Contato: o seu e-mail. Aceite os termos e crie.
4. **Acesso a dados:** em Acesso a dados > Adicionar ou remover escopos > "Adicionar escopos manualmente", cole os quatro e salve:

```
https://www.googleapis.com/auth/calendar.calendarlist.readonly
https://www.googleapis.com/auth/calendar.events.freebusy
https://www.googleapis.com/auth/calendar.events.readonly
https://www.googleapis.com/auth/calendar.events
```

5. **Publique o app:** em Público, clique em **Publicar app** e confirme, para ficar "Em produção".
   Isso é importante: em "Teste", o Google derruba o login de cada pessoa a cada 7 dias. Não precisa pedir a verificação do Google. Com o app sem verificação, o login mostra um aviso, e o passo a passo do bot ensina a passar por ele.
6. **Crie o cliente:** em Clientes > Criar cliente > Tipo de aplicativo: **App para computador** > nome "Orquestrador" > Criar. Não use o "modo pessoal" da documentação do Google nem o tipo "Aplicativo da Web": eles servem para conectar o Claude ou o Antigravity a uma conta só, e aqui o login é de cada pessoa, pelo Telegram.
7. Copie o **ID do cliente** e a **chave secreta do cliente** para o `.env` do Mac mini:

```
GOOGLE_CLIENT_ID=123...apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=GOCSPX-...
```

8. Rode `./scripts/deploy.sh`. O `/health` mostra `"google_agenda": true`.

## 2. Cada pessoa conecta a agenda

No Telegram: "atualizar meus dados" (ou `/dados`). Se a agenda ainda não estiver conectada, o bot manda um link e o passo a passo:

1. Abrir o link e entrar com a conta Google.
2. Se aparecer "O Google não verificou este app", tocar em Avançado e continuar.
3. Permitir o acesso à Agenda.
4. Vai abrir uma página que não carrega, com endereço começando por `http://127.0.0.1`. É normal. Copiar esse endereço inteiro e colar no Telegram.

O bot troca esse código por um token de longa duração, grava no campo `google_token` da pessoa no `config/pessoal.yaml` e apaga a mensagem com o endereço.

Quem já tinha o endereço iCal passa a usar o Google com escrita depois de fazer o login; o `agenda_ical` pode ser apagado do arquivo.

## O que o assistente faz na agenda

As ferramentas vêm do MCP do Google (listar, buscar, criar, mudar, apagar e responder convites, sugerir horário livre), com o prefixo `agenda__`.


- "O que eu tenho amanhã?", "tenho algo na sexta à tarde?"
- "Marca dentista quinta às 15h": cria o evento (1 hora, se ninguém disser a duração).
- "Muda o dentista para as 16h": procura o evento e altera.
- "Desmarca o dentista": pede confirmação antes de apagar.

Cada pessoa só mexe na própria agenda, escolhida por quem está falando (voz reconhecida ou Telegram).

## Um gateway de MCPs depois

Hoje o orquestrador conecta direto em cada MCP (HA, agenda do Google, os do `pessoal.yaml`). Se um dia houver um gateway (por exemplo, o Docker MCP Gateway), basta apontar as URLs para ele: `GOOGLE_AGENDA_MCP_URL` no `.env` para a agenda, e o `url` de cada MCP no `pessoal.yaml`. O login de cada pessoa continua no orquestrador, que manda o token no `Authorization`.

## Segurança

- O `google_token` dá acesso à agenda da pessoa: fica só no `pessoal.yaml`, fora do Git e da imagem.
- Para desconectar: apagar o `google_token` do arquivo e remover o acesso em [myaccount.google.com/permissions](https://myaccount.google.com/permissions).
- Se o login parar de funcionar (por exemplo, a senha do Google mudou), "atualizar meus dados" refaz o login.
