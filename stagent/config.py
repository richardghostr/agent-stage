"""Configuration centralisée : chemins, secrets (.env) et fichiers YAML modifiables depuis l'interface."""

from __future__ import annotations

import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

ROOT = Path(os.environ.get("STAGENT_HOME", Path(__file__).resolve().parent.parent))
CONFIG_DIR = ROOT / "config"
DATA_DIR = Path(os.environ.get("STAGENT_DATA", ROOT / "data"))
BACKUP_DIR = DATA_DIR / "sauvegardes"
DB_PATH = DATA_DIR / "agent.db"
LOG_PATH = DATA_DIR / "agent.log"

PROFILE_FILE = CONFIG_DIR / "profil.yaml"
CRITERIA_FILE = CONFIG_DIR / "criteres.yaml"
SOURCES_FILE = CONFIG_DIR / "sources.yaml"
APP_FILE = CONFIG_DIR / "application.yaml"

load_dotenv(ROOT / ".env")


def secret(name: str) -> str | None:
    """Lit un secret dans l'environnement (.env). Jamais écrit en base ni dans les journaux."""
    value = os.environ.get(name, "").strip()
    return value or None


def set_secret(name: str, value: str) -> None:
    """Écrit un secret dans .env (créé si besoin) et le rend actif tout de suite. Jamais en base ni dans les journaux."""
    from dotenv import set_key

    env = ROOT / ".env"
    if not env.exists():
        example = ROOT / ".env.example"
        env.write_text(example.read_text(encoding="utf-8") if example.exists() else "", encoding="utf-8")
    value = (value or "").strip().strip('"').strip("'")
    set_key(str(env), name, value, quote_mode="never")
    os.environ[name] = value


def read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} doit contenir un dictionnaire YAML.")
    return data


def write_yaml(path: Path, data: dict[str, Any], header: str = "") -> None:
    """Écrit un YAML en gardant une copie datée de la version précédente."""
    backup(path)
    text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=110)
    path.write_text(header + text, encoding="utf-8")


def write_text_with_backup(path: Path, text: str) -> None:
    backup(path)
    path.write_text(text, encoding="utf-8")


def backup(path: Path) -> None:
    if path.exists():
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        shutil.copy2(path, BACKUP_DIR / f"{path.stem}-{stamp}{path.suffix}")


def header_of(path: Path) -> str:
    """Commentaires de tête d'un fichier YAML, pour les conserver à la réécriture."""
    if not path.exists():
        return ""
    lines = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            lines.append(line)
        else:
            break
    return "\n".join(lines) + ("\n" if lines else "")


EXAMPLES_DIR = CONFIG_DIR / "exemples"
CONFIG_FILES = ("profil.yaml", "criteres.yaml", "sources.yaml", "application.yaml")


def install_defaults() -> list[str]:
    """Copie les fichiers d'exemple qui manquent dans config/. Ne remplace jamais un fichier existant."""
    created = []
    examples = CONFIG_DIR / "exemples"
    for name in CONFIG_FILES:
        target = CONFIG_DIR / name
        if not target.exists() and (examples / name).exists():
            shutil.copy2(examples / name, target)
            created.append(name)
    return created


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    (ROOT / "documents").mkdir(exist_ok=True)


def app_settings() -> dict[str, Any]:
    defaults = {
        "planification": {"active": True, "frequence_heures": 4, "heure_debut": 8, "heure_fin": 20, "resume_quotidien": "08:30"},
        "notifications": {"email": True, "categories": ["Très pertinente", "Pertinente"], "relance_apres_jours": 10},
        "serveur": {"hote": "127.0.0.1", "port": 8765},
    }
    data = read_yaml(APP_FILE)
    for key, val in defaults.items():
        if isinstance(val, dict):
            val.update(data.get(key) or {})
            data[key] = val
        else:
            data.setdefault(key, val)
    return data
