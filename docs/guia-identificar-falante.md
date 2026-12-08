# Guia: o assistente saber quem está falando

Com isto ligado, o orquestrador recebe junto com cada pedido de voz o nome de quem falou (Thiago ou Leila) e pode responder de acordo ("meu quarto", "minha agenda"). A transcrição continua a mesma de hoje (HA Cloud); a identificação roda em paralelo, no Mac mini, sem custo de API e quase sem somar tempo.

Serve para personalizar, não como senha: uma gravação da voz de alguém engana o sistema.

## Como funciona

```
BOX-3 ─► HA: "Fala com identificação de voz" ─┬─► HA Cloud (transcrição, como hoje) ─► texto
                                              └─► serviço voz no Mac mini (ECAPA)   ─► "Thiago"
                                                                    texto + "Thiago" ─► orquestrador
```

- **Serviço `voz`** (pasta `voz/`, porta 8100): container próprio, com o modelo ECAPA do SpeechBrain. Compara a voz com as amostras cadastradas e devolve o nome, ou "não reconhecido".
- **Integração do HA** (0.4.0): ganhou a entidade de fala para texto **Fala com identificação de voz**. Ela repassa o áudio para a transcrição escolhida nas opções e manda uma cópia para o serviço `voz`.
- **Orquestrador:** recebe `falante` e coloca `[Falando: Thiago]` antes do texto. Se a outra pessoa responder na mesma conversa, ele percebe a troca. Com `VOZ_ENABLED=true`, ele também conduz o cadastro de voz por conversa.

Se o serviço `voz` estiver fora do ar ou desligado, a voz funciona igual, só sem o nome.

## I1. Subir o serviço no Mac mini

1. No `.env`, acrescente `COMPOSE_PROFILES=voz` e `VOZ_ENABLED=true` (veja o `.env.example`).
2. `git pull` e `./scripts/deploy.sh`. Na primeira vez, a imagem baixa o PyTorch (uns minutos) e o serviço baixa o modelo (uns 80 MB).
3. Confira: `curl http://localhost:8100/health` responde `"status": "ok"`.

## I2. Atualizar a integração no HA

1. Copie `custom_components/orquestrador` para o HA, como no [guia do BOX-3](guia-box3.md), e reinicie o HA.
2. Configurações > Dispositivos e serviços > **Orquestrador de IA** > **Configurar**:
   - **Identificar quem está falando:** ligado.
   - **Endereço do serviço de voz:** já vem com o IP do orquestrador na porta 8100.
   - **Transcrição usada de fato:** Home Assistant Cloud (ou a que vocês usam hoje).
3. Configurações > Assistentes de voz > o assistente do BOX > **Fala para texto:** escolha **Fala com identificação de voz**. Idioma: Português (Brasil).

Pronto quando: o BOX continua entendendo tudo como antes.

## I3. Cadastrar as vozes, conversando

Diga ao BOX: "Okay Nabu, quero cadastrar uma nova pessoa".

1. O assistente pergunta o nome. Responda, por exemplo, "Leila".
2. Ele pede 10 frases, uma de cada vez ("Frase 1 de 10. Em tom normal. Repita: …"). A pessoa repete cada uma. O microfone volta a abrir sozinho, sem precisar da palavra de ativação.
3. No fim ele diz "Pronto! Gravei 10 frases de Leila." A partir daí, ele já reconhece a voz.

Duas das frases começam com "Okay Nabu", em tom normal e mais alto. Atenção: no uso do dia a dia, o BOX detecta a palavra de ativação no próprio aparelho e normalmente só manda ao HA o áudio que vem depois dela, então a identificação trabalha com o pedido ("acende a luz…"), não com o "Okay Nabu". Para conferir no seu BOX, fale "Okay Nabu, que horas são" e ouça a gravação na página do I3b: se o "Okay Nabu" não aparecer, essas duas frases valem como amostras de tom, não da palavra de ativação.

Se uma gravação falhar, ele pede a mesma frase de novo; na segunda falha, pula para a próxima. "Cancelar" interrompe, e as frases já gravadas continuam salvas. Para melhorar o reconhecimento de alguém já cadastrado, peça para cadastrar a mesma pessoa de novo: as frases novas se somam às antigas. "Quem você conhece pela voz?" lista quem está cadastrado.

O cadastro só funciona por voz, não pela página de teste do orquestrador.

## I3b. Cadastro pela página (alternativa)

Também dá para marcar falas do dia a dia, útil para reforçar o cadastro com pedidos reais:

1. Cada um fala uns 10 pedidos no BOX, variados e no tom normal (pode ser "que horas são", "como está o tempo", qualquer coisa). Quanto mais natural, melhor.
2. No navegador, abra `http://<IP do Mac mini>:8100` e cole o `API_TOKEN` do `.env`.
3. Em **Falas recentes**, ouça cada gravação e clique **Outra…** na primeira de cada pessoa para criar o cadastro (digite "Thiago" ou "Leila"). Nas seguintes, aparecem os botões **É Thiago** e **É Leila**.
4. Descarte gravações com barulho ou com as duas vozes juntas.

Também dá para enviar um WAV de 30 segundos de fala por pessoa, mas as gravações do próprio BOX funcionam melhor, porque têm o mesmo microfone e a mesma sala.

## I4. Testar e ajustar

Fale "quem está falando comigo?". O assistente deve dizer o nome certo.

A página mostra, em cada fala recente, a pontuação de cada pessoa (0 a 1). Para ajustar o `VOZ_LIMIAR` no `.env`:

- Diz "não reconhecido" com frequência e a pontuação certa fica perto de 0,3: cadastre mais gravações ou desça o limiar para 0,30.
- Confunde vocês dois: cadastre mais gravações de cada um; se continuar, suba o limiar.

Frases muito curtas (menos de 0,7 segundo, como "pare") não são identificadas.

## Desligar

- **Só a identificação:** nas opções da integração, desligue "Identificar quem está falando". A entidade passa a só repassar o áudio.
- **Tudo:** volte a fala para texto do assistente para o Home Assistant Cloud e tire `COMPOSE_PROFILES=voz` do `.env` antes do próximo deploy. Para parar já: `docker compose stop voz`.

## Privacidade

As vozes cadastradas e as últimas 30 falas (`VOZ_RECENTES`) ficam só no volume `vozdata` do Mac mini. Com `VOZ_RECENTES=0`, nenhuma fala é guardada, mas aí o cadastro só funciona por arquivo.
