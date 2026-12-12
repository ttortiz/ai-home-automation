"""Serviço de identificação de voz: diz quem está falando a partir do áudio.

O Home Assistant manda o áudio de cada pedido (o mesmo que vai para a transcrição) e
recebe o nome de quem falou. As últimas falas ficam guardadas para o cadastro: na
página, cada um marca quais gravações são suas.
"""

import asyncio
import hmac
import json
import logging
import os
import threading
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, Response

from voz.audio import TAXA, ler_wav, para_wav, pcm16_para_float, reamostrar
from voz.perfis import Perfis, id_valido, normalizar

log = logging.getLogger("voz")
PAGINA = Path(__file__).parent / "pagina.html"
Embedder = Callable[[np.ndarray], np.ndarray]


@dataclass
class Config:
    api_token: str = field(default_factory=lambda: os.environ.get("API_TOKEN", ""))
    dados: Path = field(default_factory=lambda: Path(os.environ.get("VOZ_DADOS", "/data")))
    # Similaridade mínima para dizer um nome. Abaixo disso, "não sei quem é".
    limiar: float = field(default_factory=lambda: float(os.environ.get("VOZ_LIMIAR", "0.35")))
    # Diferença mínima entre os dois mais parecidos.
    margem: float = field(default_factory=lambda: float(os.environ.get("VOZ_MARGEM", "0.05")))
    # Quantas falas recentes guardar para o cadastro. 0 não guarda nenhuma.
    recentes: int = field(default_factory=lambda: int(os.environ.get("VOZ_RECENTES", "30")))
    # Falas mais curtas que isso não são identificadas: dão resultado ruim.
    minimo_s: float = field(default_factory=lambda: float(os.environ.get("VOZ_MINIMO_S", "0.7")))
    # Escuta só de quem começou a falar: similaridade mínima de um trecho com a voz de
    # referência para contar como a mesma pessoa.
    alvo_limiar: float = field(default_factory=lambda: float(os.environ.get("VOZ_ALVO_LIMIAR", "0.35")))
    # Volume (RMS, 0 a 1) abaixo do qual o trecho é silêncio, que não conta nem como a
    # pessoa nem como outra voz.
    alvo_silencio: float = field(default_factory=lambda: float(os.environ.get("VOZ_ALVO_SILENCIO", "0.01")))


def _carregar_ecapa(cfg: Config) -> Embedder:
    from voz.modelo import Ecapa

    return Ecapa(str(cfg.dados / "modelo"), os.environ.get("VOZ_MODELO", "speechbrain/spkrec-ecapa-voxceleb"))


def criar_app(cfg: Config | None = None, carregar_modelo: Callable[[Config], Embedder] = _carregar_ecapa) -> FastAPI:
    cfg = cfg or Config()
    pasta_recentes = cfg.dados / "recentes"

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pasta_recentes.mkdir(parents=True, exist_ok=True)
        app.state.perfis = Perfis(cfg.dados / "perfis.json")
        app.state.modelo = await asyncio.to_thread(carregar_modelo, cfg)
        log.info("voz_pronto", extra={"pessoas": app.state.perfis.resumo()})
        yield

    app = FastAPI(title="voz", lifespan=lifespan)

    def exigir_token(x_api_key: str = Header(default="")) -> None:
        if not cfg.api_token:
            raise HTTPException(503, "API_TOKEN não configurado no servidor.")
        if not hmac.compare_digest(x_api_key, cfg.api_token):
            raise HTTPException(401, "Token inválido.")

    trava = threading.Lock()  # um cálculo por vez: o Mac não ganha nada rodando vários juntos

    def _embedding(audio: np.ndarray) -> np.ndarray:
        with trava:
            return app.state.modelo(audio)

    async def embedding(audio: np.ndarray) -> np.ndarray:
        return await asyncio.to_thread(_embedding, audio)

    # Sessões de escuta (uma por pedido de voz): voz de referência e, se ela for de
    # alguém cadastrado, o perfil dessa pessoa.
    sessoes: dict[str, dict] = {}

    def _limpar_sessoes() -> None:
        agora = time.monotonic()
        for sid in [k for k, v in sessoes.items() if agora - v["quando"] > 120]:
            del sessoes[sid]

    def guardar(audio: np.ndarray, emb: np.ndarray, resultado: dict) -> str | None:
        if cfg.recentes <= 0:
            return None
        clip = f"{time.time_ns():x}"
        (pasta_recentes / f"{clip}.wav").write_bytes(para_wav(audio))
        meta = {"clip": clip, "quando": time.time(), "segundos": round(len(audio) / TAXA, 1), **resultado, "emb": [float(x) for x in emb]}
        (pasta_recentes / f"{clip}.json").write_text(json.dumps(meta), encoding="utf-8")
        for velho in sorted(pasta_recentes.glob("*.json"))[: -cfg.recentes]:
            velho.unlink(missing_ok=True)
            velho.with_suffix(".wav").unlink(missing_ok=True)
        return clip

    def ler_clip(clip: str) -> dict:
        arq = pasta_recentes / f"{clip}.json"
        if not clip.isalnum() or not arq.exists():
            raise HTTPException(404, "Gravação não encontrada.")
        return json.loads(arq.read_text(encoding="utf-8"))

    @app.get("/health")
    async def health():
        return {"status": "ok", "pessoas": app.state.perfis.resumo(), "limiar": cfg.limiar}

    @app.post("/v1/identificar", dependencies=[Depends(exigir_token)])
    async def identificar(request: Request, sample_rate: int = TAXA):
        """Corpo: áudio PCM de 16 bits, mono (o formato do pipeline de voz do HA)."""
        inicio = time.monotonic()
        audio = reamostrar(pcm16_para_float(await request.body()), sample_rate)
        if len(audio) < cfg.minimo_s * TAXA:
            return {"falante": None, "nome": None, "score": None, "scores": {}, "motivo": "fala curta demais"}
        emb = await embedding(audio)
        res = app.state.perfis.identificar(emb, cfg.limiar, cfg.margem)
        res["clip"] = guardar(audio, emb, res)
        res["ms"] = int((time.monotonic() - inicio) * 1000)
        log.info("identificado", extra={k: res[k] for k in ("falante", "score", "scores", "ms")})
        return res

    @app.post("/v1/escuta", dependencies=[Depends(exigir_token)])
    async def nova_escuta():
        """Começa uma escuta. O HA manda trechos da fala enquanto ela acontece e
        encerra a escuta quando só sobra outra voz (TV, outra pessoa)."""
        _limpar_sessoes()
        sid = uuid.uuid4().hex
        sessoes[sid] = {"quando": time.monotonic(), "ref": None, "perfil": None, "pessoa": None}
        return {"escuta": sid}

    @app.post("/v1/escuta/{sid}/trecho", dependencies=[Depends(exigir_token)])
    async def trecho(sid: str, request: Request, sample_rate: int = TAXA):
        """Corpo: o último trecho da fala (uns 1,5 s), PCM de 16 bits mono.
        estado: silencio, referencia (primeiro trecho com voz), alvo ou outra."""
        sessao = sessoes.get(sid)
        if sessao is None:
            raise HTTPException(404, "Escuta não encontrada.")
        inicio = time.monotonic()
        sessao["quando"] = inicio
        audio = reamostrar(pcm16_para_float(await request.body()), sample_rate)
        rms = float(np.sqrt(np.mean(audio**2))) if len(audio) else 0.0
        if rms < cfg.alvo_silencio:
            return {"estado": "silencio", "rms": round(rms, 4), "ms": int((time.monotonic() - inicio) * 1000)}
        e = normalizar(await embedding(audio))
        res: dict = {"rms": round(rms, 4)}
        if sessao["ref"] is None:
            sessao["ref"] = e
            quem = app.state.perfis.identificar(e, cfg.limiar, cfg.margem)
            if quem["falante"]:
                sessao["pessoa"] = quem["falante"]
                sessao["perfil"] = app.state.perfis.centro(quem["falante"])
            res.update(estado="referencia", pessoa=sessao["pessoa"])
        else:
            sims = [float(np.dot(e, sessao["ref"]))]
            if sessao["perfil"] is not None:
                sims.append(float(np.dot(e, sessao["perfil"])))
            sim = max(sims)
            res.update(estado="alvo" if sim >= cfg.alvo_limiar else "outra", sim=round(sim, 3))
        res["ms"] = int((time.monotonic() - inicio) * 1000)
        log.info("escuta_trecho", extra={"escuta": sid[:8], **res})
        return res

    @app.delete("/v1/escuta/{sid}", dependencies=[Depends(exigir_token)])
    async def fim_escuta(sid: str):
        sessoes.pop(sid, None)
        return {"ok": True}

    @app.get("/v1/pessoas", dependencies=[Depends(exigir_token)])
    async def pessoas():
        return app.state.perfis.resumo()

    @app.delete("/v1/pessoas/{pessoa}", dependencies=[Depends(exigir_token)])
    async def remover(pessoa: str):
        if not app.state.perfis.remover(pessoa):
            raise HTTPException(404, "Pessoa não cadastrada.")
        return {"ok": True}

    @app.post("/v1/pessoas/{pessoa}/renomear", dependencies=[Depends(exigir_token)])
    async def renomear(pessoa: str, nome: str):
        if pessoa not in app.state.perfis.pessoas:
            raise HTTPException(404, "Pessoa não cadastrada.")
        try:
            return {"pessoa": app.state.perfis.renomear(pessoa, nome), "nome": nome.strip()}
        except ValueError as e:
            raise HTTPException(422, str(e))

    def _adicionar(pessoa: str, nome: str | None, emb) -> dict:
        if not id_valido(pessoa):
            raise HTTPException(422, "Use só letras minúsculas, números, - e _ no identificador.")
        return {"pessoa": pessoa, "amostras": app.state.perfis.adicionar(pessoa, nome, np.array(emb))}

    @app.post("/v1/pessoas/{pessoa}/gravacoes/{clip}", dependencies=[Depends(exigir_token)])
    async def cadastrar_gravacao(pessoa: str, clip: str, nome: str | None = None):
        """Usa uma das falas recentes como amostra da voz da pessoa."""
        meta = ler_clip(clip)
        out = _adicionar(pessoa, nome, meta["emb"])
        meta["cadastrado_como"] = pessoa
        (pasta_recentes / f"{clip}.json").write_text(json.dumps(meta), encoding="utf-8")
        return out

    @app.post("/v1/pessoas/{pessoa}/arquivo", dependencies=[Depends(exigir_token)])
    async def cadastrar_arquivo(pessoa: str, request: Request, nome: str | None = None):
        """Corpo: um arquivo WAV (PCM 16 bits). Vira uma amostra a cada 5 segundos."""
        try:
            audio = ler_wav(await request.body())
        except ValueError as e:
            raise HTTPException(422, str(e))
        passo = 5 * TAXA
        trechos = [audio[i : i + passo] for i in range(0, len(audio), passo)]
        trechos = [t for t in trechos if len(t) >= 2 * TAXA]
        if not trechos:
            raise HTTPException(422, "Gravação curta demais: grave pelo menos uns 10 segundos.")
        out = {}
        for t in trechos:
            out = _adicionar(pessoa, nome, await embedding(t))
        return out

    @app.get("/v1/recentes", dependencies=[Depends(exigir_token)])
    async def recentes():
        itens = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(pasta_recentes.glob("*.json"), reverse=True)]
        return [{k: v for k, v in i.items() if k != "emb"} for i in itens]

    @app.get("/v1/recentes/{clip}.wav", dependencies=[Depends(exigir_token)])
    async def ouvir(clip: str):
        ler_clip(clip)
        return Response((pasta_recentes / f"{clip}.wav").read_bytes(), media_type="audio/wav")

    @app.delete("/v1/recentes/{clip}", dependencies=[Depends(exigir_token)])
    async def apagar(clip: str):
        ler_clip(clip)
        (pasta_recentes / f"{clip}.json").unlink(missing_ok=True)
        (pasta_recentes / f"{clip}.wav").unlink(missing_ok=True)
        return {"ok": True}

    @app.get("/", include_in_schema=False)
    async def pagina():
        return FileResponse(PAGINA)

    return app
