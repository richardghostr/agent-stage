#!/usr/bin/env sh
# Lance l'agent de stage sous macOS ou Linux.
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  echo "Installation (première fois uniquement, quelques minutes)..."
  python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt && .venv/bin/python -m playwright install chromium || exit 1
fi
# Crée la configuration manquante et met le profil à jour si besoin (sans rien écraser).
.venv/bin/python -m stagent init
( sleep 2; (command -v xdg-open >/dev/null && xdg-open http://127.0.0.1:8765) || open http://127.0.0.1:8765 ) >/dev/null 2>&1 &
exec .venv/bin/python -m stagent serve
