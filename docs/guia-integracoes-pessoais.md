# Guia: integrações pessoais (agenda, e-mail…) por quem está falando

O assistente pode usar servidores MCP de cada pessoa da casa. Ele descobre quem está pedindo (pela [identificação de voz](guia-identificar-falante.md), ou pelo usuário do canal na página de teste) e oferece só as integrações dessa pessoa. "Quais são os meus compromissos?" olha a agenda de quem perguntou.

## Onde configurar

`config/pessoal.yaml`, que **não vai para o Git nem para a imagem Docker** (tem tokens). Parta do exemplo:

```
cp config/pessoal.example.yaml config/pessoal.yaml
```

Para cada pessoa (a chave é o nome cadastrado na voz, minúsculo e sem acento), liste os MCPs com `nome`, `url`, `headers` (por exemplo, o token) e `instrucoes`. Use o mesmo `nome` para o mesmo tipo de integração em cada pessoa (todo mundo tem `agenda`). Em `compartilhado`, ficam as integrações que qualquer pessoa pode usar, mesmo sem a voz reconhecida.

O orquestrador relê o arquivo quando ele muda, sem precisar reiniciar. Se o arquivo tiver um erro, o log mostra `config_pessoal_invalida` e a configuração anterior continua valendo.

O arquivo também diz quem mora na casa: os nomes vão para o assistente, e os campos `web` e `telegram` de cada pessoa dizem por onde ela pode falar com ele. Nada disso fica no Git.

## Regras

- **Voz reconhecida:** as integrações da pessoa e as compartilhadas.
- **Voz não reconhecida:** só as compartilhadas. Se pedirem algo pessoal, o assistente diz que não reconheceu a voz.
- **Identificação desligada:** a voz chega como o usuário `Casa (voz)`, que não tem integrações pessoais.
- **Página de teste:** vale o campo `web` da pessoa (quem digita `thiago` em Usuário é quem tem `web: thiago`).
- **Telegram:** vale o campo `telegram` da pessoa.

Lembrete: a identificação de voz não é uma senha, porque uma gravação engana. Por isso, nas `instrucoes` de integrações que agem (como enviar e-mail), peça confirmação antes.

## Agenda sem servidor MCP

Para só ler a agenda, basta o endereço secreto iCal no campo `agenda_ical` da pessoa (Google Agenda, iCloud e Outlook têm). A pessoa mesma preenche pelo Telegram, com "atualizar meus dados". Se ela tiver um MCP chamado `agenda`, ele tem prioridade.

## Servidores MCP

O orquestrador fala com servidores MCP por HTTP (Streamable HTTP), com cabeçalhos fixos, como `Authorization: Bearer …`. Para o Google (Agenda, Gmail), o login OAuth fica com o servidor MCP. O caminho mais simples é rodar um servidor MCP do Google como mais um container no Mac mini e apontar a `url` para ele.
