#!/usr/bin/env bash
set -euo pipefail

export NVM_DIR="$HOME/.nvm"
if [ ! -s "$NVM_DIR/nvm.sh" ]; then
  echo "Node.js is missing. Set the Render Build Command to: bash render-build.sh" >&2
  exit 1
fi
source "$NVM_DIR/nvm.sh"
nvm use 22
command -v codex >/dev/null 2>&1 || {
  echo "Codex CLI is missing. Redeploy after running bash render-build.sh." >&2
  exit 1
}
exec python -m uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-10000}"
