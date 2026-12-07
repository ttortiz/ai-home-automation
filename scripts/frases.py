"""Envia as frases de tests/frases.yaml para a API local e imprime as respostas.

Uso: uv run python scripts/frases.py USUARIO [URL]   (URL padrão http://localhost:8000)
USUARIO é o external_id do canal web em config/assistente.yaml.
Lê API_TOKEN do .env. Cada frase vai numa conversa nova. Gasta tokens do Claude.
"""

import sys
from pathlib import Path

import httpx2
import yaml

from app.settings import get_settings


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    user = sys.argv[1]
    url = (sys.argv[2] if len(sys.argv) > 2 else "http://localhost:8000").rstrip("/")
    token = get_settings().api_token
    frases = yaml.safe_load(Path("tests/frases.yaml").read_text(encoding="utf-8"))
    with httpx2.Client(timeout=120) as client:
        for i, f in enumerate(frases, 1):
            r = client.post(
                f"{url}/v1/messages",
                headers={"X-API-Key": token},
                json={"channel": "web", "external_user_id": user, "text": f["texto"]},
            )
            data = r.json()
            tools = ", ".join(a["tool"] for a in data.get("actions", [])) or "nenhuma"
            print(f"\n{i}. {f['texto']}\n   espera: {f['espera']}\n   resposta: {data.get('text', data)}\n   tools: {tools}")


if __name__ == "__main__":
    main()
