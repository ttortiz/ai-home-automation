"""Conversões de áudio sem dependências pesadas: PCM 16 bits e WAV."""

import io
import wave

import numpy as np

TAXA = 16000


def pcm16_para_float(dados: bytes) -> np.ndarray:
    dados = dados[: len(dados) // 2 * 2]
    return np.frombuffer(dados, dtype="<i2").astype(np.float32) / 32768.0


def reamostrar(audio: np.ndarray, taxa: int) -> np.ndarray:
    if taxa == TAXA or len(audio) == 0:
        return audio
    n = int(round(len(audio) * TAXA / taxa))
    return np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype(np.float32)


def ler_wav(dados: bytes) -> np.ndarray:
    """WAV PCM de 16 bits, qualquer taxa, mono ou estéreo -> float32 mono 16 kHz."""
    try:
        with wave.open(io.BytesIO(dados)) as w:
            if w.getsampwidth() != 2:
                raise ValueError("O WAV precisa ser PCM de 16 bits.")
            canais, taxa = w.getnchannels(), w.getframerate()
            audio = pcm16_para_float(w.readframes(w.getnframes()))
    except (wave.Error, EOFError) as e:
        raise ValueError("Arquivo não é um WAV válido.") from e
    if canais > 1:
        audio = audio.reshape(-1, canais).mean(axis=1)
    return reamostrar(audio, taxa)


def para_wav(audio: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(TAXA)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
    return buf.getvalue()
