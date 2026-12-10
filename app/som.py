"""Som do alarme, gerado na hora (sem arquivo binário no Git).

Quatro toques duplos ("pi-pi ... pi-pi ..."), alto e agudo, para timers e alarmes
anunciados nos alto-falantes da casa. Servido em /sons/alarme.wav.
"""

import io
import math
import socket
import struct
import wave
from functools import lru_cache
from urllib.parse import urlsplit

TAXA = 22050


def _tom(freq: float, segundos: float, volume: float = 0.9) -> list[int]:
    n = int(TAXA * segundos)
    rampa = int(TAXA * 0.005)  # sem estalo no começo e no fim
    out = []
    for i in range(n):
        env = min(1.0, i / rampa, (n - i) / rampa)
        out.append(int(32767 * volume * env * math.sin(2 * math.pi * freq * i / TAXA)))
    return out


def _silencio(segundos: float) -> list[int]:
    return [0] * int(TAXA * segundos)


@lru_cache
def alarme_wav(repeticoes: int = 4) -> bytes:
    amostras: list[int] = []
    for _ in range(repeticoes):
        amostras += _tom(1760, 0.14) + _silencio(0.08) + _tom(1760, 0.14) + _silencio(0.45)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(TAXA)
        w.writeframes(struct.pack(f"<{len(amostras)}h", *amostras))
    return buf.getvalue()


def endereco_visto_por(url_destino: str, porta: int) -> str | None:
    """URL deste serviço como o host de `url_destino` (o HA) enxerga, descoberta pela
    rota de saída (sem mandar pacote). None se não der para descobrir."""
    host = urlsplit(url_destino).hostname
    if not host:
        return None
    try:
        info = socket.getaddrinfo(host, 80, type=socket.SOCK_DGRAM)[0]
        with socket.socket(info[0], socket.SOCK_DGRAM) as s:
            s.connect(info[4])
            meu = s.getsockname()[0]
    except OSError:
        return None
    if ":" in meu:
        meu = f"[{meu.split('%')[0]}]"
    return f"http://{meu}:{porta}"
