"""Modelo que transforma uma fala num embedding de voz (ECAPA-TDNN do SpeechBrain)."""

import numpy as np

MODELO_PADRAO = "speechbrain/spkrec-ecapa-voxceleb"


class Ecapa:
    def __init__(self, pasta: str, fonte: str = MODELO_PADRAO, threads: int = 2) -> None:
        import torch
        from speechbrain.inference.speaker import EncoderClassifier

        torch.set_num_threads(threads)
        self._torch = torch
        # Baixa o modelo (uns 80 MB) do Hugging Face na primeira vez e guarda na pasta.
        self._modelo = EncoderClassifier.from_hparams(source=fonte, savedir=pasta, run_opts={"device": "cpu"})

    def __call__(self, audio: np.ndarray) -> np.ndarray:
        """`audio`: float32 mono, 16 kHz, entre -1 e 1."""
        with self._torch.inference_mode():
            x = self._torch.from_numpy(np.ascontiguousarray(audio, dtype=np.float32)).unsqueeze(0)
            return self._modelo.encode_batch(x).squeeze().cpu().numpy()
