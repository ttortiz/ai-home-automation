"""Cadastro da pessoa: voz pelo Nabu, o resto pelo Telegram.

Uma pessoa da casa tem: voz cadastrada (só pelo alto-falante, que é o microfone que
vai reconhecê-la), Telegram conectado e uma ficha com dados que o assistente usa
(o que saber sobre ela, a agenda). Tudo, menos a voz, fica no config/pessoal.yaml.

- Conectar o Telegram: o assistente gera um código de 6 dígitos e ensina a pessoa a
  mandá-lo ao bot. O bot reconhece o código e grava o ID do Telegram na pessoa. Fecha
  o cadastro de voz de quem ainda não tem Telegram.
- Ficha pelo Telegram: um roteiro fixo, sem LLM, pergunta campo por campo, com passo a
  passo, e grava cada resposta. "Atualizar meus dados" (ou /dados) começa o roteiro com
  o que falta; se nada faltar, repassa tudo para a pessoa poder mudar.
"""

import logging
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from app.contracts import Context, ToolResult, ToolSpec
from app.domains.agenda import AgendaInvalida, baixar
from app.pessoal import ConfigPessoal, Pessoa, slug
from app.turns import normalize

log = logging.getLogger(__name__)

CONVITE_S = 30 * 60
FICHA_S = 24 * 3600  # um roteiro parado por mais de um dia é esquecido
PULAR = {"pular", "pula", "depois", "manter", "mantem", "deixa", "deixa assim", "nao", "nao tenho", "proximo", "proxima"}
CANCELAR = {"cancelar", "cancela", "parar", "pare", "chega", "sair", "/cancelar"}


@dataclass
class Campo:
    chave: str
    titulo: str
    pergunta: str
    # Recebe o texto e o roteiro e devolve o valor a gravar, ou levanta ValueError.
    validar: Callable[[str, "Roteiro"], Awaitable[Any]]
    sensivel: bool = False  # apagar a mensagem da pessoa depois de gravar
    mostrar_atual: bool = True
    # Texto gerado na hora de perguntar (ex.: o link do login do Google).
    preparar: Callable[["Roteiro"], str] | None = None

    def preenchido(self, p: Pessoa) -> bool:
        if self.chave == "google_token":
            return bool(p.google_token) or any(m.nome == "agenda" for m in p.mcp)
        if self.chave == "agenda_ical":
            return p.tem_agenda
        return bool(getattr(p, self.chave, None))

    def editavel(self, p: Pessoa) -> bool:
        # Uma agenda por MCP não é trocada pelo Telegram.
        return not (self.chave in ("agenda_ical", "google_token") and any(m.nome == "agenda" for m in p.mcp))


async def _texto_livre(t: str, r: "Roteiro") -> str:
    t = t.strip()
    if len(t) < 3:
        raise ValueError("Escreve um pouco mais, por favor.")
    return t[:1500]


async def _agenda(t: str, r: "Roteiro") -> str:
    url = t.strip().split()[0] if t.strip() else ""
    if url.startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    if not url.startswith("https://"):
        raise ValueError("Isso não parece o endereço. Ele começa com https:// e termina com .ics.")
    try:
        await baixar(url)
    except AgendaInvalida as e:
        raise ValueError(f"Não consegui ler essa agenda: {e}. Confira se copiou o endereço secreto no formato iCal.")
    return url


SOBRE = Campo(
        "instrucoes",
        "Sobre você",
        "Conte em poucas frases o que eu devo saber sobre você: se prefere respostas curtas ou "
        "detalhadas, sua rotina (por exemplo, \"trabalho de casa às segundas\"), do que gosta. "
        "Pode escrever do seu jeito.",
        _texto_livre,
)
AGENDA_ICAL = Campo(
        "agenda_ical",
        "Agenda (Google Agenda)",
        "Com a sua agenda eu consigo responder \"o que eu tenho amanhã?\". Eu só leio, não crio "
        "nem mudo eventos. Passo a passo, no computador:\n"
        "1. Abra calendar.google.com.\n"
        "2. Clique na engrenagem, em cima à direita, e depois em Configurações.\n"
        "3. Na coluna da esquerda, em \"Configurações das minhas agendas\", clique na sua agenda.\n"
        "4. Desça até \"Integrar agenda\" e copie o \"Endereço secreto no formato iCal\".\n"
        "5. Cole aqui.\n"
        "Esse endereço dá acesso à sua agenda: não mande para mais ninguém. Depois de guardar, "
        "eu apago a sua mensagem daqui.",
        _agenda,
        sensivel=True,
        mostrar_atual=False,
)
CAMPOS = [SOBRE, AGENDA_ICAL]  # sem o login do Google configurado


def campo_google(google) -> Campo:
    """Agenda com leitura e escrita: a pessoa faz login no Google pelo link."""

    def preparar(r: "Roteiro") -> str:
        pedido = google.pedido()
        r.extras["google_verifier"] = pedido.verifier
        return (
            f"1. Abra este link e entre com a sua conta Google:\n{pedido.url}\n"
            "2. Se aparecer \"O Google não verificou este app\", toque em Avançado e depois em continuar "
            "(o app é o da casa).\n"
            "3. Marque a permissão da Agenda e toque em Continuar.\n"
            "4. Vai abrir uma página que não carrega (\"não é possível acessar\"). É normal: copie o endereço "
            "inteiro dessa página, que começa com http://127.0.0.1, e cole aqui.\n"
            "Depois de guardar, eu apago a sua mensagem daqui."
        )

    async def validar(t: str, r: "Roteiro") -> str:
        from app.google import GoogleErro, extrair_codigo

        codigo = extrair_codigo(t)
        if not codigo:
            raise ValueError("Não achei o código nesse endereço. Copie o endereço inteiro da página que não carregou (começa com http://127.0.0.1).")
        try:
            return await google.trocar(codigo, r.extras.get("google_verifier", ""))
        except GoogleErro as e:
            # O código vale uma vez e por pouco tempo: gera um link novo.
            raise ValueError(f"O Google não aceitou ({e}). Vamos de novo:\n{preparar(r)}")

    return Campo(
        "google_token",
        "Agenda (Google Agenda)",
        "Com a sua agenda eu consigo responder \"o que eu tenho amanhã?\" e marcar, mudar ou desmarcar "
        "compromissos para você. Passo a passo:",
        validar,
        sensivel=True,
        mostrar_atual=False,
        preparar=preparar,
    )


@dataclass
class Convite:
    pid: str
    nome: str
    expira: float


class Convites:
    """Códigos de 6 dígitos para ligar um Telegram a uma pessoa."""

    def __init__(self) -> None:
        self._por_codigo: dict[str, Convite] = {}

    def criar(self, nome: str) -> str:
        pid = slug(nome)
        agora = time.monotonic()
        self._por_codigo = {c: v for c, v in self._por_codigo.items() if v.expira > agora and v.pid != pid}
        codigo = f"{secrets.randbelow(900000) + 100000}"
        self._por_codigo[codigo] = Convite(pid, nome.strip(), agora + CONVITE_S)
        log.info("convite_telegram_criado", extra={"pessoa": pid})
        return codigo

    def usar(self, texto: str) -> Convite | None:
        codigo = re.sub(r"\D", "", texto or "")
        if len(codigo) != 6:
            return None
        c = self._por_codigo.pop(codigo, None)
        if c is None or c.expira < time.monotonic():
            return None
        return c


def falado(codigo: str) -> str:
    return " ".join(codigo)


@dataclass
class Roteiro:
    pid: str
    fila: list[Campo]
    atual: int = 0
    gravados: list[str] = field(default_factory=list)
    quando: float = field(default_factory=time.monotonic)
    extras: dict[str, str] = field(default_factory=dict)


@dataclass
class Resposta:
    texto: str
    apagar_mensagem: bool = False  # a mensagem da pessoa tinha um segredo


class Ficha:
    """O roteiro de dados pessoais pelo Telegram, por conversa (chat)."""

    def __init__(
        self, pessoal: ConfigPessoal, voz_cadastrada: Callable[[str], Awaitable[bool | None]] | None = None, google=None
    ) -> None:
        self.pessoal = pessoal
        self.voz_cadastrada = voz_cadastrada
        self._roteiros: dict[int, Roteiro] = {}
        # Com o login do Google configurado, a agenda é com escrita; sem ele, iCal (só leitura).
        self.campos = [SOBRE, campo_google(google)] if google else CAMPOS

    def ativo(self, chat_id: int) -> bool:
        r = self._roteiros.get(chat_id)
        if r and time.monotonic() - r.quando > FICHA_S:
            del self._roteiros[chat_id]
            return False
        return r is not None

    def faltando(self, p: Pessoa) -> list[Campo]:
        return [c for c in self.campos if not c.preenchido(p)]

    async def situacao(self, p: Pessoa) -> str:
        partes = [f"{c.titulo}: {'ok' if c.preenchido(p) else 'falta'}" for c in self.campos]
        partes.append(f"Telegram: {'conectado' if p.telegram else 'falta'}")
        voz = await self._voz(p)
        if voz is not None:
            partes.append(f"Voz: {'cadastrada' if voz else 'falta (só pelo alto-falante)'}")
        return "; ".join(partes)

    async def _voz(self, p: Pessoa) -> bool | None:
        if not self.voz_cadastrada:
            return None
        try:
            return await self.voz_cadastrada(p.nome)
        except Exception:
            return None

    def iniciar(self, chat_id: int, p: Pessoa) -> str:
        faltam = self.faltando(p)
        if faltam:
            fila = faltam
            abertura = (
                f"Vamos completar seus dados, {p.nome}. Falta: {', '.join(c.titulo for c in faltam)}. "
                "Responda aqui mesmo. Para deixar algo para depois, mande \"pular\"; para parar, \"cancelar\"."
            )
        else:
            fila = [c for c in self.campos if c.editavel(p)]
            abertura = (
                f"Seus dados estão completos, {p.nome}. Vou passar por cada um para você mudar o que quiser. "
                "Mande \"manter\" para deixar como está ou \"cancelar\" para parar."
            )
        r = Roteiro(p.id, fila)
        self._roteiros[chat_id] = r
        log.info("ficha_inicio", extra={"pessoa": p.id, "campos": [c.chave for c in fila]})
        return f"{abertura}\n\n{self._pergunta(r, p)}"

    def _pergunta(self, r: Roteiro, p: Pessoa) -> str:
        c = r.fila[r.atual]
        texto = f"{r.atual + 1}/{len(r.fila)}. {c.titulo}\n{c.pergunta}"
        if c.preparar:
            texto += "\n" + c.preparar(r)
        atual = getattr(p, c.chave, None)
        if atual and c.mostrar_atual:
            texto += f"\n\nHoje está assim: \"{atual}\""
        elif atual:
            texto += "\n\nVocê já tem uma configurada; faça de novo só se quiser trocar."
        return texto

    async def responder(self, chat_id: int, texto: str) -> Resposta:
        r = self._roteiros[chat_id]
        r.quando = time.monotonic()
        p = self.pessoal.pessoa(r.pid)
        if p is None:
            del self._roteiros[chat_id]
            return Resposta("Não achei mais você no cadastro. Peça para alguém da casa conferir o pessoal.yaml.")
        n = normalize(texto)
        if n in CANCELAR or texto.strip().lower() == "/cancelar":
            del self._roteiros[chat_id]
            return Resposta("Tudo bem, parei. Quando quiser continuar, mande \"atualizar meus dados\".")
        c = r.fila[r.atual]
        apagar = False
        if n not in PULAR:
            try:
                valor = await c.validar(texto, r)
            except ValueError as e:
                return Resposta(f"{e}\nSe preferir, mande \"pular\".")
            self.pessoal.atualizar(p.id, {c.chave: valor})
            r.gravados.append(c.titulo)
            apagar = c.sensivel
            p = self.pessoal.pessoa(r.pid) or p
        r.atual += 1
        prefixo = "Guardei. " if n not in PULAR else ""
        if r.atual < len(r.fila):
            return Resposta(f"{prefixo}\n\n{self._pergunta(r, p)}".strip(), apagar)
        del self._roteiros[chat_id]
        log.info("ficha_fim", extra={"pessoa": p.id, "gravados": r.gravados})
        fim = f"{prefixo}Pronto, terminamos." if r.gravados else "Tudo bem, nada mudou."
        faltam = self.faltando(p)
        if faltam:
            fim += f" Ainda falta: {', '.join(x.titulo for x in faltam)}. Mande \"atualizar meus dados\" quando quiser."
        if await self._voz(p) is False:
            fim += " Falta cadastrar sua voz: perto do alto-falante, diga \"Okay Nabu, quero cadastrar minha voz\"."
        return Resposta(fim.strip(), apagar)


class CadastroDomain:
    """Tools para o agente de entrada: conectar o Telegram e pedir os dados da pessoa."""

    name = "cadastro"
    instructions = (
        "Domínio cadastro: cada pessoa da casa tem voz (cadastrada só pelo alto-falante, com "
        "voz__cadastrar_voz), Telegram e uma ficha com dados (sobre a pessoa, agenda). Para conectar "
        "o Telegram de alguém, use cadastro__conectar_telegram e repita o passo a passo com o código "
        "exatamente como ele vier. Quando pedirem \"atualizar meus dados\", \"completar meu cadastro\" ou "
        "parecido, ou pedirem para mandar o cadastro para alguém, use cadastro__atualizar_dados: os dados "
        "são pedidos pelo Telegram, com passo a passo. Para dizer o que falta no cadastro de alguém, use "
        "cadastro__situacao. Uma pessoa nova: primeiro a voz, depois o Telegram, depois os dados."
    )

    def __init__(self, pessoal: ConfigPessoal, convites: Convites, ficha: Ficha, api, bot: Callable[[], str]) -> None:
        self.pessoal = pessoal
        self.convites = convites
        self.ficha = ficha
        self.api = api  # TelegramApi
        self.bot = bot  # nome de usuário do bot, conhecido depois que ele sobe

    async def __aenter__(self) -> "CadastroDomain":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def extra_context(self) -> str:
        return ""

    async def list_tools(self) -> list[ToolSpec]:
        nome = {"type": "string", "description": "Nome da pessoa. Para quem está pedindo, o nome dela."}
        schema = {"type": "object", "properties": {"nome": nome}, "required": ["nome"], "additionalProperties": False}
        return [
            ToolSpec(
                name="cadastro__conectar_telegram",
                description=(
                    "Gera um código para a pessoa conectar o Telegram dela ao assistente e devolve o passo "
                    "a passo para repetir a ela. Serve também para pessoas novas, ainda sem cadastro."
                ),
                input_schema=schema,
            ),
            ToolSpec(
                name="cadastro__atualizar_dados",
                description=(
                    "Pede pelo Telegram os dados que faltam no cadastro da pessoa (ou todos, para ela "
                    "revisar), com passo a passo. A pessoa responde pelo próprio Telegram."
                ),
                input_schema=schema,
            ),
            ToolSpec(
                name="cadastro__situacao",
                description="Diz o que está completo e o que falta no cadastro de uma pessoa.",
                input_schema=schema,
            ),
        ]

    async def call(self, name: str, args: dict[str, Any], ctx: Context) -> ToolResult:
        nome = str(args.get("nome") or "").strip()
        if not slug(nome):
            return ToolResult(text="Falta o nome da pessoa.", is_error=True)
        p = self.pessoal.pessoa(nome)

        if name == "cadastro__conectar_telegram":
            if p and p.telegram:
                return ToolResult(text=f"{p.nome} já tem o Telegram conectado.")
            return ToolResult(text=self.passo_a_passo(p.nome if p else nome, voz=ctx.channel == "ha"))

        if p is None:
            return ToolResult(
                text=f"{nome} não está no cadastro. Comece conectando o Telegram ({'cadastro__conectar_telegram'}).",
                is_error=True,
            )
        if name == "cadastro__situacao":
            return ToolResult(text=f"Cadastro de {p.nome}: {await self.ficha.situacao(p)}")
        if name == "cadastro__atualizar_dados":
            if not p.telegram:
                return ToolResult(
                    text=f"{p.nome} ainda não conectou o Telegram. Ofereça conectar agora (cadastro__conectar_telegram).",
                    is_error=True,
                )
            texto = self.ficha.iniciar(p.telegram, p)
            if ctx.channel == "telegram" and ctx.external_id == str(p.telegram):
                # A pessoa já está no Telegram: a primeira pergunta é a resposta.
                return ToolResult(text=texto, resposta_final=texto)
            try:
                await self.api.enviar(p.telegram, texto)
            except Exception as e:
                return ToolResult(text=f"Não consegui mandar no Telegram: {type(e).__name__}", is_error=True)
            return ToolResult(text=f"Mandei no Telegram de {p.nome} o passo a passo dos dados.")
        return ToolResult(text=f"Tool desconhecida: {name}", is_error=True)

    def passo_a_passo(self, nome: str, voz: bool) -> str:
        codigo = self.convites.criar(nome)
        bot = self.bot() or "o bot da casa"
        cod = falado(codigo) if voz else codigo
        return (
            f"Para conectar o Telegram de {nome}: no celular, abra o Telegram, procure {bot} na busca, "
            f"toque em Iniciar e mande o código {cod}. O código vale por 30 minutos. "
            "Depois disso eu mando por lá o que falta no cadastro."
        )
