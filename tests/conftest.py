import shutil
from pathlib import Path

import pytest
import yaml

from stagent import config, db

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture()
def workspace(tmp_path, monkeypatch):
    """Copie isolée de la configuration et base de données vide."""
    cfg = tmp_path / "config"
    shutil.copytree(ROOT / "config" / "exemples", cfg / "exemples")
    for f in (cfg / "exemples").glob("*.yaml"):  # les tests partent du profil d'exemple fictif
        shutil.copy2(f, cfg / f.name)
    # Les offres de test sont à Paris : on vise l'Île-de-France (zone prédéfinie).
    crit = yaml.safe_load((cfg / "criteres.yaml").read_text(encoding="utf-8"))
    crit["zones"] = ["Île-de-France"]
    (cfg / "criteres.yaml").write_text(yaml.safe_dump(crit, allow_unicode=True), encoding="utf-8")
    data = tmp_path / "data"
    monkeypatch.setattr(config, "CONFIG_DIR", cfg)
    monkeypatch.setattr(config, "PROFILE_FILE", cfg / "profil.yaml")
    monkeypatch.setattr(config, "CRITERIA_FILE", cfg / "criteres.yaml")
    monkeypatch.setattr(config, "SOURCES_FILE", cfg / "sources.yaml")
    monkeypatch.setattr(config, "APP_FILE", cfg / "application.yaml")
    monkeypatch.setattr(config, "DATA_DIR", data)
    monkeypatch.setattr(config, "BACKUP_DIR", data / "sauvegardes")
    monkeypatch.setattr(config, "DB_PATH", data / "agent.db")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    for k in ("GMAIL_ADRESSE", "GMAIL_MOT_DE_PASSE_APPLICATION", "ADZUNA_APP_ID", "ADZUNA_APP_KEY", "NOTIF_DESTINATAIRE"):
        monkeypatch.delenv(k, raising=False)
    db.reset_engine()
    yield tmp_path
    db.reset_engine()
