@echo off
rem Lance l'agent de stage sous Windows (double-clic).
cd /d "%~dp0"
if not exist .venv (
  echo Installation ^(premiere fois uniquement, quelques minutes^)...
  py -3 -m venv .venv || python -m venv .venv
  .venv\Scripts\python -m pip install -q -r requirements.txt
  .venv\Scripts\python -m playwright install chromium
)
rem Cree la configuration manquante et met le profil a jour si besoin (sans rien ecraser).
.venv\Scripts\python -m stagent init
start "" http://127.0.0.1:8765
.venv\Scripts\python -m stagent serve
