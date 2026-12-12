"""Modèle de données (SQLite via SQLModel)."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Iterator

from pydantic import NaiveDatetime
from sqlalchemy import event
from sqlmodel import Field, Session, SQLModel, create_engine, select

from . import config

# Statuts de suivi, dans l'ordre du parcours d'une offre.
STATUSES = [
    "Nouvelle offre",
    "À analyser",
    "Sélectionnée",
    "Candidature à préparer",
    "En attente de validation",
    "Prête à envoyer",
    "Envoyée",
    "Accusé de réception",
    "Entretien",
    "Refusée",
    "Sans réponse",
    "Offre expirée",
    "Écartée",  # « Pas pour moi » : masquée des listes, jamais préparée
]
# Statuts où une candidature est partie : on bloque toute seconde candidature.
APPLIED = {"Envoyée", "Accusé de réception", "Entretien", "Refusée", "Sans réponse"}
PREPARING = {"Candidature à préparer", "En attente de validation", "Prête à envoyer"}

CATEGORIES = ["Très pertinente", "Pertinente", "À examiner", "Peu pertinente", "Incompatible"]


def now() -> datetime:
    return datetime.now().replace(microsecond=0)


class Offer(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    fingerprint: str = Field(index=True, unique=True)
    source: str = Field(index=True)
    sources: str = "[]"  # JSON : toutes les sources où l'offre a été vue
    source_ref: str | None = Field(default=None, index=True)  # ex. « lever:mistral »
    source_id: str | None = None
    url: str = Field(index=True)
    apply_url: str | None = None
    title: str
    company: str | None = None
    location: str | None = None
    remote: str | None = None
    published_at: NaiveDatetime | None = None
    description: str = ""
    contract_hint: str | None = None
    recruiter_contact: str | None = None
    extracted: str = "{}"  # JSON : durée, dates, niveau… extraits de l'annonce
    score: int | None = Field(default=None, index=True)
    category: str | None = Field(default=None, index=True)
    score_details: str = "{}"  # JSON : détail par critère
    score_version: str | None = None
    status: str = Field(default="Nouvelle offre", index=True)
    notes: str = ""
    first_seen: NaiveDatetime = Field(default_factory=now)
    last_seen: NaiveDatetime = Field(default_factory=now)
    expired: bool = False
    notified_at: NaiveDatetime | None = None
    updated_at: NaiveDatetime = Field(default_factory=now)

    def json(self, field: str) -> Any:
        return json.loads(getattr(self, field) or "null")


class StatusEvent(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    offer_id: int = Field(foreign_key="offer.id", index=True)
    from_status: str | None = None
    to_status: str
    note: str = ""
    at: NaiveDatetime = Field(default_factory=now)


class SourceRun(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    source: str = Field(index=True)
    started_at: NaiveDatetime = Field(default_factory=now)
    finished_at: NaiveDatetime | None = None
    ok: bool = False
    fetched: int = 0
    kept: int = 0
    new: int = 0
    message: str = ""


class Document(SQLModel, table=True):
    """Pièce de candidature préparée pour une offre (CV, lettre, e-mail, présentation courte)."""

    id: int | None = Field(default=None, primary_key=True)
    offer_id: int = Field(foreign_key="offer.id", index=True)
    kind: str  # cv | lettre | email | presentation
    content: str = ""  # texte (lettre, e-mail) ou JSON (choix faits pour le CV)
    pdf_path: str | None = None
    tex_path: str | None = None
    flags: str = "[]"  # JSON : alertes de vérification
    generator: str = ""
    created_at: NaiveDatetime = Field(default_factory=now)
    updated_at: NaiveDatetime = Field(default_factory=now)
    validated_at: NaiveDatetime | None = None


class ApplicationRun(SQLModel, table=True):
    """Une analyse ou un pré-remplissage de formulaire, avec son résultat."""

    id: int | None = Field(default=None, primary_key=True)
    offer_id: int = Field(foreign_key="offer.id", index=True)
    mode: str  # analyse | remplissage
    platform: str = ""
    url: str = ""
    state: str = "en cours"  # en cours | à toi d'envoyer | confirmée | fenêtre fermée | bloquée | erreur | délai dépassé
    message: str = ""
    fields: str = "[]"  # JSON : plan des champs
    captcha: bool = False
    login: bool = False
    confirmation: str = ""
    started_at: NaiveDatetime = Field(default_factory=now)
    finished_at: NaiveDatetime | None = None


class SavedAnswer(SQLModel, table=True):
    """Réponse que tu as donnée à une question de formulaire, réutilisée ensuite."""

    id: int | None = Field(default=None, primary_key=True)
    question: str = Field(index=True)
    answer: str
    uses: int = 0
    updated_at: NaiveDatetime = Field(default_factory=now)


class ActionLog(SQLModel, table=True):
    """Journal des actions : quoi et quand, sans contenu personnel."""

    id: int | None = Field(default=None, primary_key=True)
    at: NaiveDatetime = Field(default_factory=now, index=True)
    action: str
    detail: str = ""


_engine = None


def engine():
    global _engine
    if _engine is None:
        config.ensure_dirs()
        _engine = create_engine(f"sqlite:///{config.DB_PATH}", connect_args={"check_same_thread": False})

        @event.listens_for(_engine, "connect")
        def _pragma(conn, _):  # noqa: ANN001
            cur = conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA synchronous=NORMAL")   # sûr en WAL, bien plus rapide
            cur.execute("PRAGMA busy_timeout=5000")    # l'interface attend au lieu d'échouer pendant une collecte
            cur.close()

        SQLModel.metadata.create_all(_engine)
    return _engine


def reset_engine() -> None:
    """Pour les tests : oublie le moteur courant."""
    global _engine
    if _engine is not None:
        _engine.dispose()
    _engine = None


def session() -> Session:
    return Session(engine())


def log(s: Session, action: str, detail: str = "") -> None:
    s.add(ActionLog(action=action, detail=detail[:500]))


def set_status(s: Session, offer: Offer, status: str, note: str = "") -> None:
    if status not in STATUSES:
        raise ValueError(f"Statut inconnu : {status}")
    if status == offer.status and not note:
        return
    s.add(StatusEvent(offer_id=offer.id, from_status=offer.status, to_status=status, note=note[:1000]))
    offer.status = status
    offer.updated_at = now()
    s.add(offer)


def iter_offers(s: Session) -> Iterator[Offer]:
    yield from s.exec(select(Offer))
