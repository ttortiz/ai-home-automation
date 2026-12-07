#!/bin/sh
# Sobe o orquestrador com a versão do commit atual gravada na imagem.
# Uso, no Mac mini, na pasta do repositório: ./scripts/deploy.sh
set -e
cd "$(dirname "$0")/.."
sha=$(git rev-parse --short HEAD)
quando=$(TZ=America/Sao_Paulo git log -1 --format=%cd --date=format-local:'%d/%m/%Y %H:%M')
sujo=""
git diff --quiet HEAD -- app config || sujo=" com alterações locais"
export APP_VERSION="commit $sha, de $quando$sujo"
echo "Versão: $APP_VERSION"
docker compose up -d --build
