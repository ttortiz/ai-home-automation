"""Agenda pelo endereço secreto iCal (Google Agenda, iCloud, Outlook).

Só leitura e sem OAuth: a pessoa cola o endereço no cadastro pelo Telegram e o
assistente passa a responder "o que eu tenho amanhã?". Para criar eventos, seria
preciso um servidor MCP com login (ver docs/guia-integracoes-pessoais.md).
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
