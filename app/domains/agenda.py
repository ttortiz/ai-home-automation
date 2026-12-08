"""Agenda de cada pessoa.

- GoogleAgenda: a agenda principal do Google, com leitura e escrita, pelo login que a
  pessoa faz no cadastro pelo Telegram (ver app/google.py).
- AgendaIcal: só leitura, pelo endereço secreto iCal (Google, iCloud, Outlook), para
  quando o login do Google não estiver configurado no .env.
"""

import logging
import time
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx2
import icalendar
import recurring_ical_events

from app.contracts import Context, ToolResult, ToolSpec

log = logging.getLogger(__name__)

CACHE_S = 300
_cache: dict[str, tuple[float, icalendar.Calendar]] = {}


class AgendaInvalida(Exception):
    pass


async def baixar(url: str, timeout: float = 15.0) -> icalendar.Calendar:
    """Baixa e interpreta o calendário. AgendaInvalida se não for um iCal."""
    agora = time.monotonic()
    hit = _cache.get(url)
    if hit and agora - hit[0] < CACHE_S:
        return hit[1]
    try:
        async with httpx2.AsyncClient(timeout=timeout, follow_redirects=True) as c:
            r = await c.get(url)
    except Exception as e:
        raise AgendaInvalida(f"não consegui abrir o endereço ({type(e).__name__})") from e
    if r.status_code != 200:
        raise AgendaInvalida(f"o endereço respondeu {r.status_code}")
    try:
        cal = icalendar.Calendar.from_ical(r.content)
    except Exception as e:
        raise AgendaInvalida("o endereço não devolveu uma agenda iCal") from e
    _cache[url] = (agora, cal)
    return cal


def eventos(cal: icalendar.Calendar, inicio: date, dias: int, tz: ZoneInfo) -> list[str]:
    ini = datetime.combine(inicio, datetime.min.time(), tz)
    fim = ini + timedelta(days=dias)
    linhas = []
    for ev in sorted(recurring_ical_events.of(cal).between(ini, fim), key=lambda e: _inicio(e, tz)):
        comeco = ev.get("DTSTART").dt
        titulo = str(ev.get("SUMMARY") or "(sem título)")
        local = str(ev.get("LOCATION") or "").strip()
        if isinstance(comeco, datetime):
            c = comeco.astimezone(tz) if comeco.tzinfo else comeco.replace(tzinfo=tz)
            quando = c.strftime("%Y-%m-%d %H:%M")
            fim_ev = ev.get("DTEND")
            if fim_ev is not None and isinstance(fim_ev.dt, datetime):
                f = fim_ev.dt.astimezone(tz) if fim_ev.dt.tzinfo else fim_ev.dt.replace(tzinfo=tz)
                quando += f"–{f.strftime('%H:%M')}"
        else:
            quando = f"{comeco.isoformat()} (dia inteiro)"
        linhas.append(f"{quando}: {titulo}" + (f" ({local})" if local else ""))
    return linhas


def _inicio(ev, tz: ZoneInfo) -> datetime:
    d = ev.get("DTSTART").dt
    if isinstance(d, datetime):
        return d.astimezone(tz) if d.tzinfo else d.replace(tzinfo=tz)
    return datetime.combine(d, datetime.min.time(), tz)


class AgendaIcal:
    name = "agenda"

    def __init__(self, url: str, dono: str, tz: str = "America/Sao_Paulo") -> None:
        self.url = url
        self.tz = ZoneInfo(tz)
        self.instructions = (
            f"Domínio agenda de {dono}: agenda__eventos lista os compromissos de {dono} (só leitura; "
            "não dá para criar ou mudar eventos por aqui)."
        )

    async def __aenter__(self) -> "AgendaIcal":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def extra_context(self) -> str:
        return ""

    async def list_tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name="agenda__eventos",
                description="Lista os compromissos da agenda num período, com horário no fuso da casa.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "data_inicio": {"type": "string", "description": "Primeiro dia, AAAA-MM-DD. Padrão: hoje."},
                        "dias": {"type": "integer", "minimum": 1, "maximum": 31, "description": "Quantos dias. Padrão: 1."},
                    },
                    "additionalProperties": False,
                },
            )
        ]

    async def call(self, name: str, args: dict[str, Any], ctx: Context) -> ToolResult:
        if name != "agenda__eventos":
            return ToolResult(text=f"Tool desconhecida: {name}", is_error=True)
        try:
            inicio = date.fromisoformat(args["data_inicio"]) if args.get("data_inicio") else datetime.now(self.tz).date()
            dias = max(1, min(31, int(args.get("dias") or 1)))
        except (ValueError, TypeError):
            return ToolResult(text="data_inicio deve ser AAAA-MM-DD.", is_error=True)
        try:
            cal = await baixar(self.url)
        except AgendaInvalida as e:
            return ToolResult(text=f"Agenda indisponível: {e}.", is_error=True)
        linhas = eventos(cal, inicio, dias, self.tz)
        fim = inicio + timedelta(days=dias - 1)
        periodo = inicio.isoformat() if dias == 1 else f"{inicio.isoformat()} a {fim.isoformat()}"
        if not linhas:
            return ToolResult(text=f"Nenhum compromisso em {periodo}.")
        return ToolResult(text=f"Compromissos em {periodo}:\n" + "\n".join(linhas))


API = "https://www.googleapis.com/calendar/v3/calendars/primary/events"


def _quando(ev: dict, tz: ZoneInfo) -> str:
    ini, fim = ev.get("start") or {}, ev.get("end") or {}
    if "date" in ini:
        return f"{ini['date']} (dia inteiro)"
    a = datetime.fromisoformat(ini["dateTime"]).astimezone(tz)
    texto = a.strftime("%Y-%m-%d %H:%M")
    if "dateTime" in fim:
        texto += "–" + datetime.fromisoformat(fim["dateTime"]).astimezone(tz).strftime("%H:%M")
    return texto


def _horario(valor: str, tz: ZoneInfo) -> dict:
    """"2026-12-09" vira dia inteiro; "2026-12-09T15:00" vira horário no fuso da casa."""
    valor = valor.strip()
    if len(valor) == 10:
        return {"date": date.fromisoformat(valor).isoformat()}
    d = datetime.fromisoformat(valor)
    d = d if d.tzinfo else d.replace(tzinfo=tz)
    return {"dateTime": d.isoformat(), "timeZone": str(tz)}


class GoogleAgenda:
    """Agenda principal do Google da pessoa, com leitura e escrita."""

    name = "agenda"

    def __init__(self, google, refresh_token: str, dono: str, tz: str = "America/Sao_Paulo", transport=None) -> None:
        self.google = google  # app.google.GoogleAuth
        self.refresh_token = refresh_token
        self.tz = ZoneInfo(tz)
        self.transport = transport
        self.instructions = (
            f"Domínio agenda de {dono}: a agenda do Google de {dono}, com leitura e escrita. Para mudar ou "
            "apagar um evento, liste antes para saber o id. Antes de apagar, confirme com a pessoa. Ao criar, "
            "se faltar o horário, pergunte; sem duração dita, use 1 hora."
        )

    async def __aenter__(self) -> "GoogleAgenda":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def extra_context(self) -> str:
        return ""

    async def list_tools(self) -> list[ToolSpec]:
        quando = "AAAA-MM-DD para dia inteiro, ou AAAA-MM-DDTHH:MM no horário da casa."
        campos = {
            "titulo": {"type": "string"},
            "inicio": {"type": "string", "description": quando},
            "fim": {"type": "string", "description": quando + " Para dia inteiro, o dia seguinte ao último."},
            "local": {"type": "string"},
            "descricao": {"type": "string"},
        }
        return [
            ToolSpec(
                name="agenda__eventos",
                description="Lista os compromissos num período, com horário no fuso da casa e o id de cada um.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "data_inicio": {"type": "string", "description": "Primeiro dia, AAAA-MM-DD. Padrão: hoje."},
                        "dias": {"type": "integer", "minimum": 1, "maximum": 31, "description": "Quantos dias. Padrão: 1."},
                        "busca": {"type": "string", "description": "Opcional: texto para filtrar."},
                    },
                    "additionalProperties": False,
                },
            ),
            ToolSpec(
                name="agenda__criar_evento",
                description="Cria um evento na agenda.",
                input_schema={"type": "object", "properties": campos, "required": ["titulo", "inicio", "fim"], "additionalProperties": False},
            ),
            ToolSpec(
                name="agenda__alterar_evento",
                description="Muda um evento existente (só os campos informados).",
                input_schema={
                    "type": "object",
                    "properties": {"id": {"type": "string"}, **campos},
                    "required": ["id"],
                    "additionalProperties": False,
                },
            ),
            ToolSpec(
                name="agenda__apagar_evento",
                description="Apaga um evento. Confirme com a pessoa antes.",
                input_schema={"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"], "additionalProperties": False},
            ),
        ]

    async def _api(self, metodo: str, caminho: str = "", **kw) -> httpx2.Response:
        token = await self.google.acesso(self.refresh_token)
        async with httpx2.AsyncClient(timeout=15, transport=self.transport) as c:
            return await c.request(metodo, API + caminho, headers={"Authorization": f"Bearer {token}"}, **kw)

    def _corpo(self, args: dict[str, Any]) -> dict[str, Any]:
        corpo: dict[str, Any] = {}
        if args.get("titulo"):
            corpo["summary"] = args["titulo"]
        if args.get("local"):
            corpo["location"] = args["local"]
        if args.get("descricao"):
            corpo["description"] = args["descricao"]
        if args.get("inicio"):
            corpo["start"] = _horario(args["inicio"], self.tz)
        if args.get("fim"):
            corpo["end"] = _horario(args["fim"], self.tz)
        return corpo

    async def call(self, name: str, args: dict[str, Any], ctx: Context) -> ToolResult:
        try:
            return await self._call(name, args)
        except (ValueError, KeyError) as e:
            return ToolResult(text=f"Dados inválidos: {e}", is_error=True)
        except Exception as e:
            log.warning("google_agenda_falhou", extra={"tool": name, "error": repr(e)})
            return ToolResult(text=f"Agenda do Google indisponível: {type(e).__name__}: {e}", is_error=True)

    async def _call(self, name: str, args: dict[str, Any]) -> ToolResult:
        if name == "agenda__eventos":
            inicio = date.fromisoformat(args["data_inicio"]) if args.get("data_inicio") else datetime.now(self.tz).date()
            dias = max(1, min(31, int(args.get("dias") or 1)))
            ini = datetime.combine(inicio, datetime.min.time(), self.tz)
            params = {
                "timeMin": ini.isoformat(),
                "timeMax": (ini + timedelta(days=dias)).isoformat(),
                "singleEvents": "true",
                "orderBy": "startTime",
                "maxResults": "100",
                "timeZone": str(self.tz),
            }
            if args.get("busca"):
                params["q"] = args["busca"]
            r = await self._api("GET", params=params)
            if r.status_code != 200:
                return ToolResult(text=f"O Google recusou: HTTP {r.status_code}", is_error=True)
            itens = r.json().get("items", [])
            if not itens:
                return ToolResult(text="Nenhum compromisso nesse período.")
            linhas = [
                f"{_quando(e, self.tz)}: {e.get('summary') or '(sem título)'}"
                + (f" ({e['location']})" if e.get("location") else "")
                + f" [id {e['id']}]"
                for e in itens
            ]
            return ToolResult(text="\n".join(linhas))
        if name == "agenda__criar_evento":
            r = await self._api("POST", json=self._corpo(args))
            if r.status_code not in (200, 201):
                return ToolResult(text=f"O Google recusou: HTTP {r.status_code} {r.text[:200]}", is_error=True)
            e = r.json()
            return ToolResult(text=f"Criado: {_quando(e, self.tz)} {e.get('summary', '')} [id {e['id']}]")
        if name == "agenda__alterar_evento":
            corpo = self._corpo(args)
            if not corpo:
                return ToolResult(text="Nada para mudar.", is_error=True)
            r = await self._api("PATCH", f"/{args['id']}", json=corpo)
            if r.status_code != 200:
                return ToolResult(text=f"O Google recusou: HTTP {r.status_code} {r.text[:200]}", is_error=True)
            e = r.json()
            return ToolResult(text=f"Alterado: {_quando(e, self.tz)} {e.get('summary', '')}")
        if name == "agenda__apagar_evento":
            r = await self._api("DELETE", f"/{args['id']}")
            if r.status_code not in (200, 204):
                return ToolResult(text=f"O Google recusou: HTTP {r.status_code}", is_error=True)
            return ToolResult(text="Evento apagado.")
        return ToolResult(text=f"Tool desconhecida: {name}", is_error=True)
