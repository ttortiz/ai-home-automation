# Decisões

Registro curto das decisões do projeto, mais recentes primeiro. Complementa o [documento de visão](visao.md).

## 2026-12-10: Canais de aviso como entidades notify no HA

Pedido da Leila: o HA conhecer os dois canais de aviso (Telegram e voz) para montar automações do tipo "quando a umidade baixar, avisa em tal lugar", sem o assistente no meio.

1. **Integração do HA 0.7.0 cria entidades `notify`**: uma de Telegram por pessoa (e uma para todos) e uma dos alto-falantes. Numa automação, é a ação padrão `notify.send_message`, que aparece no editor visual em Notificações. Nada de `rest_command` no `configuration.yaml`.
2. **Telegram passa pelo orquestrador** (`POST /v1/notificacoes`), que é quem tem o bot e sabe quem tem Telegram. A lista de pessoas vem do `/health` quando a integração carrega; se o orquestrador estiver fora, só a parte notify tenta de novo, sem derrubar o agente de conversa.
3. **Alto-falantes ficam no próprio HA** (`assist_satellite.announce` em todos os satélites), sem ida e volta ao orquestrador. Funciona mesmo com ele fora do ar.

## 2026-12-09: Lembretes, alarmes e ações agendadas

Pedido da Leila: "me lembra daqui a 10 minutos", "liga o ar daqui a 10 minutos", "define um alarme", com cuidado para o agendador não ficar lento com o tempo.

1. **Tabela `agendamentos` no Postgres**, para nada se perder num deploy. Um agendamento é um lembrete (recado) ou uma ação (instrução para o assistente), com hora em UTC, por onde avisar (Telegram, alto-falantes da casa ou ambos) e dias da semana para repetir (despertador).
2. **Sem varrer o banco.** O agendador guarda em memória só a hora do próximo e dorme até ela; acorda no máximo a cada minuto só para conferir o relógio (o Mac mini pode dormir), sem consultar o banco. Vai ao banco quando a hora chega, quando o app sobe, ou quando algo é cancelado; um agendamento novo só ajusta a hora em memória. Fica um laço só no processo, sem Celery, Redis ou APScheduler.
3. **Índice parcial `ix_agendamentos_pendentes` (`quando` onde `status = 'pendente'`).** Todas as consultas olham só os pendentes, que são poucos; os feitos acumulam sem pesar. Testado no Postgres com 300 mil feitos: próxima hora, vencidos e lista em menos de 0,1 ms. O `'pendente'` vai literal na consulta, porque com parâmetro o plano genérico do asyncpg não usaria o índice parcial. Histórico com mais de 90 dias é apagado quando o app sobe.
4. **Ação executada pelo próprio assistente na hora**, com as tools de quem agendou, numa conversa nova sem ninguém do outro lado (canal `agendador`, com instruções em `config/assistente.yaml`): sem perguntas, e sem destrancar, abrir ou desarmar. O resultado vai para o Telegram. Guardar a instrução, e não a chamada exata da tool, deixa o assistente olhar o estado da casa na hora; custa uma chamada do Haiku por ação. A execução não tem as tools de agendar, para não criar laço.
5. **Atraso:** se o orquestrador estava fora na hora, até 30 minutos (`AGENDADOR_ATRASO_MAX_MIN`) ainda executa. Mais que isso, o lembrete vai pelo Telegram avisando do atraso e a ação não é feita (ligar o ar horas depois pode ser pior). Repetição perdida é pulada. Se o app cair no meio de uma execução, ela não é repetida.
6. **Alto-falantes:** os lembretes "em casa" usam `assist_satellite.announce` do HA pela API REST, nos satélites de `ANUNCIO_SATELITES` ou em todos. Padrão (pedido da Leila em 10/12): o aviso, e o resultado de uma ação, saem pelo mesmo canal do pedido, voz no alto-falante e Telegram no Telegram, a não ser que a pessoa peça outro ("me lembra no Telegram"). Se o anúncio falhar, vai no Telegram.
7. **Hora sem o relógio no prompt.** O prompt só tem a data, para o cache de prompt valer o dia todo. Tempo relativo vai em minutos e a tool calcula a hora; para horário, o modelo manda a data e hora local, e a tool avisa se já passou.
8. **Timer e alarme tocam (10/12):** tipo `alarme`. Em casa, ele fala o que é ("O timer de 2 minutos acabou."), toca um alarme de quatro toques duplos e fala de novo. O som é gerado pelo orquestrador e servido sem token em `/sons/alarme.wav`; o HA baixa por `ORQUESTRADOR_URL` ou, vazio, pelo endereço do Mac na rota até o `HA_URL`. Sem som, repete a frase com o toque padrão do HA.
9. **Ainda não:** esperar um evento ("quando a máquina terminar"); isso continua sendo automação no HA.

## 2026-12-08: Agenda pelo MCP do Google Calendar, sem gateway por enquanto

Pergunta do Thiago: usar um MCP do Google Calendar em vez da API direta, e talvez um gateway de MCPs.

1. **MCP oficial do Google** (`calendarmcp.googleapis.com`), que roda no Google: nenhum serviço novo no Mac mini, e as tools (listar, criar, mudar, apagar, responder convite, sugerir horário) vêm prontas. Substitui o código próprio sobre a Calendar API.
2. **O login continua no orquestrador**, pelo Telegram: ele guarda o refresh token de cada pessoa e abre o MCP com o token de acesso dela no `Authorization`. Um servidor só para todos, cada um na própria agenda.
3. **Sem gateway agora.** Com só HA e agenda, seria mais uma peça para manter. Fica fácil depois: cada MCP é uma URL (`GOOGLE_AGENDA_MCP_URL`, `url` no `pessoal.yaml`), então basta apontar para o gateway. Vale quando houver uns 4 MCPs ou outros clientes (Claude Desktop) usando os mesmos.
4. **Nomes de tools com ponto** (`calendar.list_events`) viram `_` para a API do Claude; o orquestrador guarda o nome original para a chamada.

## 2026-12-08: Cadastro da pessoa pelo Telegram

Pedido da Leila: além da voz, o cadastro de uma pessoa tem outros dados, pedidos pelo Telegram com passo a passo; e um comando "atualizar meus dados" que vê o que falta no `pessoal.yaml`.

1. **Voz pelo Nabu, o resto pelo Telegram.** No fim do cadastro de voz, o assistente fala um código de 6 dígitos (vale 30 minutos) para a pessoa mandar ao bot. Assim o Telegram se liga à pessoa sem ninguém copiar IDs.
2. **Ficha com roteiro fixo, sem LLM**, como as frases da voz: cada campo tem pergunta, passo a passo e validação, e a resposta vai direto para o `pessoal.yaml` (com `ruamel.yaml`, mantendo comentários, e cópia em `.bak`). A pasta `config` passou a ser montada com escrita.
3. **Campos de agora:** "sobre você" (`instrucoes`) e a agenda. A Leila pediu a agenda com leitura e escrita, então ela usa login do Google (OAuth) por pessoa (depois, pelo MCP do Google; ver acima). O Google não aceita o fluxo de "código na TV" para a Agenda, e o Mac mini não tem endereço público, então é o fluxo de app de computador: a pessoa abre o link, permite e cola de volta no Telegram o endereço `http://127.0.0.1/?code=…`. O token de longa duração vai para o `google_token`. O app no Google Cloud precisa estar "Em produção" (em "Teste" o login cai a cada 7 dias). Sem o app configurado, a agenda é pelo endereço iCal, só leitura. Ver [guia](guia-google.md). E-mail fica para depois.
4. **Mensagem com segredo é apagada** do Telegram depois de gravada.

## 2026-12-08: Dados pessoais só no pessoal.yaml

Pedido da Leila, refazendo a ideia do PR 4 (fechado) sobre o `pessoal.yaml`, em vez de um `pessoal.env`.

1. **Quem mora na casa sai do `config/assistente.yaml`.** O prompt fala em "pessoas da casa" e o orquestrador acrescenta os nomes do `pessoal.yaml`. O usuário da página de teste é o campo `web` de cada pessoa; o do Telegram, o campo `telegram`. Quando o arquivo muda, as identidades novas entram no banco sem reiniciar.
2. **Sem endereços da casa no código.** O `HA_URL` tem um padrão genérico; o real fica no `.env`. A integração do HA não sugere mais um IP.
3. **Integração do HA 0.6.0:** passo Reconfigurar (troca endereço, token ou identidade sem apagar a integração) e uma única entrada.
4. **Fica como estava:** `network_mode: host`, porque o HA continua só com IPv6. O histórico em `docs/` continua citando quem pediu cada coisa.

## 2026-12-08: Telegram para conversar e notificar

Pedido da Leila: conversar com os agentes quando estiver fora de casa e receber notificações no celular. O app Companion do HA só notificaria; o Telegram faz as duas coisas.

1. **Long polling, dentro do orquestrador.** Sem webhook, nada exposto à internet. O bot sobe junto com o app quando há `TELEGRAM_BOT_TOKEN`.
2. **Quem pode falar está no `config/pessoal.yaml`** (campo `telegram`, o ID numérico). A identidade no banco é criada na primeira mensagem, então incluir alguém não exige reiniciar. Desconhecidos recebem só o próprio ID, para facilitar o cadastro.
3. **Instruções por canal** em `config/assistente.yaml` (`canais`). No Telegram, respostas em texto puro, um pouco mais longas, e sem o atalho de "Pode continuar?", que é coisa da voz.
4. **Notificação em dois caminhos:** a tool `notificar__enviar_mensagem` para o assistente ("avisa a Leila…") e `POST /v1/notificacoes` para automações do HA.
5. **Fica para depois:** "me avisa quando…" (o assistente esperar um evento) e mensagens de voz no Telegram.

## 2026-12-08: Integrações pessoais por quem está falando

Pedido do Thiago: conectar MCPs externos (e-mail, agenda) por pessoa, usando a identificação de voz para saber de quem é o pedido.

1. **`config/pessoal.yaml` fora do Git e fora da imagem**, com exemplo versionado (`config/pessoal.example.yaml`). Ele tem os segredos das integrações. A pasta `config/` passou a ser montada no container, o que também dispensa o rebuild para mudar instruções. O `.env` continua com a infraestrutura (banco, chaves do Claude e do HA).
2. **Domínio MCP genérico** (`app/domains/mcp.py`). A casa passou a ser um caso dele.
3. **Quem pede define as tools.** Voz reconhecida: as integrações da pessoa e as compartilhadas. Voz não reconhecida: só as compartilhadas. Na página de teste, vale o usuário do canal.
4. **Tools do histórico continuam declaradas.** Se outra pessoa falar no meio da conversa, as tools usadas antes continuam declaradas (a API exige), mas a chamada volta como indisponível.

## 2026-12-07: Identificar quem está falando pela voz

Pedido do Thiago: o assistente saber se quem fala é ele ou a Leila, como algo separado da transcrição e que dê para desligar.

1. **Transcrição continua a do HA (Cloud).** A integração ganhou uma entidade de fala para texto que repassa o áudio à transcrição escolhida e manda uma cópia ao serviço de voz. O tempo de resposta fica o mesmo: a identificação começa quando a fala termina, em paralelo com o fim da transcrição, e o agente de conversa espera no máximo 1,5 s por ela.
2. **Serviço `voz` local, no mesmo repositório e em container próprio**, com o ECAPA do SpeechBrain (CPU). Fica fora da imagem do orquestrador para não carregar o PyTorch nela, e sobe só com `COMPOSE_PROFILES=voz`.
3. **O nome vai no campo `falante`**, não na identidade. O usuário continua `Casa (voz)` e a conversa não se quebra quando a outra pessoa responde; o orquestrador põe `[Falando: Nome]` antes do texto.
4. **Cadastro conversando com o assistente**, pedido pelo Thiago: "quero cadastrar uma nova pessoa", ele pergunta o nome e pede 10 frases, uma a uma. O LLM só começa o cadastro (tool `voz__cadastrar_voz`); o roteiro das frases é do orquestrador, sem LLM, e a gravação de cada resposta chega pelo `voz_clip`. O campo `continuar` da resposta faz o BOX voltar a ouvir sem a palavra de ativação. A página do serviço `voz` continua como alternativa para marcar falas do dia a dia. Em ambos os casos são gravações do próprio BOX: mesmo microfone e mesma sala do uso real.
5. **Não é autenticação.** Serve para personalizar; ações sensíveis continuam pedindo confirmação. Ver [guia](guia-identificar-falante.md).

## 2026-12-07: Aviso de pesquisa e busca obrigatória

Pedido do Thiago depois de olhar o log do dia: o agente de entrada perguntava "quer que eu pesquise?" e, numa vez, o especialista respondeu de memória enquanto o agente dizia "pela minha pesquisa".

1. **Pesquisa sem pedir licença.** O agente de entrada chama `pesquisa__perguntar` direto quando precisa.
2. **Busca sempre.** O agente de pesquisa faz pelo menos uma busca na web antes de responder. Se não buscou, o resultado chega ao agente de entrada com uma nota dizendo isso, para ele não afirmar que pesquisou.
3. **Aviso falado.** Antes de acionar um especialista lento, o orquestrador emite a fala `aviso_pesquisa` ("Estou pesquisando mais profundamente…") pelo novo `/v1/messages/stream` (NDJSON). A integração do HA (0.3.0) usa esse endpoint com streaming: com um TTS que aceita streaming (Piper ou HA Cloud recentes), o aviso é falado enquanto a pesquisa roda. O aviso tem mais de 60 letras porque é a partir daí que o HA começa a falar antes de a resposta terminar.

## 2026-12-07: Fluidez da conversa por voz

Pedido do Thiago: o assistente começava a responder quando ele ainda estava pensando, e aumentar a espera do fim de fala pioraria a conversa.

1. **Frase cortada vira "Pode continuar?".** Se a frase termina numa palavra que não fecha frase (artigo, preposição, conjunção: "liga a luz do"), o orquestrador responde "Pode continuar?" sem chamar o LLM, e o BOX volta a ouvir porque a resposta é uma pergunta. O pedaço seguinte chega na mesma conversa e o LLM junta as partes. Casos mais sutis ficam com o LLM, instruído no prompt. A detecção de fim de fala do BOX continua no padrão.
2. **Comando de parar.** "Pare", "chega", "cancela", "esquece" e parecidos, como frase inteira, são resolvidos sem chamar o LLM e sem gravar no histórico. Por preferência do Thiago, ele responde só "Pronto." (`resposta_ao_parar` em `config/assistente.yaml`). Com o valor vazio, o orquestrador devolve `silencio: true`, a integração do HA (0.2.0) responde sem fala e o pipeline pula o TTS.

## 2026-12-07: Agente de entrada rápido com especialistas como tools

Decidido com o Thiago, por custo e tempo de resposta. Um roteador LLM seguido de um agente colocaria duas chamadas em sequência em todo pedido, inclusive nos comandos da casa, que são a maioria.

1. **O orquestrador é o agente de entrada.** Modelo rápido (`claude-haiku-5-5`, esforço `low`) com as tools do HA. Pedidos da casa se resolvem direto, sem passar por outro agente.
2. **Prompt de assistente geral que também controla a casa**, para não responder "só sei falar da casa".
3. **Especialistas como tools.** O primeiro é o agente de pesquisa (`claude-sonnet-5-5` com busca na web), chamado pela tool `pesquisa__perguntar` só quando o pedido precisa de informação atual. Cada chamada é uma conversa nova; o agente de entrada passa o contexto na pergunta. O custo dele vai para o log (`specialist_usage`).
4. **Cache de prompt** automático, com a lista de tools em ordem fixa (casa, depois especialistas) para o prefixo não mudar entre pedidos.
5. **Fica para depois:** o atalho de intents locais do HA ("preferir tratar comandos localmente"), porque o Thiago não confia nele; e o streaming da resposta até o TTS, que exige mudar a API e a integração do HA. O log `request_done` mede o tempo de cada pedido para comparar.

Substitui o item 1 de 2026-11-29 ("sem agentes separados na v1").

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

## Aviso de pesquisa falado na hora (integração 0.5.0)

Com o streaming de TTS, o aviso "Estou pesquisando…" só tocava no fim do processamento, colado na resposta. Agora, quando o pedido vem de um satélite (BOX-3) e o orquestrador manda uma fala intermediária, a integração encerra o pedido na hora com o aviso como resposta, e o satélite fala já. A integração continua lendo o orquestrador em segundo plano, espera o satélite voltar a "idle" (para não cortar o aviso) e fala a resposta com `assist_satellite.announce`, sem o som de aviso. Se a resposta for uma pergunta, usa `assist_satellite.start_conversation`, que reabre o microfone; a réplica chega numa conversa nova do HA, então a integração guarda a sessão do orquestrador por satélite por 2 minutos. Sem satélite (chat de texto), nada muda: só a resposta final.

## "Nabu, pare" encerra a conversa com "Ok."

Quando a conversa continua sozinha (o microfone reabre) e a pessoa já está falando com outra pessoa, ela diz "Nabu, pare". O nome "Nabu" no começo ou no fim da frase é ignorado, e também valem "pare de escutar" e "não é com você". A resposta ao parar virou "Ok." e não reabre o microfone. O pipeline do HA não captura "pare" com as intenções locais (só "cancela" e "esquece", que o HA também encerra).

## 2026-12-11: Nabu cortando a fala e fazendo pergunta avulsa

Pedido da Leila: o Nabu parava no meio da fala e fazia uma pergunta que não tinha a ver. O histórico das conversas no Mac mini mostrou três causas somadas.

1. **"Pode continuar?" com falso positivo.** A regra de frase cortada tirava os acentos antes de olhar a última palavra, então "está" virava "esta" e "é" virava "e", e perguntas inteiras ("Como é que você está?") recebiam "Pode continuar?". Agora os acentos contam e uma frase que termina em "?" nunca é cortada.
2. **Oferta genérica reabria o microfone.** O modelo ainda terminava respostas com "Quer que eu faça mais alguma coisa?", o que reabre a escuta sem wake word, e o BOX captava TV e conversa do ambiente. O orquestrador agora tira essa oferta do fim da resposta (`strip_offer` em `app/turns.py`); perguntas de verdade ("Qual luz?") continuam.
3. **Fim de fala do BOX.** Continua em "default" (0,7 s de silêncio) até decisão; "relaxed" espera 1,25 s.

## 2026-12-11: Comandos básicos mais rápidos

Pedido da Leila: o Nabu parecia mais lento em comandos básicos. As medições mostraram o orquestrador igual a antes (~3 a 4 s num comando da casa, com 2 chamadas ao LLM). O "relaxed" do fim de fala soma ~0,5 s por frase.

1. **Confirmação direta.** Quando a primeira rodada do LLM só liga ou desliga algo (`HassTurnOn`/`HassTurnOff`) e o HA confirma que deu certo, a resposta é "Pronto, desliguei Ar Sala." sem a segunda chamada ao LLM. Com falha, ou com qualquer outra tool junto, o LLM escreve a resposta como antes.
2. **Cache do prompt por 1 hora.** Com 5 minutos, quase todo comando regravava o system prompt e as tools (~10 mil tokens), porque os pedidos na casa vêm espaçados.
