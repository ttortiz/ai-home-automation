# Ecossistema Pessoal de IA e Casa Inteligente

**Documento de visão e arquitetura**\
**Versão:** 1.1\
**Atualizado:** 29/11/2026

## 1. O que é o projeto

Uma plataforma pessoal de inteligência artificial baseada em um
**orquestrador central e agentes especializados**, capaz de integrar
serviços, ferramentas, informações e interfaces do cotidiano. A
automação residencial é a primeira aplicação, mas não limita o escopo.

O sistema recebe solicitações em linguagem natural, interpreta o
objetivo, utiliza contexto, responde diretamente ou aciona agentes e
ferramentas, acompanha a execução e consolida o resultado.

## 2. Objetivos

-   Ter um único núcleo inteligente atendendo diferentes canais.
-   Adicionar agentes, integrações e canais sem reescrever o núcleo.
-   Separar responsabilidades entre orquestrador, agentes, tools, canais
    e sistemas externos.
-   Permitir que a IA consulte sistemas e execute ações autorizadas, não
    apenas responda.
-   Manter automações domésticas essenciais locais, mesmo quando a IA ou
    internet estiver indisponível.
-   Equilibrar privacidade, qualidade e custo, priorizando soluções
    locais quando fizer sentido.
-   Evitar complexidade prematura: construir e evoluir com base em
    necessidades reais.
-   Manter o sistema recuperável, documentado e confiável.

## 3. O que não é

-   Não é apenas automação residencial nem um substituto do Home
    Assistant.
-   Não é um conjunto de chatbots isolados.
-   Não depende de uma interface única.
-   Não exige agentes como processos, containers ou servidores
    separados.
-   Não começa como uma arquitetura complexa de microserviços.
-   Não exige frontend próprio completo desde o início.

## 4. Princípios arquiteturais

-   **Orquestrador independente:** Home Assistant é integração/tool, não
    o cérebro geral.
-   **Agentes como unidades lógicas:** responsabilidades e contratos
    definidos, inicialmente compartilhando infraestrutura.
-   **Tools como capacidades:** meios de consultar ou executar operações
    em sistemas.
-   **Descoberta dinâmica quando possível:** evitar duplicar e cadastrar
    manualmente capacidades mantidas por sistemas integrados.
-   **Canais desacoplados:** cada interface é um adaptador para o mesmo
    núcleo.
-   **Fonte da verdade:** cada sistema continua responsável por seus
    próprios dados e estados.
-   **Evolução gradual:** adicionar complexidade somente quando houver
    motivo concreto.

## 5. Arquitetura lógica

``` mermaid
flowchart TD
    C[Canais] --> O[Orquestrador central]
    O --> A[Agentes especializados]
    O --> M[Contexto e memória]
    A --> T[Tools e integrações]
    T --> S[Sistemas e serviços]
    O --> L[Modelos de IA]
    A --> L
```

### Canais

Adaptadores independentes previstos:

-   **iPad/web:** interface de teste/conversa; dashboard residencial
    permanece no Home Assistant.
-   **Siri / Apple Shortcuts:** ditado, envio ao orquestrador e
    fala/apresentação da resposta.
-   **WhatsApp:** canal conversacional, preferencialmente via integração
    oficial após avaliar requisitos e custos.
-   **ESP32-S3-BOX-3:** canal de voz.
-   **Alexa/Echo:** integração a avaliar, mantendo o ecossistema
    existente.

### Orquestrador central

Responsável por receber pedidos, identificar usuário/canal/sessão,
interpretar intenção e contexto, decidir se responde ou delega,
coordenar agentes e tools, combinar resultados, gerenciar contexto e
retornar resposta adequada. Deve permanecer independente de Home
Assistant, canais, integrações e provedor de LLM.

### Agentes

Agentes são módulos lógicos especializados, inicialmente coordenados
pelo orquestrador central.

**Agente Casa** - Consultar informações e estados residenciais. -
Controlar dispositivos, cenas e automações disponíveis. - Interpretar
pedidos relativos à casa. - Utilizar capacidades disponibilizadas pelo
Home Assistant. - Acessar dinamicamente as ferramentas do MCP do Home
Assistant, sem catálogo local manual de devices, entidades e ações.

**Agente Pessoal** - Tarefas, organização, agenda (quando integrada),
planejamento e informações pessoais.

**Agente de Compras** - Pesquisar produtos, comparar opções, considerar
preferências e orçamento e apoiar decisões de compra.

Novos agentes poderão ser adicionados conforme necessidades reais. Cada
agente é uma unidade lógica independente, mas não necessariamente um
processo ou serviço separado. A separação física poderá ocorrer
futuramente por motivos concretos de isolamento, recursos, escala ou
operação.

### Tools e integrações

Tools são capacidades usadas para consultar informações ou executar
operações. Podem ser implementadas com MCP, APIs, SDKs, bibliotecas
locais ou serviços específicos.

#### Estratégia Home Assistant

-   O Home Assistant continua sendo a fonte da verdade para
    dispositivos, entidades, estados, cenas, automações e capacidades
    residenciais.
-   O Agente Casa consome dinamicamente as ferramentas disponibilizadas
    pelo MCP do Home Assistant.
-   Não cadastrar manualmente cada novo dispositivo ou ação no nosso
    serviço.
-   Manter no serviço a conexão, credenciais e instruções/configurações
    necessárias, não uma cópia do catálogo residencial.
-   Avaliar na implementação quais conjuntos de ferramentas e endpoints
    MCP atendem melhor ao escopo.

#### Segurança inicial --- sem overengineering

Nesta fase, não construir um Policy Engine, Safety Gateway ou sistema
genérico de confirmações antes de haver necessidade concreta.

Inicialmente, limites e comportamentos serão definidos por instruções e
configurações simples dos agentes. Ações sensíveis devem exigir
confirmação explícita. Segredos não devem entrar no Git; evitar acesso
administrativo quando um escopo mais restrito atender. Controles
técnicos mais robustos poderão ser adicionados se experiência, risco ou
expansão justificarem.

## 6. Contexto, memória e persistência

Tipos de contexto possíveis, com escopos separados:

-   Contexto de sessão/tarefa.
-   Histórico conversacional.
-   Memória pessoal.
-   Memória operacional.
-   Contexto de projetos.

Persistência inicial candidata: PostgreSQL local. Banco vetorial ou
`pgvector` só será adicionado quando houver caso de uso que justifique.

## 7. Modelos de IA

Inicialmente, modelos via APIs externas. A arquitetura deverá permitir
troca e combinação de provedores, seleção de modelos por tarefa, modelos
locais quando fizerem sentido, limites de consumo e fallback futuro. A
lógica dos agentes não deve ficar profundamente acoplada a um modelo
específico.

## 8. Arquitetura física inicial

-   **Mac mini Apple Silicon, 16 GB RAM, SSD 256 GB:** servidor
    doméstico inicial.
-   **Home Assistant OS:** VM no UTM, responsável pela casa e
    automações.
-   **Serviços do ecossistema:** inicialmente poderão executar no macOS
    em containers Docker/Compose --- orquestrador, API, agentes,
    persistência e adaptadores.
-   Agentes não precisam de containers separados no início.
-   Modelos de IA inicialmente consumidos via API.
-   Rede local como caminho principal de comunicação.
-   Acesso remoto será desenhado separadamente; não expor serviços
    improvisadamente à internet.

## 9. Dashboard residencial e interface de IA

**Dashboard residencial:** interface nativa do Home Assistant em iPad
fixo na parede, mostrando cômodos, devices, estados, sensores, cenas e
controles.

**Interface de IA:** começar com uma interface simples de teste. Não
construir frontend próprio completo até requisitos reais justificarem.

## 10. Exemplo de fluxo

Pedido: "Apague as luzes e me diga se vai chover."

1.  Canal encaminha ao orquestrador.
2.  Orquestrador identifica duas tarefas: residencial e meteorológica.
3.  Encaminha a tarefa da casa ao Agente Casa.
4.  Agente Casa usa as ferramentas MCP disponíveis dinamicamente para
    identificar/executar a ação.
5.  A consulta meteorológica usa a capacidade de clima disponível.
6.  Se independentes, as tarefas podem ocorrer em paralelo.
7.  Orquestrador combina os resultados e responde.

## 11. Roadmap

### Fase 0 --- Fundação

Estabilizar Home Assistant, VM, backups, recuperação, inicialização e
ambiente de desenvolvimento.

### Fase 1 --- Inventário e conectividade

Organizar dispositivos, áreas, entidades, integrações e conectividade;
consolidar Zigbee.

### Fase 2 --- Fundação do orquestrador

Criar repositório e estrutura modular; preparar Docker Compose;
implementar API, configuração, health checks, logs, tratamento de erros
e persistência; definir contratos básicos de canais, sessões, agentes e
integrações.

### Fase 3 --- Primeiro fluxo ponta a ponta

Integrar LLM; sessão e contexto; Agente Casa; integração MCP com HA;
consultas e depois ações; interface simples de teste. Validar pedido →
interpretação → tool → resultado → resposta.

### Fase 4 --- Agentes e capacidades

Agente Pessoal, Agente de Compras, ferramentas adicionais, memória e
delegação gradual.

### Fase 5 --- Canais

iPad/web, Siri/Shortcuts, WhatsApp oficial (após avaliação),
ESP32-S3-BOX-3 e Alexa conforme escopo.

### Fase 6 --- Expansão

Novas automações e integrações, agentes, monitoramento, recuperação,
segurança e otimização de custos. Separar serviços apenas quando
justificado.

## 12. Estado atual

### Concluído

-   Mac mini preparado como servidor inicial.
-   Home Assistant OS instalado em VM UTM e acessível localmente.
-   Backups automáticos configurados.
-   Backup inicial externo e kit/chave de emergência guardados.
-   Mac configurado para evitar repouso automático.
-   UTM adicionado aos itens de inicialização.
-   Atalho para iniciar a VM testado manualmente.
-   Sonoff Zigbee 3.0 Dongle Plus V2 conectado ao UTM.
-   ZHA configurado e funcionando.
-   Pareamento Zigbee de teste realizado.

### Em andamento ou pendente

-   Inventário e organização dos dispositivos.
-   Limpeza/organização de entidades e cenas antigas Tuya/Smart Life.
-   Validar inicialização automática da VM após login.
-   Confirmar estado do Companion App no iPad.
-   Criar repositório Git e ambiente do orquestrador.
-   Verificar Git, Python, Docker e Docker Compose no Mac mini.
-   Implementar a fundação do serviço central.

## 13. Decisões atuais e pontos em aberto

### Decisões atuais

-   Orquestrador independente do Home Assistant.
-   HA é integração, não cérebro geral.
-   Agentes são módulos lógicos, não obrigatoriamente processos
    separados.
-   Orquestração inicialmente centralizada.
-   Agente Casa acessa dinamicamente o MCP do Home Assistant; evitar
    catálogo local manual de devices/tools.
-   Canais independentes.
-   Mac mini é infraestrutura inicial; HA em VM UTM.
-   LLM inicialmente via APIs.
-   Começar simples, evitando overengineering.

### Em aberto

-   Provedor/modelo inicial de LLM e orçamento.
-   Endpoint/conjunto de ferramentas MCP do HA a usar.
-   Estratégia de memória conforme os casos de uso.
-   Interface de conversa inicial.
-   Siri/Shortcuts, WhatsApp e acesso remoto seguro.
-   Pipeline de voz para ESP32-S3-BOX-3.
-   Inicialização automática e recuperação da infraestrutura.
-   Evolução dos controles de segurança conforme necessidades reais.

## 14. Princípio de evolução

Construir por etapas, com arquitetura conceitualmente sólida e
implementação pragmática. Priorizar colocar o núcleo funcionando e
validar fluxos reais. Adicionar componentes e complexidade quando uma
necessidade concreta surgir, sem tentar antecipar toda a arquitetura
futura.
