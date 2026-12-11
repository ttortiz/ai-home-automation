"""Atalhos de conversa por voz resolvidos sem chamar o LLM.

- Comando de parar ("pare", "chega", "cancela"): o assistente fica em silêncio.
- Frase cortada no meio ("liga a luz do"): o assistente pede para continuar e o
  pedaço seguinte chega na mesma conversa, onde o LLM junta as partes.

Os dois são decididos por regra, em microssegundos, porque a pessoa está
esperando o alto-falante. Casos mais sutis de frase incompleta ficam com o LLM,
instruído no system prompt.
"""

import re
import unicodedata

CONTINUE_TEXT = "Pode continuar?"

# A frase inteira, depois de normalizada, precisa ser uma destas.
_STOP = {
    "pare", "para", "parar", "para de falar", "pare de falar", "pode parar", "chega",
    "cancela", "cancelar", "cancele", "esquece", "esqueca", "deixa", "deixa pra la",
    "deixa para la", "silencio", "fica quieto", "fica quieta", "cala a boca", "stop",
    "nada", "nada nao", "nao precisa",
    "para de ouvir", "pare de ouvir", "para de escutar", "pare de escutar",
    "nao e com voce", "nao estou falando com voce", "nao to falando com voce",
}

# Palavras que não fecham uma frase em português: artigos, preposições e
# contrações, conjunções. Uma frase que termina nelas foi cortada.
_DANGLING = {
    "a", "o", "as", "os", "um", "uma", "uns", "umas",
    "de", "do", "da", "dos", "das", "em", "no", "na", "nos", "nas", "num", "numa",
    "ao", "aos", "pro", "pra", "pros", "pras", "pelo", "pela", "pelos", "pelas",
    "com", "sem", "por", "ate", "sobre", "entre", "para",
    "e", "ou", "mas", "que", "se", "porque", "quando", "onde", "como", "tipo",
    "meu", "minha", "seu", "sua", "esse", "essa", "este", "esta", "aquele", "aquela",
}

# Nome do assistente que o STT às vezes deixa no texto ("nabu, pare", "pare, nabu").
_WAKE = re.compile(r"^((ok(ay)?|ei|hey|oi) )?nabu\b\s*")
_WAKE_END = re.compile(r"\s*\bnabu$")


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKD", text.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^\w\s]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return _WAKE_END.sub("", _WAKE.sub("", t)).strip()


def is_stop(text: str) -> bool:
    return normalize(text) in _STOP


def is_cut_off(text: str) -> bool:
    # Pergunta inteira ("Como é que você está?") não é frase cortada.
    if text.strip().endswith("?"):
        return False
    # Acentos contam: "é" e "está" fecham frase; só "e" e "esta" ficam penduradas.
    t = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", text.lower())).strip()
    words = _WAKE_END.sub("", _WAKE.sub("", t)).split()
    # Uma palavra só ("sala", "a") é resposta curta a uma pergunta, não frase cortada.
    return len(words) >= 2 and words[-1] in _DANGLING


# Oferta genérica no fim da resposta ("Quer que eu faça mais alguma coisa?"). Na voz,
# uma resposta que termina em pergunta reabre o microfone sem wake word, e aí o BOX
# capta TV e conversa do ambiente. O prompt já pede para não oferecer, mas o modelo
# às vezes oferece; por isso a oferta é tirada aqui.
_OFFER = re.compile(
    r"\s*(?:(?:e\s+)?(?:você\s+)?(?:quer|gostaria|deseja|precisa)(?:\s+de)?(?:\s+que\s+eu\s+\w+)?"
    r"|posso\s+(?:te\s+)?(?:ajudar|fazer)(?:\s+(?:em|com))?|tem)"
    r"\s+(?:mais\s+)?(?:alguma\s+coisa|algo|outra\s+coisa)(?:\s+mais)?(?:\s+\w+){0,4}\s*\?\s*$",
    re.IGNORECASE,
)


def strip_offer(text: str) -> str:
    """Tira do fim da resposta a oferta genérica de ajuda, se sobrar alguma resposta."""
    sem = _OFFER.sub("", text).rstrip()
    return sem if sem and sem != text.rstrip() and sem[-1] in ".!?…" else text
