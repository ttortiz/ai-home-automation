"""Ponto de entrada do container: uvicorn voz.main:app"""

import json
import logging

from voz.servico import criar_app

_PADRAO = set(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {"message", "asctime"}


class _Json(logging.Formatter):
    def format(self, r: logging.LogRecord) -> str:
        d = {"ts": self.formatTime(r), "level": r.levelname, "logger": r.name, "msg": r.getMessage()}
        d.update({k: v for k, v in r.__dict__.items() if k not in _PADRAO})
        return json.dumps(d, ensure_ascii=False, default=str)


_h = logging.StreamHandler()
_h.setFormatter(_Json())
logging.basicConfig(level="INFO", handlers=[_h], force=True)

app = criar_app()
