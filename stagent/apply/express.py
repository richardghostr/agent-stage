"""Candidature express : un bouton pour trouver, préparer et analyser ; un bouton pour envoyer.

1. « Trouver et préparer » (en arrière-plan) : recherche facultative, choix des meilleures offres
   pertinentes, dossier (CV + lettre) pour chacune, analyse du formulaire avec réponses rédigées.
   Les dossiers sans erreur sont validés d'office ; ceux qui ont une erreur attendent ta correction.
2. La revue liste ce qui est prêt. Tu peux relire ou corriger, puis « Envoyer » : l'agent remplit et
   clique lui-même sur « Envoyer » pour les formulaires simples (sans CAPTCHA ni compte), une
   candidature à la fois, avec une pause et un plafond quotidien. Une offre ne passe à « Envoyée »
   que si la plateforme affiche une confirmation.
"""

from __future__ import annotations

import json
import threading
import time

from sqlmodel import col, select

from .. import config, db, pipeline
from ..db import APPLIED, ApplicationRun, Document, Offer
from ..docgen import package
from . import filler, runner

state: dict = {"running": False, "phase": "", "total": 0, "done": 0, "current": "", "results": [], "stop": False}
_lock = threading.Lock()


def _resolve_aggregated(offers: list[Offer], limit: int = 30, http=None) -> int:
    """Annonces Adzuna & co : suit « Postuler » jusqu'au formulaire de l'employeur et le garde comme lien de candidature."""
    from ..sources import link
    from ..sources.base import Http

    http = http or Http(delay=1.0, retries=0)
    n = 0
    for o in offers[:limit]:
        if state.get("stop"):
            break
        state["current"] = f"lien réel : {o.title}"
        final = link.resolve_apply(http, o.url)
        if final:
            with db.session() as s:
                row = s.get(Offer, o.id)
                row.apply_url = final
                s.add(row)
                db.log(s, "lien de candidature", f"offre {o.id} : suivi depuis {o.source}")
                s.commit()
            n += 1
    return n


def _candidates(n: int, min_score: int, resolve: bool = True, http=None) -> list[Offer]:
    with db.session() as s:
        applied_companies = {o.company for o in s.exec(select(Offer).where(Offer.status.in_(list(APPLIED)))) if o.company}
        rows = s.exec(select(Offer).where(Offer.category.in_(["Très pertinente", "Pertinente"]), Offer.expired == False,  # noqa: E712
                                          Offer.status.in_(["Nouvelle offre", "À analyser", "Sélectionnée", "Candidature à préparer",
                                                            "En attente de validation", "Prête à envoyer"]),
                                          col(Offer.score) >= min_score)
                      .order_by(col(Offer.score).desc(), col(Offer.first_seen).desc())).all()
    if resolve:
        relayed = [o for o in rows if not o.apply_url and filler.target(o.url, None, o.source).blocked
                   and any(a in (o.url or "") for a in filler.AGGREGATORS)]
        if relayed and _resolve_aggregated(relayed[: n * 2], http=http):
            return _candidates(n, min_score, resolve=False)
    out = []
    for o in rows:
        t = filler.target(o.url, o.apply_url, o.source)
        if t.blocked or not t.url or (o.company and o.company in applied_companies):
            continue
        out.append(o)
        if len(out) >= n:
            break
    return out


def start_prepare(n: int = 10, min_score: int = 60, search_first: bool = False, client=None, wait: bool = False, http=None) -> bool:
    if not _lock.acquire(blocking=False):
        return False
    state.update(running=True, phase="recherche" if search_first else "préparation", total=0, done=0, current="", results=[], stop=False)

    def job():
        try:
            if search_first:
                state["current"] = "recherche des nouvelles offres"
                pipeline.collect()
            todo = _candidates(n, min_score, http=http)
            state.update(phase="préparation", total=len(todo))
            for o in todo:
                if state["stop"]:
                    break
                state["current"] = f"{o.title} · {o.company or '?'}"
                state["results"].append(_prepare_one(o.id, client))
                state["done"] += 1
        finally:
            state.update(running=False, current="", phase="terminé")
            _lock.release()

    t = threading.Thread(target=job, daemon=True, name="express")
    t.start()
    if wait:
        t.join()
    return True


def _prepare_one(oid: int, client) -> dict:
    with db.session() as s:
        o = s.get(Offer, oid)
        has_docs = s.exec(select(Document).where(Document.offer_id == oid)).first() is not None
        title, company, status = o.title, o.company, o.status
    res = {"id": oid, "title": title, "company": company}
    try:
        if not has_docs:
            package.prepare(oid, client=client)
        if status != "Prête à envoyer":
            package.validate(oid)  # refuse s'il reste une erreur (chiffre ou outil absent de ton profil)
        runner.analyse(oid, client=client)
        res["etat"] = "prête" if not review_item(oid)["blockers"] else "à finir"
    except package.PrepError as exc:
        res["etat"], res["message"] = "à corriger", str(exc)
    except Exception as exc:  # noqa: BLE001 - une offre en échec n'arrête pas les autres
        res["etat"], res["message"] = "erreur", f"{type(exc).__name__}: {exc}"[:200]
    return res


def review_item(oid: int) -> dict:
    run = runner.last_run(oid)
    with db.session() as s:
        o = s.get(Offer, oid)
        docs = {d.kind: d for d in s.exec(select(Document).where(Document.offer_id == oid))}
    fields = json.loads(run.fields) if run and run.fields else []
    if run is None or run.mode not in ("analyse", "envoi auto"):
        why = ["formulaire pas encore analysé"]
    else:
        why = runner.blockers(fields, run.captcha, run.login, 0 if "Bouton d'envoi introuvable" in (run.message or "") else 1)
    tgt = filler.target(o.url, o.apply_url, o.source)
    if tgt.blocked or not tgt.url:
        why = [tgt.blocked or "pas de lien de candidature"]
    elif tgt.account:
        why = [f"site à compte {tgt.account} : la fenêtre de l'agent s'ouvre pré-remplie, connecte-toi si besoin et termine"] + \
              [w for w in why if w.startswith(("CAPTCHA", "connexion"))]
    # « Semi » : l'agent pré-remplit dans sa fenêtre, tu finis (CAPTCHA, connexion, site à compte).
    semi_only = ("CAPTCHA", "connexion", "site à compte")
    return {"offer": o, "run": run, "fields": fields, "blockers": why, "target": tgt, "docs": docs,
            "proposed": [f for f in fields if f.get("status") == "proposé" and f.get("type") not in ("select", "radio")],
            "auto": not why, "semi": bool(why) and not tgt.blocked and all(w.startswith(semi_only) for w in why)}


def review() -> list[dict]:
    """Offres prêtes à envoyer, dans l'ordre du score."""
    with db.session() as s:
        ids = [o.id for o in s.exec(select(Offer).where(Offer.status == "Prête à envoyer").order_by(col(Offer.score).desc()))]
    return [review_item(i) for i in ids]


def start_send(oids: list[int], edited: dict[int, dict[str, str]], accept_consent: bool, pause_s: int | None = None,
               pw_factory=None, client=None, wait: bool = False) -> int:
    """Envoie les candidatures choisies, une à une. Les formulaires avec CAPTCHA s'ouvrent pré-remplis : tu cliques."""
    if not oids or not _lock.acquire(blocking=False):
        return 0
    st = runner.settings()
    pause_s = st["pause_entre_envois_secondes"] if pause_s is None else pause_s
    room = max(0, st["max_envois_par_jour"] - runner.sent_today())
    oids = oids[:room]
    if not oids:
        _lock.release()
        return 0
    state.update(running=True, phase="envoi", total=len(oids), done=0, current="", results=[], stop=False)

    def job():
        try:
            items = [review_item(oid) for oid in oids]
            items.sort(key=lambda it: it["semi"])  # d'abord les envois automatiques, puis les fenêtres à finir
            for i, item in enumerate(items):
                if state["stop"]:
                    break
                o = item["offer"]
                oid = o.id
                state["current"] = f"{o.title} · {o.company or '?'}"
                res = {"id": oid, "title": o.title, "company": o.company}
                if item["semi"]:
                    # Une fenêtre à la fois : l'agent attend que tu envoies (ou fermes) avant d'ouvrir la suivante.
                    state["current"] += " : fenêtre ouverte, à toi de finir"
                    run_id = runner.start_fill(oid, client=client, accept_consent=accept_consent, pw_factory=pw_factory, wait=True)
                    with db.session() as s:
                        run = s.get(ApplicationRun, run_id)
                        res["etat"], res["message"] = run.state, run.message or run.confirmation
                else:
                    etat, msg = runner.submit(oid, pw_factory=pw_factory, client=client, accept_consent=accept_consent,
                                              edited=edited.get(oid))
                    res["etat"], res["message"] = etat, msg
                state["results"].append(res)
                state["done"] += 1
                if i < len(items) - 1 and pause_s and not item["semi"]:
                    for _ in range(pause_s):  # rythme humain : pas de rafale vers les plateformes
                        if state["stop"]:
                            break
                        time.sleep(1)
        finally:
            state.update(running=False, current="", phase="terminé")
            _lock.release()

    t = threading.Thread(target=job, daemon=True, name="envoi")
    t.start()
    if wait:
        t.join()
    return len(oids)


def stop() -> None:
    state["stop"] = True
