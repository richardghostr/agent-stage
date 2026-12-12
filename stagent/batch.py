"""Préparation en lot : les N meilleures offres, l'une après l'autre, en arrière-plan.

Rien n'est envoyé : chaque dossier attend ta relecture et ta validation, comme une préparation à l'unité.
"""

from __future__ import annotations

import threading

from sqlmodel import col, select

from . import db
from .db import Document, Offer
from .docgen import package

state: dict = {"running": False, "total": 0, "done": 0, "current": "", "results": [], "stop": False}
_lock = threading.Lock()

READY_STATUSES = ["Nouvelle offre", "À analyser", "Sélectionnée", "Candidature à préparer"]


def candidates(n: int, min_score: int = 0) -> list[Offer]:
    """Offres pertinentes sans dossier, les mieux notées d'abord."""
    with db.session() as s:
        prepared = set(s.exec(select(Document.offer_id)).all())
        rows = s.exec(
            select(Offer).where(Offer.category.in_(["Très pertinente", "Pertinente"]), Offer.expired == False,  # noqa: E712
                                Offer.status.in_(READY_STATUSES), col(Offer.score) >= min_score)
            .order_by(col(Offer.score).desc(), col(Offer.first_seen).desc())
        ).all()
        return [o for o in rows if o.id not in prepared][:n]


def start(n: int, min_score: int = 0) -> int:
    """Lance la préparation ; renvoie le nombre d'offres retenues (0 si déjà en cours ou rien à faire)."""
    if not _lock.acquire(blocking=False):
        return 0
    todo = candidates(n, min_score)
    if not todo:
        _lock.release()
        return 0
    state.update(running=True, total=len(todo), done=0, current="", results=[], stop=False)
    threading.Thread(target=_run, args=([(o.id, o.title, o.company) for o in todo],), daemon=True, name="lot").start()
    return len(todo)


def stop() -> None:
    state["stop"] = True


def _run(items: list[tuple[int, str, str | None]]) -> None:
    try:
        for oid, title, company in items:
            if state["stop"]:
                break
            state["current"] = f"{title} · {company or '?'}"
            try:
                res = package.prepare(oid)
                errors = sum(1 for f in res.flags if f["level"] == "erreur")
                state["results"].append({"id": oid, "title": title, "company": company, "ok": True,
                                         "message": f"{errors} point(s) à corriger" if errors else "prêt à relire"})
            except Exception as exc:  # noqa: BLE001 - une offre en échec n'arrête pas le lot
                state["results"].append({"id": oid, "title": title, "company": company, "ok": False,
                                         "message": str(exc)[:200]})
            state["done"] += 1
    finally:
        state.update(running=False, current="")
        _lock.release()
