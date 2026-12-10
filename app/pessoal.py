"""Configuração pessoal: integrações (MCPs) de cada pessoa da casa, com segredos.

Fica em config/pessoal.yaml, fora do Git (ver config/pessoal.example.yaml). O
orquestrador descobre quem está pedindo (pela voz ou pelo usuário do canal) e
oferece ao LLM só as integrações dessa pessoa, mais as compartilhadas. Assim
"quais são os meus compromissos?" olha a agenda de quem perguntou.

O arquivo é relido quando muda, sem reiniciar o container. O cadastro pelo Telegram
(app/cadastro.py) também grava nele, mantendo os comentários.
"""

import logging
import os
import re
import shutil
import threading
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from app.contracts import Context, ToolResult, ToolSpec
from app.domains.mcp import McpDomain

log = logging.getLogger(__name__)

_DOMINIO = re.compile(r"^[a-z][a-z0-9_]{0,19}$")
# Nomes que já são de domínios do sistema.
_RESERVADOS = {"casa", "voz", "pesquisa", "notificar", "cadastro", "lembretes"}


def slug(nome: str) -> str:
    t = unicodedata.normalize("NFKD", (nome or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")


@dataclass
class Mcp:
    nome: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    instrucoes: str = ""


@dataclass
class Pessoa:
    id: str
    nome: str
    instrucoes: str = ""
    mcp: list[Mcp] = field(default_factory=list)
    # ID numérico da pessoa no Telegram: quem pode conversar com o bot e para onde
    # vão as notificações dela.
    telegram: int | None = None
    # Usuário na página de teste (campo "Usuário"), opcional.
    web: str | None = None
    # Endereço secreto iCal da agenda (Google Agenda e outros): leitura sem OAuth.
    agenda_ical: str | None = None
    # Login do Google (refresh token) feito no cadastro pelo Telegram: agenda com escrita.
    google_token: str | None = None

    @property
    def tem_agenda(self) -> bool:
        return bool(self.agenda_ical or self.google_token) or any(m.nome == "agenda" for m in self.mcp)


def _mcps(itens: list[dict[str, Any]] | None, onde: str) -> list[Mcp]:
    out = []
    for i in itens or []:
        nome = str(i.get("nome", ""))
        if not _DOMINIO.match(nome) or nome in _RESERVADOS:
            raise ValueError(f"{onde}: nome de MCP inválido '{nome}' (minúsculas, números e _, até 20 letras).")
        if not i.get("url"):
            raise ValueError(f"{onde}: o MCP '{nome}' precisa de url.")
        headers = {str(k): str(v) for k, v in (i.get("headers") or {}).items()}
        out.append(Mcp(nome, str(i["url"]), headers, str(i.get("instrucoes") or "").strip()))
    return out


def _ical(url: Any, pid: str) -> str | None:
    if not url:
        return None
    url = str(url).strip()
    if url.startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    if not url.startswith("https://"):
        raise ValueError(f"pessoas.{pid}: agenda_ical deve ser um endereço https.")
    return url


def carregar(dados: dict[str, Any]) -> tuple[dict[str, Pessoa], list[Mcp]]:
    pessoas = {}
    for pid, p in (dados.get("pessoas") or {}).items():
        p = p or {}
        tg = p.get("telegram")
        if tg is not None and not re.fullmatch(r"-?\d{1,20}", str(tg).strip()):
            raise ValueError(f"pessoas.{pid}: telegram deve ser o ID numérico da pessoa (ex.: 123456789).")
        pessoas[slug(pid)] = Pessoa(
            id=slug(pid),
            nome=str(p.get("nome") or pid),
            instrucoes=str(p.get("instrucoes") or "").strip(),
            mcp=_mcps(p.get("mcp"), f"pessoas.{pid}"),
            telegram=int(str(tg).strip()) if tg is not None else None,
            web=str(p["web"]).strip() if p.get("web") else None,
            agenda_ical=_ical(p.get("agenda_ical"), pid),
            google_token=str(p["google_token"]).strip() if p.get("google_token") else None,
        )
    compartilhado = _mcps((dados.get("compartilhado") or {}).get("mcp"), "compartilhado")
    return pessoas, compartilhado


class ConfigPessoal:
    def __init__(self, arquivo: Path, tz: str = "America/Sao_Paulo", google=None, google_agenda_url: str | None = None) -> None:
        self.arquivo = arquivo
        self.tz = tz
        self.google = google  # app.google.GoogleAuth, se GOOGLE_CLIENT_ID estiver no .env
        self.google_agenda_url = google_agenda_url
        self._trava = threading.Lock()
        self._mtime: float | None = None
        self.pessoas: dict[str, Pessoa] = {}
        self.compartilhado: list[Mcp] = []

    def _recarregar(self) -> None:
        try:
            mtime = self.arquivo.stat().st_mtime
        except FileNotFoundError:
            self.pessoas, self.compartilhado, self._mtime = {}, [], None
            return
        if mtime == self._mtime:
            return
        try:
            dados = yaml.safe_load(self.arquivo.read_text(encoding="utf-8")) or {}
            self.pessoas, self.compartilhado = carregar(dados)
            log.info("config_pessoal_carregada", extra={"pessoas": sorted(self.pessoas), "compartilhado": [m.nome for m in self.compartilhado]})
        except Exception as e:  # um erro no arquivo não pode derrubar o assistente
            log.error("config_pessoal_invalida", extra={"error": str(e)})
        self._mtime = mtime

    def pessoa(self, nome: str | None) -> Pessoa | None:
        self._recarregar()
        if not nome:
            return None
        s = slug(nome)
        return self.pessoas.get(s) or next((p for p in self.pessoas.values() if slug(p.nome) == s), None)

    @property
    def versao(self) -> float | None:
        """Muda quando o arquivo muda (é o mtime do último carregamento)."""
        self._recarregar()
        return self._mtime

    def nomes(self) -> list[str]:
        self._recarregar()
        return [p.nome for p in self.pessoas.values()]

    def usuarios(self) -> list[dict[str, Any]]:
        """Usuários e identidades (web, telegram) no formato de Database.seed_users."""
        self._recarregar()
        out = []
        for p in self.pessoas.values():
            ids = []
            if p.web:
                ids.append({"channel": "web", "external_id": p.web})
            if p.telegram is not None:
                ids.append({"channel": "telegram", "external_id": str(p.telegram)})
            out.append({"name": p.nome, "identities": ids})
        return out

    def atualizar(self, pid: str, campos: dict[str, Any], nome: str | None = None) -> None:
        """Grava campos de uma pessoa no pessoal.yaml (cria a pessoa se faltar),
        mantendo comentários e ordem. Guarda a versão anterior em pessoal.yaml.bak.
        Valor None apaga o campo."""
        from ruamel.yaml import YAML

        y = YAML()
        y.preserve_quotes = True
        y.indent(mapping=2, sequence=4, offset=2)
        with self._trava:
            if self.arquivo.exists():
                dados = y.load(self.arquivo.read_text(encoding="utf-8")) or {}
                shutil.copy2(self.arquivo, self.arquivo.with_name(self.arquivo.name + ".bak"))
            else:
                dados = {}
            if dados.get("pessoas") is None:
                dados["pessoas"] = {}
            pessoas = dados["pessoas"]
            chave = next((k for k in pessoas if slug(k) == pid), None)
            if chave is None:
                chave = pid
                pessoas[chave] = {"nome": nome or pid}
            if pessoas[chave] is None:
                pessoas[chave] = {"nome": nome or pid}
            for k, v in campos.items():
                if v is None:
                    pessoas[chave].pop(k, None)
                else:
                    pessoas[chave][k] = v
            # Confere antes de gravar: um arquivo inválido desligaria as integrações.
            import io

            buf = io.StringIO()
            y.dump(dados, buf)
            carregar(yaml.safe_load(buf.getvalue()) or {})
            tmp = self.arquivo.with_name(self.arquivo.name + ".tmp")
            tmp.write_text(buf.getvalue(), encoding="utf-8")
            os.replace(tmp, self.arquivo)
        self._mtime = None  # relê na próxima consulta
        log.info("config_pessoal_atualizada", extra={"pessoa": pid, "campos": sorted(campos)})

    def por_telegram(self, telegram_id: int) -> Pessoa | None:
        self._recarregar()
        return next((p for p in self.pessoas.values() if p.telegram == telegram_id), None)

    def com_telegram(self) -> list[Pessoa]:
        self._recarregar()
        return [p for p in self.pessoas.values() if p.telegram is not None]

    def providers(self, nome: str | None, identificado: bool) -> list:
        """Domínios para quem está pedindo: uma nota sobre a pessoa, os MCPs dela e
        os compartilhados. `identificado` é falso quando a voz não foi reconhecida."""
        p = self.pessoa(nome)
        out: list = []
        if p:
            out.append(NotaPessoal(p))
        elif self.pessoas and not identificado:
            out.append(NotaPessoal(None))
        mcps = [(m, p) for m in (p.mcp if p else [])] + [(m, None) for m in self.compartilhado]
        for m, dono in mcps:
            de = f" de {dono.nome}" if dono else " (compartilhado, de todos da casa)"
            texto = f"Domínio {m.nome}{de}: as tools com prefixo {m.nome}__ vêm daí."
            out.append(McpDomain(m.nome, m.url, m.headers, f"{texto} {m.instrucoes}".strip()))
        if p and not any(m.nome == "agenda" for m in p.mcp):
            if p.google_token and self.google:
                from app.domains.agenda import GOOGLE_AGENDA_MCP, GoogleAgendaMcp

                url = self.google_agenda_url or GOOGLE_AGENDA_MCP
                out.append(GoogleAgendaMcp(self.google, p.google_token, p.nome, url, self.tz))
            elif p.agenda_ical:
                from app.domains.agenda import AgendaIcal

                out.append(AgendaIcal(p.agenda_ical, p.nome, self.tz))
        return out


class NotaPessoal:
    """Sem tools: só diz ao LLM quem está pedindo e as preferências da pessoa."""

    name = "pessoal"

    def __init__(self, pessoa: Pessoa | None) -> None:
        if pessoa:
            self.instructions = (
                f"Quem está pedindo é {pessoa.nome}. \"Meu\", \"minha\", \"eu\" se referem a {pessoa.nome}, "
                f"e as integrações pessoais abaixo são de {pessoa.nome}."
                + (f"\nSobre {pessoa.nome}: {pessoa.instrucoes}" if pessoa.instrucoes else "")
            )
        else:
            self.instructions = (
                "Não foi possível saber quem está pedindo, então as integrações pessoais (agenda, e-mail...) "
                "não estão disponíveis agora. Se pedirem algo pessoal, diga que não reconheceu a voz."
            )

    async def __aenter__(self) -> "NotaPessoal":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def list_tools(self) -> list[ToolSpec]:
        return []

    async def call(self, name: str, args: dict[str, Any], ctx: Context) -> ToolResult:
        return ToolResult(text="Sem tools.", is_error=True)

    async def extra_context(self) -> str:
        return ""
