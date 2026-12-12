"""Impressões de voz cadastradas e a comparação com uma fala nova.

Cada pessoa tem uma lista de amostras (embeddings de 192 números do ECAPA). A fala
nova é comparada, por similaridade de cosseno, com a média das amostras de cada um.
"""

import json
import re
import threading
from pathlib import Path

import numpy as np

_ID = re.compile(r"^[a-z0-9_-]{1,40}$")


def normalizar(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float32).reshape(-1)
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


def id_valido(pessoa: str) -> bool:
    return bool(_ID.match(pessoa))


def slug(nome: str) -> str:
    import unicodedata

    t = unicodedata.normalize("NFKD", nome.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:40]


class Perfis:
    def __init__(self, arquivo: Path) -> None:
        self.arquivo = arquivo
        self._lock = threading.Lock()
        self.pessoas: dict[str, dict] = {}
        if arquivo.exists():
            self.pessoas = json.loads(arquivo.read_text(encoding="utf-8")).get("pessoas", {})

    def _salvar(self) -> None:
        self.arquivo.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.arquivo.with_suffix(".tmp")
        tmp.write_text(json.dumps({"pessoas": self.pessoas}), encoding="utf-8")
        tmp.replace(self.arquivo)

    def resumo(self) -> list[dict]:
        return [{"id": k, "nome": v["nome"], "amostras": len(v["amostras"])} for k, v in sorted(self.pessoas.items())]

    def adicionar(self, pessoa: str, nome: str | None, emb: np.ndarray) -> int:
        if not id_valido(pessoa):
            raise ValueError("Use só letras minúsculas, números, - e _ no identificador.")
        with self._lock:
            p = self.pessoas.setdefault(pessoa, {"nome": nome or pessoa.capitalize(), "amostras": []})
            if nome:
                p["nome"] = nome
            p["amostras"].append([round(float(x), 6) for x in normalizar(emb)])
            self._salvar()
            return len(p["amostras"])

    def renomear(self, pessoa: str, nome: str) -> str:
        """Troca o nome (e o identificador, que vem do nome). Devolve o novo id."""
        novo = slug(nome)
        if not id_valido(novo):
            raise ValueError("Nome inválido.")
        with self._lock:
            p = self.pessoas.pop(pessoa)
            p["nome"] = nome.strip()
            if novo in self.pessoas:  # já existe: junta as amostras
                self.pessoas[novo]["amostras"].extend(p["amostras"])
                self.pessoas[novo]["nome"] = p["nome"]
            else:
                self.pessoas[novo] = p
            self._salvar()
        return novo

    def remover(self, pessoa: str) -> bool:
        with self._lock:
            if self.pessoas.pop(pessoa, None) is None:
                return False
            self._salvar()
            return True

    def centro(self, pessoa: str) -> np.ndarray | None:
        p = self.pessoas.get(pessoa)
        if not p or not p["amostras"]:
            return None
        return normalizar(np.mean([normalizar(np.array(a)) for a in p["amostras"]], axis=0))

    def identificar(self, emb: np.ndarray, limiar: float, margem: float) -> dict:
        """Quem tem a voz mais parecida. `falante` fica None se ninguém passar do
        limiar, ou se os dois mais parecidos estiverem perto demais um do outro."""
        e = normalizar(emb)
        scores = {}
        for pid, p in self.pessoas.items():
            if p["amostras"]:
                scores[pid] = round(float(np.dot(e, self.centro(pid))), 3)
        ordem = sorted(scores, key=scores.get, reverse=True)
        res = {"falante": None, "nome": None, "score": None, "scores": scores}
        if not ordem:
            res["motivo"] = "ninguém cadastrado"
            return res
        melhor = ordem[0]
        res["score"] = scores[melhor]
        if scores[melhor] < limiar:
            res["motivo"] = "voz não reconhecida"
        elif len(ordem) > 1 and scores[melhor] - scores[ordem[1]] < margem:
            res["motivo"] = "em dúvida entre duas pessoas"
        else:
            res.update(falante=melhor, nome=self.pessoas[melhor]["nome"])
        return res
