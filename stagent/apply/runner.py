"""Orchestration : analyse (navigateur invisible) et pré-remplissage (fenêtre visible, sur ton ordinateur)."""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

from sqlmodel import col, select

from .. import config, db, profile as prof
from ..db import APPLIED, ApplicationRun, Document, Offer, SavedAnswer, now
from . import answers as ans, fields as fl, filler, session

log = logging.getLogger("stagent.apply")
_running: dict[int, threading.Thread] = {}


class ApplyError(RuntimeError):
    pass


def settings() -> dict:
    a = config.read_yaml(config.APP_FILE).get("candidature") or {}
    return {"fenetre_visible": a.get("fenetre_visible", True), "attente_minutes": int(a.get("attente_minutes", 45)),
            "delai_chargement_secondes": int(a.get("delai_chargement_secondes", 30)),
            "reponses_ia": a.get("reponses_ia", True),
            "pause_entre_envois_secondes": int(a.get("pause_entre_envois_secondes", 45)),
            "max_envois_par_jour": int(a.get("max_envois_par_jour", 20))}


def _context(offer_id: int):
    """Tout ce qu'il faut pour remplir : offre, cible, valeurs, fichiers, réponses mémorisées."""
    p = prof.load()
    crit = config.read_yaml(config.CRITERIA_FILE)
    with db.session() as s:
        offer = s.get(Offer, offer_id)
        if not offer:
            raise ApplyError("Offre introuvable.")
        if offer.status in APPLIED:
            raise ApplyError("Une candidature a déjà été envoyée pour cette offre.")
        docs = {d.kind: d for d in s.exec(select(Document).where(Document.offer_id == offer_id))}
        saved = [(a.question, a.answer) for a in s.exec(select(SavedAnswer))]
        s.expunge(offer)
    if not docs:
        raise ApplyError("Prépare et valide d'abord le dossier de candidature.")
    if offer.status != "Prête à envoyer":
        raise ApplyError("Valide d'abord le dossier (statut « Prête à envoyer »).")
    letter = docs.get("lettre")
    values = fl.profile_values(p, crit, json.loads(offer.sources or "[]"), letter.content if letter else None)
    files = {}
    if docs.get("cv") and docs["cv"].pdf_path and Path(docs["cv"].pdf_path).exists():
        files["resume_file"] = docs["cv"].pdf_path
    if letter and letter.pdf_path and Path(letter.pdf_path).exists():
        files["cover_file"] = letter.pdf_path
    tgt = filler.target(offer.url, offer.apply_url, offer.source)
    extra = {"profile": p, "letter": letter.content if letter else None,
             "offer": {"title": offer.title, "company": offer.company, "description": offer.description or ""},
             "previous": _previous_answers(offer_id)}
    return offer, tgt, values, files, saved, extra


def _previous_answers(offer_id: int) -> dict[str, str]:
    """Réponses proposées ou relues lors du dernier passage sur cette offre (réutilisées, pas régénérées)."""
    run = last_run(offer_id)
    if not run or not run.fields:
        return {}
    return {f["label"]: f["value"] for f in json.loads(run.fields)
            if f.get("status") in ("proposé",) and f.get("value") and f.get("type") not in ("file", "checkbox")}


def manual_sheet(offer_id: int) -> dict:
    """Fiche pour candidater à la main : valeurs à copier, fichiers à joindre."""
    offer, tgt, values, files, _, _ = _context(offer_id)
    rows = [{"champ": fl.LABELS_FR.get(k, k), "valeur": v, "source": src} for k, (v, src) in values.items() if k != "cover_text"]
    return {"url": tgt.url, "raison": tgt.blocked, "lignes": rows, "fichiers": files,
            "lettre": values.get("cover_text", ("", ""))[0]}


def _new_run(offer_id: int, mode: str, tgt: filler.Target) -> int:
    with db.session() as s:
        run = ApplicationRun(offer_id=offer_id, mode=mode, platform=tgt.platform, url=tgt.url or "")
        s.add(run)
        s.commit()
        return run.id


def _update(run_id: int, **kw) -> None:
    with db.session() as s:
        run = s.get(ApplicationRun, run_id)
        for k, v in kw.items():
            setattr(run, k, v)
        if kw.get("state") and kw["state"] not in ("en cours", "à toi d'envoyer"):
            run.finished_at = now()
        s.add(run)
        s.commit()


def _open(pw, visible: bool):
    if visible:
        # Navigateur de l'agent : tes connexions aux sites carrières y restent d'une fois sur l'autre.
        ctx = session.launch_visible(pw)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        return ctx, page
    ctx = session.new_headless_context(pw)  # en arrière-plan : avec tes connexions enregistrées
    return ctx, ctx.new_page()


FIELDS_SIGNATURE_JS = """() => location.href + '|' + [...document.querySelectorAll('input, textarea, select')]
  .filter((e) => e.type !== 'hidden' && (e.offsetParent !== null || e.type === 'file'))
  .map((e) => (e.name || e.id || e.type) + (e.dataset.agentId ? '' : '*')).join(',')"""


def _signature(page) -> str:
    sig = []
    for fr in page.frames:
        try:
            sig.append(fr.evaluate(FIELDS_SIGNATURE_JS))
        except Exception:  # noqa: BLE001
            pass
    return " ".join(sig)


def _process(page, run_id: int, tgt: filler.Target, values, files, saved, do_fill: bool, extra: dict | None = None,
             client=None, accept_consent: bool = False) -> filler.ScanResult:
    page.goto(tgt.url, wait_until="domcontentloaded", timeout=settings()["delai_chargement_secondes"] * 1000)
    try:
        page.wait_for_load_state("networkidle", timeout=10_000)
    except Exception:  # noqa: BLE001 - certaines pages ne se calment jamais
        pass
    result = filler.scan(page)
    fl.plan_fields(result.fields, values, saved, files)
    if extra is not None and settings()["reponses_ia"] and result.fields and not result.login:
        summary = ans.complete(result.fields, extra["profile"], extra["offer"], extra["letter"], client=client,
                               accept_consent=accept_consent, previous=extra.get("previous"))
        if summary["proposes"]:
            result.notes.append(f"{summary['proposes']} réponse(s) rédigée(s) {'par l’IA locale' if summary['ia'] else 'à partir de ton profil'} : à relire.")
        result.notes += [f"À vérifier : {a}" for a in summary["alertes"]]
    if result.login:
        result.notes.append("Page de connexion détectée : l'agent s'arrête. Connecte-toi toi-même dans la fenêtre, puis relance le pré-remplissage.")
    if result.captcha:
        result.notes.append("CAPTCHA présent : l'agent n'y touche pas. Tu le valideras toi-même au moment d'envoyer.")
    if result.fields and result.submit_count < 1:
        result.notes.append("Bouton d'envoi introuvable.")
    if not result.fields:
        result.notes.append("Aucun champ trouvé : le formulaire s'ouvre peut-être après un bouton « Postuler ». Clique dessus, puis relance.")
    if do_fill and not result.login and result.fields:
        filler.fill(page, result.fields)
        filler.highlight(page)
    _update(run_id, fields=fl.dumps(result.fields), captcha=result.captcha, login=result.login, url=result.url,
            message=" ".join(result.notes))
    return result


def analyse(offer_id: int, pw_factory=None, client=None) -> int:
    """Ouvre le formulaire sans l'afficher, liste les champs et ce que l'agent y mettrait (réponses rédigées comprises). Ne remplit rien."""
    offer, tgt, values, files, saved, extra = _context(offer_id)
    run_id = _new_run(offer_id, "analyse", tgt)
    if tgt.blocked or not tgt.url:
        _update(run_id, state="bloquée", message=tgt.blocked or "pas de lien")
        return run_id
    from playwright.sync_api import sync_playwright

    try:
        with (pw_factory or sync_playwright)() as pw:
            ctx, page = _open(pw, visible=False)
            try:
                res = _process(page, run_id, tgt, values, files, saved, do_fill=False, extra=extra, client=client)
            finally:
                ctx.close()
        missing = sum(1 for f in res.fields if f.status == "manquant")
        state = "bloquée" if res.login else "analysée"
        _update(run_id, state=state, message=(f"{len(res.fields)} champ(s), {missing} sans réponse. " + " ".join(res.notes)).strip())
    except Exception as exc:  # noqa: BLE001
        log.exception("analyse impossible")
        _update(run_id, state="erreur", message=f"{type(exc).__name__}: {exc}"[:400])
    with db.session() as s:
        db.log(s, "formulaire analysé", f"offre {offer_id} · {tgt.platform}")
        s.commit()
    return run_id


def start_fill(offer_id: int, pw_factory=None, visible: bool | None = None, timeout_s: int | None = None, wait: bool = False,
               client=None, accept_consent: bool = False, wait_login: bool | None = None) -> int:
    """Ouvre une fenêtre visible, pré-remplit, puis attend que TU envoies. S'exécute en arrière-plan."""
    offer, tgt, values, files, saved, extra = _context(offer_id)
    if tgt.blocked or not tgt.url:
        raise ApplyError(f"Pré-remplissage impossible : {tgt.blocked or 'pas de lien de candidature'}. Utilise la fiche manuelle.")
    if offer_id in _running and _running[offer_id].is_alive():
        raise ApplyError("Une fenêtre est déjà ouverte pour cette offre.")
    st = settings()
    visible = st["fenetre_visible"] if visible is None else visible
    timeout_s = timeout_s if timeout_s is not None else st["attente_minutes"] * 60
    wait_login = visible if wait_login is None else wait_login  # attendre ta connexion n'a de sens que si tu vois la fenêtre
    run_id = _new_run(offer_id, "remplissage", tgt)

    def job():
        from playwright.sync_api import sync_playwright

        locked = False
        try:
            if visible:  # le profil de l'agent ne s'ouvre qu'une fois à la fois
                locked = session._visible_lock.acquire(timeout=3600)
                if not locked:
                    _update(run_id, state="erreur", message="Le navigateur de l'agent est resté ouvert : ferme-le puis relance.")
                    return
            with (pw_factory or sync_playwright)() as pw:
                ctx, page = _open(pw, visible)
                saver = session.Saver(ctx) if visible else (lambda: None)
                try:
                    res = _process(page, run_id, tgt, values, files, saved, do_fill=True, extra=extra, client=client,
                                   accept_consent=accept_consent)
                    if res.login:
                        if not wait_login:
                            _update(run_id, state="bloquée")
                            return
                        # Tu te connectes dans la fenêtre ; l'agent attend, puis reprend tout seul.
                        _update(run_id, state="connexion", message="Connecte-toi dans la fenêtre de l'agent : il reprend le remplissage tout seul.")
                        deadline = time.monotonic() + min(15 * 60, timeout_s)
                        while time.monotonic() < deadline and not page.is_closed():
                            page.wait_for_timeout(1500)
                            saver()
                            again = filler.scan(page)
                            if not again.login and again.fields:
                                res = _process(page, run_id, tgt, values, files, saved, do_fill=True, extra=extra, client=client,
                                               accept_consent=accept_consent)
                                break
                        if res.login:
                            _update(run_id, state="bloquée", message="Connexion non faite dans le temps imparti.")
                            return
                    baseline = filler.confirmation(page)
                    _update(run_id, state="à toi d'envoyer")
                    last_sig = [_signature(page)]

                    def tick():
                        # Parcours en plusieurs pages (Workday…) : chaque nouvelle page est remplie à son tour,
                        # sans toucher à ce qui est déjà saisi.
                        saver()
                        sig = _signature(page)
                        if sig and sig != last_sig[0]:
                            last_sig[0] = sig
                            try:
                                page.wait_for_timeout(800)
                                nxt = filler.scan(page)
                                if nxt.fields and not nxt.login:
                                    fl.plan_fields(nxt.fields, values, saved, files)
                                    if settings()["reponses_ia"]:
                                        ans.complete(nxt.fields, extra["profile"], extra["offer"], extra["letter"], client=client,
                                                     accept_consent=accept_consent, previous=extra.get("previous"))
                                    filler.fill(page, nxt.fields, only_empty=True)
                                    filler.highlight(page)
                            except Exception:  # noqa: BLE001 - page en cours de chargement
                                pass

                    outcome, text = filler.wait_for_submission(page, timeout_s=timeout_s, baseline=baseline, on_tick=tick)
                    _update(run_id, state=outcome, confirmation=text)
                    if outcome == "confirmée":
                        with db.session() as s:
                            o = s.get(Offer, offer_id)
                            db.set_status(s, o, "Envoyée", f"confirmation de la plateforme : « {text[:200]} »")
                            db.log(s, "candidature envoyée", f"offre {offer_id} · confirmée par la plateforme")
                            s.commit()
                finally:
                    if visible:
                        session.save(ctx)
                    try:
                        ctx.close()
                    except Exception:  # noqa: BLE001
                        pass
        except Exception as exc:  # noqa: BLE001
            log.exception("pré-remplissage impossible")
            _update(run_id, state="erreur", message=f"{type(exc).__name__}: {exc}"[:400])
        finally:
            if locked:
                session._visible_lock.release()

    with db.session() as s:
        db.log(s, "pré-remplissage lancé", f"offre {offer_id} · {tgt.platform}")
        s.commit()
    t = threading.Thread(target=job, daemon=True)
    _running[offer_id] = t
    t.start()
    if wait:
        t.join()
    return run_id


def save_answers(pairs: list[tuple[str, str]]) -> int:
    n = 0
    with db.session() as s:
        for q, a in pairs:
            q, a = q.strip(), a.strip()
            if not q or not a:
                continue
            existing = next((x for x in s.exec(select(SavedAnswer)) if fl.similar(x.question, q) >= 0.9), None)
            if existing:
                existing.answer, existing.updated_at = a, now()
                s.add(existing)
            else:
                s.add(SavedAnswer(question=q, answer=a))
            n += 1
        db.log(s, "réponses enregistrées", f"{n} réponse(s)")
        s.commit()
    return n


def last_run(offer_id: int) -> ApplicationRun | None:
    with db.session() as s:
        return s.exec(select(ApplicationRun).where(ApplicationRun.offer_id == offer_id).order_by(col(ApplicationRun.id).desc())).first()


# ---------- Envoi automatique (candidature express) ----------

OK_STATUSES = ("rempli", "proposé", "ignoré")


def blockers(fields: list[dict] | list[fl.Field], captcha: bool, login: bool, submit_count: int, accept_consent: bool = True) -> list[str]:
    """Raisons pour lesquelles un formulaire ne peut pas être envoyé sans toi (liste vide = envoi automatique possible)."""
    get = (lambda f, k: f.get(k)) if fields and isinstance(fields[0], dict) else (lambda f, k: getattr(f, k))
    out = []
    if login:
        out.append("connexion à un compte demandée")
    if captcha:
        out.append("CAPTCHA sur la page : tu cliques toi-même sur « Envoyer »")
    if not fields:
        out.append("aucun champ trouvé (formulaire derrière un bouton « Postuler » ?)")
    else:
        if submit_count < 1:
            out.append("bouton d'envoi introuvable")
        # Garde-fou : sans champ pour joindre le CV, ce n'est probablement pas un formulaire de candidature
        # (inscription à une alerte, newsletter, recherche…). L'agent n'y clique jamais.
        if not any(get(f, "type") == "file" and get(f, "key") in ("resume_file", "cover_file") for f in fields):
            out.append("aucun champ pour joindre le CV : ce n'est sans doute pas le formulaire de candidature")
    for f in fields:
        if not get(f, "required"):
            continue
        st, key = get(f, "status"), get(f, "key")
        if key == "consent" and accept_consent and get(f, "type") == "checkbox":
            continue  # cochée au moment de l'envoi, avec ton accord donné dans la revue
        if st not in OK_STATUSES:
            out.append(f"« {get(f, 'label')[:60]} » : {'à décider par toi' if st == 'à toi' else st}")
    return out


def sent_today() -> int:
    start = now().replace(hour=0, minute=0, second=0, microsecond=0)
    with db.session() as s:
        return len(s.exec(select(ApplicationRun).where(ApplicationRun.mode == "envoi auto", ApplicationRun.state == "confirmée",
                                                       ApplicationRun.started_at >= start)).all())


# Choisit le bouton d'envoi du même formulaire que le champ CV ; à défaut, le plus proche dans la page.
PICK_SUBMIT_JS = """(cvId) => {
  const cv = document.querySelector(`[data-agent-id="${cvId}"]`);
  const all = [...document.querySelectorAll('[data-agent-submit]')];
  if (!cv || !all.length) return all.length ? all[0].dataset.agentSubmit : null;
  const form = cv.closest('form');
  if (form) {
    const inForm = all.filter((b) => b.form === form || form.contains(b));
    if (inForm.length) return inForm[inForm.length - 1].dataset.agentSubmit;
  }
  // Pas de <form> (formulaires React) : le bouton qui partage le plus proche conteneur avec le champ CV.
  for (let box = cv.parentElement; box; box = box.parentElement) {
    const hit = all.find((b) => box.contains(b));
    if (hit) return hit.dataset.agentSubmit;
  }
  return null;
}"""

SUBMIT_ERRORS_JS = """() => {
  const bad = [...document.querySelectorAll('[aria-invalid="true"], input:invalid, textarea:invalid, select:invalid')]
    .filter((e) => e.offsetParent !== null).length;
  const msg = [...document.querySelectorAll('[role="alert"], .error, .field-error, .error-message, [class*="error"]')]
    .map((e) => (e.innerText || '').trim()).filter((t) => t && t.length < 200).slice(0, 3);
  return { bad, msg };
}"""


def submit(offer_id: int, pw_factory=None, client=None, accept_consent: bool = False, wait_s: int = 40,
           edited: dict[str, str] | None = None) -> tuple[str, str]:
    """Remplit puis clique sur « Envoyer » si (et seulement si) rien ne demande ton intervention.
    Statut « Envoyée » uniquement si la plateforme affiche une confirmation. Renvoie (état, message)."""
    offer, tgt, values, files, saved, extra = _context(offer_id)
    if tgt.blocked or not tgt.url:
        return "bloquée", tgt.blocked or "pas de lien de candidature"
    if tgt.account:
        return "à finir toi-même", f"site à compte ({tgt.account}) : pré-remplissage dans la fenêtre de l'agent, tu termines"
    if edited:
        extra["previous"] = {**extra.get("previous", {}), **edited}
    run_id = _new_run(offer_id, "envoi auto", tgt)
    shot = config.DATA_DIR / "captures" / f"offre-{offer_id}.png"
    shot.parent.mkdir(parents=True, exist_ok=True)
    from playwright.sync_api import sync_playwright

    state, message, confirm = "erreur", "", ""
    try:
        with (pw_factory or sync_playwright)() as pw:
            ctx, page = _open(pw, visible=False)
            try:
                res = _process(page, run_id, tgt, values, files, saved, do_fill=True, extra=extra, client=client,
                               accept_consent=accept_consent)
                why = blockers(res.fields, res.captcha, res.login, res.submit_count, accept_consent)
                if why:
                    state, message = "à finir toi-même", " ; ".join(why[:4])
                else:
                    baseline = filler.confirmation(page)
                    cv = next(f for f in res.fields if f.type == "file" and f.key in ("resume_file", "cover_file"))
                    frame = page.frames[cv.frame] if cv.frame < len(page.frames) else page.main_frame
                    # Bouton d'envoi du formulaire qui contient le CV (pas un autre bouton de la page).
                    btn_id = frame.evaluate(PICK_SUBMIT_JS, cv.agent_id)
                    if btn_id is None:
                        raise ApplyError("bouton d'envoi du formulaire de candidature introuvable")
                    btn = frame.locator(f'[data-agent-submit="{btn_id}"]').first
                    try:
                        btn.click(timeout=6_000)
                    except Exception:  # noqa: BLE001 - bouton masqué (bandeau cookies, superposition) : envoi du formulaire lui-même
                        btn.evaluate("b => (b.form && b.form.requestSubmit) ? b.form.requestSubmit(b) : b.click()")
                    state, message = "à vérifier", "aucune confirmation affichée après l'envoi"
                    for _ in range(int(wait_s * 2)):
                        page.wait_for_timeout(500)
                        text = filler.confirmation(page)
                        if text and text != baseline:
                            state, message, confirm = "confirmée", "", text
                            break
                    if state != "confirmée":
                        try:
                            err = frame.evaluate(SUBMIT_ERRORS_JS)
                            if err["bad"] or err["msg"]:
                                message = "la page signale une erreur : " + (" / ".join(err["msg"]) or f"{err['bad']} champ(s) refusé(s)")
                        except Exception:  # noqa: BLE001 - page changée
                            pass
                        if filler.scan(page).captcha:
                            message = "un CAPTCHA est apparu après le clic : termine toi-même"
                try:
                    page.screenshot(path=str(shot), full_page=True)
                except Exception:  # noqa: BLE001
                    pass
            finally:
                ctx.close()
    except ApplyError as exc:
        state, message = "à finir toi-même", str(exc)
    except Exception as exc:  # noqa: BLE001
        log.exception("envoi automatique impossible")
        first = str(exc).strip().splitlines()[0] if str(exc).strip() else ""
        state, message = "erreur", f"{type(exc).__name__} : {first}"[:200]
    _update(run_id, state=state, message=message, confirmation=confirm)
    with db.session() as s:
        if state == "confirmée":
            o = s.get(Offer, offer_id)
            db.set_status(s, o, "Envoyée", f"envoi automatique, confirmation : « {confirm[:200]} »")
        db.log(s, "envoi automatique", f"offre {offer_id} : {state}{' · ' + message if message else ''}")
        s.commit()
    return state, message or confirm
