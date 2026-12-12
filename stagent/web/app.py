"""Interface locale (FastAPI + Jinja). Écoute uniquement sur 127.0.0.1."""

from __future__ import annotations

import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlmodel import col, func, select

from .. import batch, companies, config, db, llm, notify, pipeline, profile as prof, scheduler, sources
from ..db import APPLIED, CATEGORIES, PREPARING, STATUSES, ActionLog, ApplicationRun, Document, Offer, SourceRun, StatusEvent
from .. import profile_form as pf
from ..apply import email_draft, express, filler, runner, session as browser_session
from ..docgen import package
from ..scoring import WEIGHTS
from ..skills import FAMILY_LABELS
from ..skills import fold
from ..sources import aggregators, ats, link
from ..sources.base import Http, SourceError

HERE = Path(__file__).parent
templates = Jinja2Templates(directory=HERE / "templates")
templates.env.filters["fr_date"] = lambda d: d.strftime("%d/%m/%Y") if d else "–"
templates.env.filters["fr_datetime"] = lambda d: d.strftime("%d/%m %H:%M") if d else "–"
MONTHS_SHORT = ["janv.", "févr.", "mars", "avril", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]


def _ago(d) -> str:
    """« aujourd'hui », « hier », « il y a 3 j », « il y a 2 sem. »."""
    if not d:
        return ""
    days = (pipeline.now().date() - d.date()).days
    if days <= 0:
        return "aujourd'hui"
    if days == 1:
        return "hier"
    if days < 14:
        return f"il y a {days} j"
    if days < 60:
        return f"il y a {days // 7} sem."
    return f"il y a {days // 30} mois"


def _facts(o) -> list[tuple[str, str]]:
    """Faits clés d'une offre, tirés de l'analyse : [(icône, texte)]."""
    try:
        ex = json.loads(o.extracted or "{}")
    except ValueError:
        return []
    out = []
    v = lambda k: (ex.get(k) or {}).get("value") if isinstance(ex.get(k), dict) else None  # noqa: E731
    c = v("contract")
    if c:
        out.append(("briefcase", str(c).capitalize()))
    d = v("duration")
    if d and isinstance(d, list) and d[0]:
        out.append(("clock", f"{d[0]} mois" if d[0] == d[1] else f"{d[0]} à {d[1]} mois"))
    st = v("start")
    if st == "asap":
        out.append(("calendar", "dès que possible"))
    elif isinstance(st, str) and re.match(r"20\d\d-\d\d", st):
        y, m = st.split("-")
        out.append(("calendar", f"dès {MONTHS_SHORT[int(m) - 1]} {y}"))
    r = v("remote")
    if r:
        out.append(("home", "télétravail " + ("complet" if r == "complet" else "partiel")))
    return out


templates.env.filters["ago"] = _ago
# Libellés affichés : les statuts internes restent inchangés (base, tests, exports).
STATUS_LABELS = {"Nouvelle offre": "Nouvelle", "À analyser": "À regarder", "Sélectionnée": "Gardée", "Candidature à préparer": "À préparer",
                 "En attente de validation": "À relire", "Prête à envoyer": "Prête à envoyer"}
templates.env.filters["st"] = lambda st: STATUS_LABELS.get(st, st)
templates.env.globals["facts"] = _facts
templates.env.globals["CATEGORIES"] = CATEGORIES
templates.env.globals["STATUSES"] = STATUSES

_collect_lock = threading.Lock()
_collect_state: dict = {"running": False, "last": None}


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.ensure_dirs()
    config.install_defaults()
    db.engine()
    if app.state.with_scheduler:
        scheduler.start()
    yield
    scheduler.stop()


def create_app(with_scheduler: bool = True) -> FastAPI:
    app = FastAPI(title="Agent de stage", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.with_scheduler = with_scheduler
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")

    @app.middleware("http")
    async def same_origin_only(request: Request, call_next):
        """Bloque les requêtes POST venues d'un autre site (protection CSRF pour une appli locale)."""
        # /offres/recevoir n'enregistre rien : il affiche un formulaire pré-rempli que tu confirmes (favori « Envoyer à l'agent »).
        if request.method == "POST" and request.url.path != "/offres/recevoir" and not same_origin(request):
            return Response("Requête refusée : elle ne vient pas de l'agent de stage.", status_code=403, media_type="text/plain; charset=utf-8")
        response = await call_next(request)
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:"
        response.headers["Referrer-Policy"] = "same-origin"
        return response

    register(app)
    return app


LOCAL_HOSTS = ("127.0.0.1", "localhost", "testserver")


def same_origin(request: Request) -> bool:
    """Vrai si un POST vient des pages de l'agent lui-même (protection contre un site tiers)."""
    site = request.headers.get("sec-fetch-site")
    if site:  # navigateurs récents : en-tête fiable posé par le navigateur
        return site in ("same-origin", "none")
    origin = request.headers.get("origin")
    if origin and origin != "null":
        return urlparse(origin).hostname in LOCAL_HOSTS
    referer = request.headers.get("referer")
    if referer:
        return urlparse(referer).hostname in LOCAL_HOSTS
    return True  # ni Origin ni Referer : client local sans navigateur (outil, test)


PROFILE_HEADER = """# Profil candidat. Le plus simple est de le modifier depuis la page « Profil » de l'application.
# Guide du format : docs/PROFIL.md
"""


def profile_form_page(request: Request, data: dict, onboarding: bool, notice: str = "", error: str = "") -> HTMLResponse:
    from ..skills import FAMILY_LABELS as _FL

    crit = config.read_yaml(config.CRITERIA_FILE)
    families: dict[str, list] = {}
    if not onboarding:
        try:
            ev = prof.evidence(data)
        except Exception:  # noqa: BLE001 - brouillon incomplet
            ev = {}
        for e in sorted(ev.values(), key=lambda e: (-e.weight, -len(e.projects), e.skill)):
            families.setdefault(_FL[e.family], []).append(e)
    presets = json.dumps({k: d.get("intitules") for k, d in pf.DOMAINS.items()}, ensure_ascii=False).replace("</", "<\\/")
    text = config.PROFILE_FILE.read_text(encoding="utf-8") if config.PROFILE_FILE.exists() else ""
    pct, tips = pf.completeness(data)
    return render(request, "profile_form.html", nav="profile", f=pf.to_form(data, crit), onboarding=onboarding, notice=notice, pct=pct, tips=tips,
                  form_error=error, families=families, text=text, ia_ready=llm.Ollama().status()[0], domain_presets=presets)


async def import_files(base: dict, cv_upload, letter_upload, replace_lists: bool) -> tuple[dict, str, str]:
    """Lit les fichiers envoyés et prépare un brouillon de profil (non enregistré)."""
    import html as _html

    from .. import importer

    draft, notes, errors = base, [], []
    if cv_upload is not None and getattr(cv_upload, "filename", ""):
        raw = await cv_upload.read()
        try:
            text = importer.extract_text(cv_upload.filename, raw)
            by_ia = importer.llm_parse_cv(text)
            parsed = by_ia or importer.parse_cv(text)
            used_ia = by_ia is not None
            draft = pf.merge_import(draft, parsed, replace_lists)
            dest = config.DATA_DIR / "documents"
            dest.mkdir(parents=True, exist_ok=True)
            ext = Path(cv_upload.filename).suffix.lower()
            saved = dest / f"cv_importe{ext}"
            saved.write_bytes(raw)
            if ext == ".pdf":
                draft.setdefault("documents", {})["cv_original"] = str(saved)
            found = [lab for lab, ok in (("coordonnées", parsed["identite"]), (f"{len(parsed['formation'])} formation(s)", parsed["formation"]),
                     (f"{len(parsed['experiences'])} expérience(s)", parsed["experiences"]), (f"{len(parsed['projets'])} projet(s)", parsed["projets"]),
                     ("compétences", parsed["competences_cv"]), ("langues", parsed["langues"])) if ok]
            notes.append(f"<b>CV lu</b>{' avec l’IA locale' if used_ia else ''} : {_html.escape(', '.join(found) or 'peu d’éléments reconnus')}. "
                         "Vérifie chaque étape, complète, puis enregistre.")
        except importer.ImportError_ as exc:
            errors.append(f"CV : {exc}")
    if letter_upload is not None and getattr(letter_upload, "filename", ""):
        raw = await letter_upload.read()
        try:
            body = importer.parse_letter(importer.extract_text(letter_upload.filename, raw))
            draft = dict(draft)
            draft["lettre_base"] = body
            notes.append("<b>Lettre lue</b> : elle servira de modèle pour tes candidatures. Si ce n’est pas déjà fait, remplace le nom de l’entreprise par [Entreprise] et le poste par [Poste] pour qu’ils soient adaptés à chaque offre.")
        except importer.ImportError_ as exc:
            errors.append(f"Lettre : {exc}")
    return draft, " ".join(notes), " ".join(errors)


# Tableau « Candidatures » : colonnes, statuts qu'elles regroupent, et statut posé quand on y dépose une carte.
BOARD = [
    {"key": "preparer", "label": "À préparer", "statuts": ["Sélectionnée", "Candidature à préparer"], "drop": "Sélectionnée",
     "hint": "Offres retenues : l'agent prépare CV et lettre."},
    {"key": "relire", "label": "À relire", "statuts": ["En attente de validation"], "drop": None,
     "hint": "Dossiers prêts à relire puis valider."},
    {"key": "pretes", "label": "Prêtes à envoyer", "statuts": ["Prête à envoyer"], "drop": None,
     "hint": "Validées : envoie-les depuis « Revoir et envoyer »."},
    {"key": "envoyees", "label": "Envoyées", "statuts": ["Envoyée", "Accusé de réception", "Sans réponse"], "drop": "Envoyée",
     "hint": "En attente de réponse. Dépose ici une candidature faite à la main."},
    {"key": "entretiens", "label": "Entretiens", "statuts": ["Entretien"], "drop": "Entretien", "hint": "Bravo !"},
    {"key": "refus", "label": "Refus", "statuts": ["Refusée"], "drop": "Refusée", "hint": "Ça arrive à tout le monde."},
]

KEY_GROUPS = {
    "adzuna": {"label": "Adzuna", "keys": [("ADZUNA_APP_ID", "Application ID"), ("ADZUNA_APP_KEY", "Application Key")],
               "source": ("adzuna", "adzuna"), "url": "https://developer.adzuna.com/signup",
               "why": "Le plus gros volume d'offres (stages et alternances de tous les sites d'emploi). Gratuit : crée un compte développeur, "
                      "puis copie l'« Application ID » et l'« Application Key » de ton tableau de bord."},
    "ft": {"label": "France Travail", "keys": [("FT_CLIENT_ID", "Identifiant client"), ("FT_CLIENT_SECRET", "Clé secrète")],
           "source": ("france_travail", "france-travail"), "url": "https://francetravail.io",
           "why": "Offres publiées sur France Travail, surtout utiles pour l'alternance. Ton application doit être abonnée à l'API « Offres d'emploi »."},
    "gmail": {"label": "Gmail", "keys": [("GMAIL_ADRESSE", "Adresse Gmail"), ("GMAIL_MOT_DE_PASSE_APPLICATION", "Mot de passe d'application")],
              "source": ("alertes_email", "email"), "url": "https://myaccount.google.com/apppasswords",
              "why": "Lit tes alertes LinkedIn, Indeed, Welcome to the Jungle et JobTeaser, envoie le résumé du jour et crée les brouillons. "
                     "Utilise un mot de passe d'application (16 lettres), jamais ton vrai mot de passe : il faut la validation en deux étapes."},
}


def board_columns() -> list[dict]:
    with db.session() as s:
        rows = s.exec(select(Offer).where(Offer.status.in_([st for c in BOARD for st in c["statuts"]]))
                      .order_by(col(Offer.updated_at).desc())).all()
    cols = []
    for c in BOARD:
        items = [o for o in rows if o.status in c["statuts"]]
        cols.append({**c, "items": items})
    return cols


def _profile_pct() -> int:
    try:
        return pf.completeness(prof.load())[0]
    except prof.ProfileError:
        return 0


def setup_steps() -> list[dict]:
    """« Premiers pas » : ce qui reste à faire pour que l'outil trouve et envoie des candidatures."""
    cfg = sources.configured()
    n_boards = len([b for b in cfg.get("pages_carrieres") or [] if b.get("active", True) is not False])
    adz = bool(config.secret("ADZUNA_APP_ID") and config.secret("ADZUNA_APP_KEY") and (cfg.get("adzuna") or {}).get("active"))
    with db.session() as s:
        searched = s.exec(select(SourceRun)).first() is not None
        sent = s.exec(select(Offer).where(Offer.status.in_(list(APPLIED)))).first() is not None
    ia_ok = llm.Ollama().status()[0]
    return [
        {"done": _profile_pct() >= 80, "label": f"Compléter ton profil ({_profile_pct()} %)", "url": "/profil", "cta": "Compléter"},
        {"done": adz, "label": "Connecter Adzuna (gratuit) pour des milliers d'offres", "url": "/reglages#cles", "cta": "Connecter"},
        {"done": n_boards >= 10, "label": f"Suivre au moins 10 entreprises ({n_boards} pour l'instant)", "url": "/sources", "cta": "Choisir"},
        {"done": searched, "label": "Lancer ta première recherche", "url": None},
        {"done": sent, "label": "Envoyer ta première candidature", "url": "/express"},
        {"done": ia_ok, "label": "Installer l'IA locale (facultatif) : lettres et réponses sur mesure", "url": "/reglages#ia", "cta": "Comment", "optional": True},
    ]


# Groupes de statuts utilisés par les chiffres de l'accueil (un clic = les mêmes offres que le chiffre).
STATUS_GROUPS = {
    "preparees": {"label": "Toutes les candidatures préparées", "statuts": ["Candidature à préparer", "En attente de validation", "Prête à envoyer"]},
    "gardees": {"label": "Offres gardées", "statuts": ["Sélectionnée"]},
    "ecartees": {"label": "Offres écartées (« Pas pour moi »)", "statuts": ["Écartée"]},
    "envoyees": {"label": "Toutes les candidatures envoyées", "statuts": ["Envoyée", "Accusé de réception", "Entretien", "Refusée", "Sans réponse"]},
}

# Favori « Envoyer à l'agent » : lit la page ouverte dans TON navigateur (aucune collecte automatique du site),
# l'envoie dans un nouvel onglet de l'agent, où tu vérifies avant d'ajouter. Le séparateur ␞ isole les blocs JSON-LD.
BOOKMARKLET = (
    "javascript:(()=>{const d=document,f=d.createElement('form');f.method='post';f.target='_blank';"
    "f.action='__ORIGIN__/offres/recevoir';f.acceptCharset='utf-8';"
    "const ld=[...d.querySelectorAll('script[type=\"application/ld+json\"]')].map(s=>s.textContent).join('\\u241e');"
    "const sel=String(getSelection()).trim();const m=d.querySelector('main,article,[role=main]')||d.body;"
    "const v={url:location.href,title:d.title,ld:ld,text:(sel.length>80?sel:m.innerText).slice(0,30000)};"
    "for(const k in v){const i=d.createElement('input');i.type='hidden';i.name=k;i.value=v[k];f.appendChild(i)}"
    "d.body.appendChild(f);f.submit();f.remove()})()"
)

# Noms seulement : l'agent vérifie lui-même sur quelle plateforme chaque entreprise publie (rien n'est supposé).
COMPANY_SUGGESTIONS = [
    "Mistral AI", "Hugging Face", "Doctolib", "Qonto", "Alan", "Back Market", "Dataiku", "Datadog", "Criteo",
    "Contentsquare", "Mirakl", "BlaBlaCar", "Ledger", "PayFit", "Swile", "Pennylane", "Algolia", "Spendesk",
    "Owkin", "Shift Technology", "ManoMano", "Malt", "Aircall", "Botify", "Pigment", "Photoroom", "Agicap",
    "Lucca", "Ankorstore", "Vestiaire Collective", "Getaround", "Sorare", "Deezer", "Withings", "Theodo", "Artefact",
]


def render(request: Request, name: str, **ctx) -> HTMLResponse:
    ctx.setdefault("nav", name.split(".")[0])
    ctx["collecting"] = bool(_collect_state["running"] or pipeline.progress.get("running") or express.state.get("running"))
    return templates.TemplateResponse(request, name, ctx)


def back(url: str, msg: str | None = None, kind: str = "ok") -> RedirectResponse:
    if msg:
        sep = "&" if "?" in url else "?"
        from urllib.parse import quote
        url = f"{url}{sep}{kind}={quote(msg)}"
    return RedirectResponse(url, status_code=303)


def _mask(v: str | None) -> str:
    return "" if not v else ("•" * 6 + v[-4:] if len(v) > 6 else "•" * len(v))


def _count_status(status: str) -> int:
    with db.session() as s:
        return s.exec(select(func.count()).select_from(Offer).where(Offer.status == status)).one()


def stats() -> dict:
    with db.session() as s:
        rows = s.exec(select(Offer.category, Offer.status, Offer.expired)).all()
    by_status = Counter(r[1] for r in rows)
    by_cat = Counter(r[0] for r in rows if not r[2])
    answered = by_status["Accusé de réception"] + by_status["Entretien"] + by_status["Refusée"]
    return {
        "detected": len(rows),
        "relevant": by_cat["Très pertinente"] + by_cat["Pertinente"],
        "prepared": sum(by_status[x] for x in PREPARING),
        "sent": sum(by_status[x] for x in APPLIED),
        "answers": answered,
        "interviews": by_status["Entretien"],
        "refused": by_status["Refusée"],
        "waiting": by_status["Envoyée"] + by_status["Accusé de réception"],
        "by_cat": by_cat,
        "by_status": by_status,
    }


def _run_collect(only: str | None = None) -> None:
    if not _collect_lock.acquire(blocking=False):
        return
    _collect_state["running"] = True
    try:
        reports = pipeline.collect(only)
        _collect_state["last"] = reports
        try:
            if config.app_settings()["notifications"]["email"]:
                notify.digest(only_new=True)
        except notify.NotifyError:
            pass
    finally:
        _collect_state["running"] = False
        _collect_lock.release()


def register(app: FastAPI) -> None:
    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        try:
            if pf.is_example_or_empty(prof.load()):
                return RedirectResponse("/bienvenue", status_code=303)
        except prof.ProfileError:
            return RedirectResponse("/bienvenue", status_code=303)
        with db.session() as s:
            top = s.exec(
                select(Offer).where(Offer.category.in_(["Très pertinente", "Pertinente"]), Offer.expired == False,  # noqa: E712
                                    Offer.status.in_(["Nouvelle offre", "À analyser", "Sélectionnée"]))
                .order_by(col(Offer.score).desc(), col(Offer.first_seen).desc()).limit(8)
            ).all()
            runs = s.exec(select(SourceRun).order_by(col(SourceRun.started_at).desc()).limit(8)).all()
            todo = s.exec(select(Offer).where(Offer.status.in_(list(PREPARING))).order_by(col(Offer.updated_at).desc()).limit(6)).all()
        reminders = pipeline.stale_applications(int(config.app_settings()["notifications"]["relance_apres_jours"]))
        try:
            missing = prof.missing_answers(prof.load())
        except prof.ProfileError:
            missing = []
        with db.session() as s:
            new_24h = s.exec(select(func.count()).select_from(Offer).where(Offer.first_seen >= pipeline.now() - pipeline.timedelta(hours=24),
                                                                          Offer.category != "Incompatible")).one()
        try:
            prenom = prof.load()["identite"].get("prenom") or ""
        except prof.ProfileError:
            prenom = ""
        n_sources = len(sources.jobs())
        steps = setup_steps()
        n_relire = _count_status("En attente de validation")
        return render(request, "home.html", steps=steps, steps_left=[x for x in steps if not x["done"] and not x.get("optional")],
                      n_relire=n_relire, stats=stats(), top=top, runs=runs, todo=todo, reminders=reminders,
                      next_runs=scheduler.next_runs(), missing=missing, last=_collect_state["last"], prenom=prenom,
                      new_24h=new_24h, n_ready=len(batch.candidates(30)), lot=batch.state, n_sources=n_sources,
                      xstate=express.state, n_to_send=_count_status("Prête à envoyer"))

    @app.post("/collecter")
    def collect(source: str = Form("")):
        if _collect_state["running"]:
            return back("/", "Une recherche est déjà en cours.", "info")
        threading.Thread(target=_run_collect, args=(source or None,), daemon=True).start()
        return back("/", "Recherche lancée : la progression s'affiche en haut de la page.", "info")

    @app.get("/etat")
    def state():
        """Progression en direct (collecte et préparation en lot), interrogée par l'interface."""
        p = dict(pipeline.progress)
        return JSONResponse({"running": _collect_state["running"], "collecte": p,
                             "lot": {k: v for k, v in batch.state.items() if k != "stop"},
                             "express": {k: v for k, v in express.state.items() if k != "stop"},
                             "import": {k: companies.state[k] for k in ("running", "total", "done", "current")}})

    # ---------- Candidature express ----------
    @app.post("/express/preparer")
    def express_prepare(n: int = Form(10), score_min: int = Form(60), chercher: str = Form("")):
        if not express.start_prepare(max(1, min(n, 30)), max(0, min(score_min, 100)), search_first=bool(chercher)):
            return back("/", "Une candidature express est déjà en cours.", "info")
        return back("/", "Candidature express lancée : l'agent prépare les dossiers et lit les formulaires. "
                         "Tu pourras tout relire avant l'envoi.", "info")

    @app.get("/express", response_class=HTMLResponse)
    def express_review(request: Request):
        items = express.review()
        st = runner.settings()
        return render(request, "express.html", nav="home", items=items, st=st, sent_today=runner.sent_today(),
                      xstate=express.state, ia=llm.Ollama().status())

    @app.post("/express/envoyer")
    async def express_send(request: Request):
        form = await request.form()
        oids = [int(x) for x in form.getlist("offre") if str(x).isdigit()]
        edited: dict[int, dict[str, str]] = {}
        for k, v in form.items():
            if k.startswith("rep-"):
                _, oid, idx = k.split("-", 2)
                label = form.get(f"lab-{oid}-{idx}")
                if label and str(v).strip():
                    edited.setdefault(int(oid), {})[str(label)] = str(v).strip()
        if not oids:
            return back("/express", "Coche au moins une candidature.", "err")
        n = express.start_send(oids, edited, accept_consent=form.get("consentement") == "on")
        if not n:
            msg = ("Envoi déjà en cours." if express.state["running"] else
                   f"Plafond du jour atteint ({runner.settings()['max_envois_par_jour']} envois) : réglable dans config/application.yaml.")
            return back("/express", msg, "info")
        return back("/express", f"Envoi de {n} candidature(s) lancé, une à la fois. Les résultats s'affichent ici.", "info")

    @app.post("/express/arreter")
    def express_stop():
        express.stop()
        return back("/express", "Arrêt demandé : l'agent finit la candidature en cours puis s'arrête.", "info")

    @app.post("/preparer-lot")
    def batch_prepare(n: int = Form(5), score_min: int = Form(0)):
        k = batch.start(max(1, min(n, 30)), score_min)
        if not k:
            msg = "Une préparation est déjà en cours." if batch.state["running"] else "Aucune offre pertinente sans dossier pour l'instant."
            return back("/", msg, "info")
        return back("/", f"Préparation de {k} dossier(s) lancée. Tu peux continuer à naviguer : rien ne sera envoyé sans toi.", "info")

    @app.post("/preparer-lot/arreter")
    def batch_stop():
        batch.stop()
        return back("/", "La préparation s'arrêtera après le dossier en cours.", "info")

    # ---------- Offres ----------
    @app.get("/offres", response_class=HTMLResponse)
    def offers(request: Request, cat: str = "", statut: str = "", q: str = "", source: str = "", tri: str = "score", tout: int = 0):
        with db.session() as s:
            query = select(Offer)
            # Un statut précis (ou un groupe : préparées, envoyées) montre toutes les offres concernées,
            # même devenues incompatibles ou expirées depuis : ce sont tes candidatures.
            group = STATUS_GROUPS.get(statut)
            if cat:
                query = query.where(Offer.category == cat)
            elif not tout and not statut:
                query = query.where(Offer.category != "Incompatible")
            if group:
                query = query.where(Offer.status.in_(group["statuts"]))
            elif statut:
                query = query.where(Offer.status == statut)
            else:
                query = query.where(Offer.status != "Écartée")
            if not statut and not tout:
                query = query.where(Offer.expired == False)  # noqa: E712
            if source:
                query = query.where(col(Offer.sources).contains(source))
            if q:
                like = f"%{q}%"
                query = query.where(col(Offer.title).ilike(like) | col(Offer.company).ilike(like) | col(Offer.location).ilike(like))
            order = {"score": col(Offer.score).desc(), "date": col(Offer.first_seen).desc(), "maj": col(Offer.updated_at).desc()}.get(tri, col(Offer.score).desc())
            rows = s.exec(query.order_by(order).limit(500)).all()
            n_incompatible = s.exec(select(func.count()).select_from(Offer).where(Offer.category == "Incompatible")).one()
            src = sorted({r for x in s.exec(select(Offer.sources)).all() for r in json.loads(x or "[]")})
        return render(request, "offers.html", rows=rows, groups=STATUS_GROUPS, f={"cat": cat, "statut": statut, "q": q, "source": source, "tri": tri, "tout": tout},
                      n_incompatible=n_incompatible, all_sources=src)

    def new_offer_page(request: Request, draft: dict | None = None, message: str = "", kind: str = "info") -> HTMLResponse:
        origin = f"{request.url.scheme}://{request.url.netloc}"
        return render(request, "offer_new.html", nav="offers", d=draft or {}, message=message, kind=kind,
                      bookmarklet=BOOKMARKLET.replace("__ORIGIN__", origin))

    @app.get("/offres/nouvelle", response_class=HTMLResponse)
    def new_offer_form(request: Request, url: str = "", title: str = ""):
        return new_offer_page(request, {"url": url, "title": title})

    @app.post("/offres/nouvelle")
    def new_offer(title: str = Form(...), company: str = Form(""), location: str = Form(""), url: str = Form(""), description: str = Form("")):
        oid = pipeline.add_manual(title.strip(), company.strip() or None, location.strip() or None, url.strip() or None, description)
        return back(f"/offres/{oid}", "Offre ajoutée et notée.")

    @app.post("/offres/depuis-lien", response_class=HTMLResponse)
    def new_offer_from_link(request: Request, url: str = Form(...)):
        res = link.from_url(Http(delay=0, retries=1), url)
        if res.offer:
            oid, is_new = pipeline.add_raw(res.offer, "ajout par lien")
            return back(f"/offres/{oid}", "Offre lue et notée." if is_new else "Cette offre était déjà connue : la voici, mise à jour.")
        return new_offer_page(request, res.draft, res.message, "err" if not res.draft.get("description") else "info")

    @app.post("/offres/recevoir", response_class=HTMLResponse)
    async def receive_offer(request: Request):
        """Reçoit la page envoyée par le favori. N'enregistre rien : affiche le formulaire pré-rempli à confirmer."""
        form = await request.form()
        url = str(form.get("url") or "")[:2000]
        jp = None
        for chunk in str(form.get("ld") or "")[:400_000].split("\u241e"):
            jp = link.posting_in_json(chunk) if chunk.strip() else None
            if jp:
                break
        if jp:
            raw = link.from_posting(jp, url)
            draft = {"title": raw.title, "company": raw.company or "", "location": raw.location or "", "url": url, "description": raw.description}
            msg = "Offre lue depuis ton navigateur. Vérifie, puis ajoute-la."
        else:
            text = str(form.get("text") or "")[:30000]
            draft = {"title": str(form.get("title") or "")[:200], "url": url, "description": text.strip()}
            msg = ("Page reçue. Garde seulement le texte de l'annonce dans la description (astuce : sélectionne l'annonce avant "
                   "de cliquer sur le favori), complète l'entreprise et le lieu, puis ajoute.")
        return new_offer_page(request, draft, msg)

    @app.get("/offres/{oid}", response_class=HTMLResponse)
    def offer_detail(request: Request, oid: int):
        with db.session() as s:
            o = s.get(Offer, oid)
            if not o:
                raise HTTPException(404, "Offre introuvable")
            history = s.exec(select(StatusEvent).where(StatusEvent.offer_id == oid).order_by(col(StatusEvent.at))).all()
            same_company = []
            if o.company:
                same_company = s.exec(select(Offer).where(Offer.company == o.company, Offer.id != oid, Offer.status.in_(list(APPLIED)))).all()
            docs = {d.kind: d for d in s.exec(select(Document).where(Document.offer_id == oid))}
        details = json.loads(o.score_details or "{}")
        extracted = json.loads(o.extracted or "{}")
        doc_flags = {k: json.loads(d.flags or "[]") for k, d in docs.items()}
        cv_info = json.loads(docs["cv"].content) if "cv" in docs else None
        errors = sum(1 for fl in doc_flags.values() for f in fl if f["level"] == "erreur")
        send = None
        if docs and o.status in ("Prête à envoyer", "Envoyée"):
            run = runner.last_run(oid)
            tgt = filler.target(o.url, o.apply_url, o.source)
            plan = json.loads(run.fields) if run else []
            send = {
                "target": tgt, "run": run, "plan": plan,
                "missing": [f for f in plan if f["status"] == "manquant"],
                "counts": Counter(f["status"] for f in plan),
                "sheet": runner.manual_sheet(oid) if o.status == "Prête à envoyer" else None,
                "email_to": email_draft.recruiter_email(o.description or ""),
                "gmail": bool(config.secret("GMAIL_ADRESSE") and config.secret("GMAIL_MOT_DE_PASSE_APPLICATION")),
                "live": bool(run and run.state in ("en cours", "à toi d'envoyer", "connexion")),
                "review": express.review_item(oid) if o.status == "Prête à envoyer" else None,
            }
        step = 4 if o.status in APPLIED else 3 if o.status == "Prête à envoyer" else 2 if docs else 1
        with db.session() as s:  # offre précédente / suivante, dans l'ordre de la liste (meilleur score d'abord)
            ids = [r for r in s.exec(select(Offer.id).where(Offer.category != "Incompatible", Offer.expired == False,  # noqa: E712
                                                           Offer.status.not_in(list(APPLIED) + ["Écartée"]))
                                     .order_by(col(Offer.score).desc(), col(Offer.first_seen).desc()).limit(500))]
            nav_ids = {}
            if oid in ids:
                i = ids.index(oid)
                for key, j in (("prev", i - 1), ("next", i + 1)):
                    if 0 <= j < len(ids):
                        x = s.get(Offer, ids[j])
                        nav_ids[key] = {"id": x.id, "title": x.title, "company": x.company}
        return render(request, "offer.html", nav="offers", o=o, d=details, ex=extracted, history=history, step=step, onav=nav_ids,
                      sources=json.loads(o.sources or "[]"), same_company=same_company, already=o.status in APPLIED,
                      docs=docs, doc_flags=doc_flags, cv_info=cv_info, doc_errors=errors, ia=llm.Ollama().status() if not docs else None,
                      send=send)

    @app.post("/offres/{oid}/envoyer")
    def offer_send_now(oid: int, consentement: str = Form("")):
        """Envoi de cette seule candidature : automatique si le formulaire est simple, sinon fenêtre pré-remplie."""
        if express.state["running"]:
            return back(f"/offres/{oid}#envoi", "Un envoi est déjà en cours : attends qu'il se termine.", "info")
        n = express.start_send([oid], {}, accept_consent=bool(consentement), pause_s=0)
        if not n:
            return back(f"/offres/{oid}#envoi", f"Plafond du jour atteint ({runner.settings()['max_envois_par_jour']} envois) : réglable dans Réglages.", "info")
        return back(f"/offres/{oid}#envoi", "Envoi lancé : le résultat s'affiche ici dans un instant.", "info")

    @app.post("/offres/{oid}/formulaire/analyser")
    def form_analyse(oid: int):
        try:
            run_id = runner.analyse(oid)
        except runner.ApplyError as exc:
            return back(f"/offres/{oid}#envoi", str(exc), "err")
        with db.session() as s:
            run = s.get(ApplicationRun, run_id)
        kind = "err" if run.state in ("erreur", "bloquée") else "info"
        return back(f"/offres/{oid}#envoi", f"Analyse : {run.state}. {run.message}", kind)

    @app.post("/offres/{oid}/formulaire/remplir")
    def form_fill(oid: int):
        try:
            runner.start_fill(oid)
        except runner.ApplyError as exc:
            return back(f"/offres/{oid}#envoi", str(exc), "err")
        return back(f"/offres/{oid}#envoi", "Une fenêtre s'ouvre et se remplit. Vérifie, complète, puis clique toi-même sur le bouton d'envoi.", "info")

    @app.get("/offres/{oid}/formulaire/etat")
    def form_state(oid: int):
        run = runner.last_run(oid)
        return JSONResponse({"state": run.state if run else None, "id": run.id if run else None})

    @app.post("/offres/{oid}/reponses")
    async def form_answers(oid: int, request: Request):
        form = await request.form()
        pairs = [(str(form.get(f"q{i}", "")), str(form.get(f"a{i}", ""))) for i in range(50) if form.get(f"q{i}")]
        n = runner.save_answers(pairs)
        return back(f"/offres/{oid}#envoi", f"{n} réponse(s) enregistrée(s) : elles serviront aussi pour les prochains formulaires.")

    @app.post("/offres/{oid}/brouillon")
    def gmail_draft(oid: int, to: str = Form(...)):
        try:
            folder = email_draft.create(oid, to)
        except email_draft.DraftError as exc:
            return back(f"/offres/{oid}#envoi", str(exc), "err")
        return back(f"/offres/{oid}#envoi", f"Brouillon créé dans « {folder} » avec le CV et la lettre. Relis-le et envoie-le depuis Gmail, puis passe le statut à « Envoyée ».")

    @app.post("/offres/{oid}/preparer")
    def offer_prepare(oid: int):
        try:
            res = package.prepare(oid)
        except package.PrepError as exc:
            return back(f"/offres/{oid}", str(exc), "err")
        except Exception as exc:  # noqa: BLE001
            return back(f"/offres/{oid}", f"Préparation impossible : {type(exc).__name__}: {exc}", "err")
        n_err = sum(1 for f in res.flags if f["level"] == "erreur")
        msg = f"Dossier préparé ({res.generator}). " + (f"{n_err} point(s) à corriger avant validation." if n_err else "Relis-le puis valide.")
        return back(f"/offres/{oid}#candidature", msg, "info" if n_err else "ok")

    @app.post("/offres/{oid}/valider")
    def offer_validate(oid: int):
        try:
            package.validate(oid)
        except package.PrepError as exc:
            return back(f"/offres/{oid}#candidature", str(exc), "err")
        return back(f"/offres/{oid}#candidature", "Dossier validé : statut « Prête à envoyer ». Envoie-le toi-même, puis passe le statut à « Envoyée ».")

    @app.post("/documents/{doc_id}")
    def document_save(doc_id: int, text: str = Form(...)):
        try:
            flags = package.update_text(doc_id, text)
        except package.PrepError as exc:
            return back("/offres", str(exc), "err")
        with db.session() as s:
            oid = s.get(Document, doc_id).offer_id
        n_err = sum(1 for f in flags if f["level"] == "erreur")
        return back(f"/offres/{oid}#candidature", "Texte enregistré et revérifié." + (f" {n_err} erreur(s) restante(s)." if n_err else ""), "info" if n_err else "ok")

    @app.get("/documents/{doc_id}/{fmt}")
    def document_file(doc_id: int, fmt: str):
        with db.session() as s:
            d = s.get(Document, doc_id)
        path = None if not d else Path(d.pdf_path if fmt == "pdf" else d.tex_path if fmt == "tex" else "")
        root = (config.DATA_DIR / "candidatures").resolve()
        if not path or not path.exists() or root not in path.resolve().parents:
            raise HTTPException(404, "Fichier introuvable")
        return FileResponse(path, filename=path.name, media_type="application/pdf" if fmt == "pdf" else "application/x-tex")

    @app.post("/offres/{oid}/statut")
    def offer_status(oid: int, status: str = Form(...), note: str = Form("")):
        with db.session() as s:
            o = s.get(Offer, oid)
            if not o:
                raise HTTPException(404)
            if status == "Envoyée" and o.status in APPLIED:
                return back(f"/offres/{oid}", "Une candidature a déjà été envoyée pour cette offre.", "err")
            db.set_status(s, o, status, note)
            db.log(s, "statut", f"offre {oid} : {status}")
            s.commit()
        return back(f"/offres/{oid}", f"Statut : {status}")

    @app.post("/offres/{oid}/tri")
    async def offer_triage(request: Request, oid: int, action: str = Form(...)):
        """Garder / Pas pour moi / Annuler, depuis la liste (sans rechargement) ou la fiche."""
        with db.session() as s:
            o = s.get(Offer, oid)
            if not o:
                raise HTTPException(404)
            if o.status in APPLIED:
                msg, ok = "Candidature déjà envoyée : le statut se change depuis le suivi.", False
            elif action == "garder":
                db.set_status(s, o, "Sélectionnée", "gardée depuis la liste")
                msg, ok = "Offre gardée. Elle passera en priorité à la prochaine préparation.", True
            elif action == "ecarter":
                db.set_status(s, o, "Écartée", "pas pour moi")
                msg, ok = "Offre écartée. Tu la retrouves dans « Plus de filtres » si besoin.", True
            elif action == "annuler":
                last = s.exec(select(StatusEvent).where(StatusEvent.offer_id == oid).order_by(col(StatusEvent.id).desc())).first()
                prev = last.from_status if last and last.from_status and last.from_status in STATUSES else "À analyser"
                db.set_status(s, o, prev, "annulé")
                msg, ok = "C'est annulé.", True
            else:
                raise HTTPException(400)
            status = o.status
            s.commit()
        if "application/json" in request.headers.get("accept", ""):
            return JSONResponse({"ok": ok, "status": status, "message": msg})
        return back(request.headers.get("referer") and urlparse(request.headers["referer"]).path or f"/offres/{oid}", msg, "ok" if ok else "info")

    @app.post("/offres/{oid}/lien-candidature")
    def offer_apply_url(oid: int, url: str = Form(...), retour: str = Form("")):
        url = url.strip()
        if not re.match(r"https?://", url):
            return back(retour or f"/offres/{oid}#envoi", "Colle une adresse complète (https://…).", "err")
        with db.session() as s:
            o = s.get(Offer, oid)
            if not o:
                raise HTTPException(404, "Offre introuvable")
            o.apply_url = url
            offer_url, source = o.url, o.source  # lus avant le commit : l'objet n'est plus utilisable après
            s.add(o)
            db.log(s, "lien de candidature", f"offre {oid}")
            s.commit()
        tgt = filler.target(offer_url, url, source)
        msg = (f"Lien enregistré, mais : {tgt.blocked}." if tgt.blocked else
               "Lien enregistré. Clique sur « Analyser le formulaire » pour que l'agent le lise.")
        return back(retour or f"/offres/{oid}#envoi", msg, "info" if tgt.blocked else "ok")

    @app.post("/offres/{oid}/notes")
    def offer_notes(oid: int, notes: str = Form("")):
        with db.session() as s:
            o = s.get(Offer, oid)
            if not o:
                raise HTTPException(404)
            o.notes = notes[:5000]
            s.add(o)
            s.commit()
        return back(f"/offres/{oid}", "Notes enregistrées.")

    @app.post("/offres/{oid}/description")
    def offer_description(oid: int, description: str = Form(...)):
        with db.session() as s:
            o = s.get(Offer, oid)
            if not o:
                raise HTTPException(404)
            o.description = description.strip()
            o.score_version = None
            s.add(o)
            db.log(s, "description ajoutée", f"offre {oid}")
            s.commit()
        pipeline.score_all()
        return back(f"/offres/{oid}", "Description enregistrée, offre renotée.")

    # ---------- Profil ----------
    @app.get("/profil", response_class=HTMLResponse)
    def profile_page(request: Request):
        try:
            data = prof.load()
        except prof.ProfileError as exc:
            return profile_form_page(request, pf.blank_profile(), onboarding=False, error=str(exc))
        if pf.is_example_or_empty(data):
            return RedirectResponse("/bienvenue", status_code=303)
        return profile_form_page(request, data, onboarding=False)

    @app.get("/bienvenue", response_class=HTMLResponse)
    def welcome(request: Request):
        try:
            data = prof.load()
        except prof.ProfileError:
            data = None
        start = pf.blank_profile() if pf.is_example_or_empty(data) else data
        return profile_form_page(request, start, onboarding=True)

    @app.post("/bienvenue/importer", response_class=HTMLResponse)
    async def welcome_import(request: Request):
        form = await request.form()
        try:
            data = prof.load()
        except prof.ProfileError:
            data = None
        base = pf.blank_profile() if pf.is_example_or_empty(data) else data
        draft, notes, error = await import_files(base, form.get("cv"), form.get("lettre"), replace_lists=pf.is_example_or_empty(data))
        return profile_form_page(request, draft, onboarding=True, notice=notes, error=error)

    @app.post("/profil/importer", response_class=HTMLResponse)
    async def profile_import(request: Request):
        """Rubrique « Mes documents » : on importe, et le profil est mis à jour aussitôt (copie de sauvegarde gardée)."""
        form = await request.form()
        data = prof.load()
        cv_up, letter_up = form.get("cv"), form.get("lettre")
        if not any(getattr(u, "filename", "") for u in (cv_up, letter_up)):
            if "utiliser_original" in form or form.get("action") == "options":
                data.setdefault("cv", {})["utiliser_original"] = form.get("utiliser_original") == "on"
                config.write_yaml(config.PROFILE_FILE, data, PROFILE_HEADER)
                return back("/profil#documents", "Préférence enregistrée.")
            return back("/profil#documents", "Choisis un fichier à importer.", "err")
        draft, notes, error = await import_files(data, cv_up, letter_up, replace_lists=form.get("mode") == "remplacer")
        if getattr(cv_up, "filename", ""):
            draft.setdefault("cv", {})["utiliser_original"] = form.get("utiliser_original") == "on"
        if error and not notes:
            return profile_form_page(request, data, onboarding=False, error=error)
        try:
            prof.validate(draft)
        except prof.ProfileError as exc:
            return profile_form_page(request, draft, onboarding=False, notice=notes, error=f"Import lu mais non enregistré : {exc}")
        config.write_yaml(config.PROFILE_FILE, draft, PROFILE_HEADER)
        with db.session() as s:
            db.log(s, "profil importé", ", ".join(u.filename for u in (cv_up, letter_up) if getattr(u, "filename", "")))
            s.commit()
        pipeline.score_all()
        saved = notes.replace("Vérifie chaque étape, complète, puis enregistre.", "").strip()
        msg = (f"{saved} <b>Profil mis à jour.</b> Jette un œil aux rubriques ci-dessous si tu veux corriger quelque chose "
               "(l'ancienne version est gardée dans data/sauvegardes).")
        return profile_form_page(request, prof.load(), onboarding=False, notice=msg, error=error)

    @app.post("/profil/formulaire", response_class=HTMLResponse)
    async def profile_form_save(request: Request):
        form = await request.form()
        onboarding = form.get("mode") == "onboarding"
        try:
            current = prof.load()
        except prof.ProfileError:
            current = None
        base = pf.blank_profile() if (current is None or (onboarding and pf.is_example_or_empty(current))) else current
        data = pf.from_form(form, base)
        try:
            prof.validate(data)
            if not (data["identite"].get("prenom") and data["identite"].get("nom") and data["identite"].get("email")):
                raise prof.ProfileError("Prénom, nom et e-mail sont obligatoires.")
        except prof.ProfileError as exc:
            return profile_form_page(request, data, onboarding=onboarding, error=str(exc))
        config.write_yaml(config.PROFILE_FILE, data, PROFILE_HEADER)
        if onboarding:
            crit = pf.criteria_from_form(form, config.read_yaml(config.CRITERIA_FILE))
            config.write_yaml(config.CRITERIA_FILE, crit, config.header_of(config.CRITERIA_FILE))
        with db.session() as s:
            db.log(s, "profil créé" if onboarding else "profil modifié", "depuis le formulaire")
            s.commit()
        n = pipeline.score_all()
        if onboarding:
            return back("/", f"Bienvenue {data['identite']['prenom']} ! Ton profil est prêt. Lance une recherche pour découvrir tes offres.")
        return back("/profil", f"Profil enregistré. {n} offre(s) renotée(s).")

    @app.post("/profil")
    def profile_save(text: str = Form(...)):
        try:
            prof.parse_text(text)
        except prof.ProfileError as exc:
            return back("/profil", str(exc), "err")
        config.write_text_with_backup(config.PROFILE_FILE, text)
        with db.session() as s:
            db.log(s, "profil modifié")
            s.commit()
        n = pipeline.score_all()
        return back("/profil", f"Profil enregistré. {n} offre(s) renotée(s).")

    # ---------- Critères ----------
    @app.get("/criteres", response_class=HTMLResponse)
    def criteria_page(request: Request):
        c = config.read_yaml(config.CRITERIA_FILE)
        presets = json.dumps({k: d.get("intitules") for k, d in pf.DOMAINS.items()}, ensure_ascii=False).replace("</", "<\\/")
        return render(request, "criteria.html", nav="criteria", c=c, f=pf.to_form(pf.blank_profile(), c),
                      app_cfg=config.app_settings(), domain_presets=presets)

    @app.post("/criteres")
    async def criteria_save(request: Request):
        form = await request.form()
        c = config.read_yaml(config.CRITERIA_FILE)

        def lines(name: str) -> list[str]:
            return [x.strip() for x in str(form.get(name, "")).splitlines() if x.strip()]

        c = pf.criteria_from_form(form, c)  # contrat, domaine, durée, dates, zone, télétravail, intitulés
        try:
            if int(c["duree_min_mois"]) > int(c["duree_max_mois"]):
                raise ValueError("la durée minimale dépasse la durée maximale")
            if str(c.get("debut_au_plus_tot", "")) > str(c.get("debut_au_plus_tard", "~")):
                raise ValueError("la date « au plus tôt » est après la date « au plus tard »")
            g = str(form.get("gratification_min_euros", "")).strip()
            c["gratification_min_euros"] = int(g) if g else None
        except (KeyError, ValueError) as exc:
            return back("/criteres", f"À corriger : {exc}.", "err")
        if "termes_exclus_titre" in form:
            exclus = lines("termes_exclus_titre")
            if c.get("contrat") in ("alternance",) or isinstance(c.get("contrat"), list):  # garder l'alternance si on la cherche
                exclus = [t for t in exclus if t.lower() not in ("alternance", "alternant", "apprentissage", "apprenti")]
            c["termes_exclus_titre"] = exclus
        prefs = c.setdefault("preferences", {})
        if "entreprises_prioritaires" in form:
            prefs["entreprises_prioritaires"] = lines("entreprises_prioritaires")
            prefs["entreprises_exclues"] = lines("entreprises_exclues")
        config.write_yaml(config.CRITERIA_FILE, c, config.header_of(config.CRITERIA_FILE))

        app_cfg = config.read_yaml(config.APP_FILE)
        plan = app_cfg.setdefault("planification", {})
        try:
            plan["active"] = form.get("plan_active") == "on"
            plan["frequence_heures"] = max(1, int(form.get("frequence_heures", 4)))
            plan["heure_debut"] = int(form.get("heure_debut", 8))
            plan["heure_fin"] = int(form.get("heure_fin", 20))
            plan["resume_quotidien"] = str(form.get("resume_quotidien", "08:30"))
        except ValueError:
            return back("/criteres", "Recherches automatiques : heures invalides.", "err")
        app_cfg.setdefault("notifications", {})["email"] = form.get("notif_email") == "on"
        config.write_yaml(config.APP_FILE, app_cfg)
        n = pipeline.score_all()
        with db.session() as s:
            db.log(s, "critères modifiés", f"{n} offre(s) renotée(s)")
            s.commit()
        return back("/criteres", f"Enregistré : {n} offre(s) renotée(s). Le rythme des recherches automatiques s'applique au prochain démarrage de l'agent.")

    # ---------- Sources ----------
    @app.get("/sources", response_class=HTMLResponse)
    def sources_page(request: Request):
        cfg = sources.configured()
        with db.session() as s:
            runs = s.exec(select(SourceRun).order_by(col(SourceRun.started_at).desc()).limit(40)).all()
        last_by_ref: dict[str, SourceRun] = {}
        for r in runs:
            last_by_ref.setdefault(r.source, r)
        return sources_render(request, cfg, last_by_ref)

    def sources_render(request: Request, cfg: dict, last_by_ref: dict | None = None, found: list | None = None,
                       searched: list | None = None) -> HTMLResponse:
        if last_by_ref is None:
            last_by_ref = {}
            with db.session() as s:
                for r in s.exec(select(SourceRun).order_by(col(SourceRun.started_at).desc()).limit(60)).all():
                    last_by_ref.setdefault(r.source, r)
        secrets = {k: bool(config.secret(k)) for k in ("ADZUNA_APP_ID", "ADZUNA_APP_KEY", "FT_CLIENT_ID", "FT_CLIENT_SECRET", "GMAIL_ADRESSE", "GMAIL_MOT_DE_PASSE_APPLICATION")}
        followed = {f"{b['plateforme']}:{b['id']}" for b in cfg.get("pages_carrieres") or []}
        followed_names = {fold(str(b.get("entreprise") or b["id"])) for b in cfg.get("pages_carrieres") or []}
        suggestions = [n for n in COMPANY_SUGGESTIONS if fold(n) not in followed_names]
        return render(request, "sources.html", cfg=cfg, last=last_by_ref, secrets=secrets, ia=llm.Ollama().status(),
                      ia_cfg=llm.settings(), found=found, searched=searched or [], followed=followed, suggestions=suggestions,
                      platforms=ats.PLATFORM_LABELS, auto_q=aggregators.auto_queries(),
                      sess=browser_session.summary(), sess_open=browser_session.is_open(), imp=companies.state)

    # ---------- Réglages ----------
    @app.get("/reglages", response_class=HTMLResponse)
    def settings_page(request: Request):
        cfg = sources.configured()
        groups = []
        for key, g in KEY_GROUPS.items():
            present = all(config.secret(k) for k, _ in g["keys"])
            block, ref = g["source"]
            groups.append({**g, "key": key, "present": present, "active": bool((cfg.get(block) or {}).get("active")), "ref": ref,
                           "masked": {k: _mask(config.secret(k)) for k, _ in g["keys"]}})
        return render(request, "settings.html", nav="settings", groups=groups, ia=llm.Ollama().status(), ia_cfg=llm.settings(),
                      app_cfg=config.app_settings(), st=runner.settings(), sess=browser_session.summary())

    @app.post("/reglages/cles")
    async def settings_keys(request: Request):
        form = await request.form()
        g = KEY_GROUPS.get(str(form.get("groupe")))
        if not g:
            raise HTTPException(400)
        changed = 0
        for k, _ in g["keys"]:
            v = str(form.get(k) or "").strip()
            if v and not v.startswith("•"):
                config.set_secret(k, v)
                changed += 1
        if not all(config.secret(k) for k, _ in g["keys"]):
            return back("/reglages#cles", f"{g['label']} : remplis les deux champs.", "err")
        block, ref = g["source"]
        cfg = sources.configured()
        cfg.setdefault(block, {})["active"] = True  # brancher = activer
        config.write_yaml(config.SOURCES_FILE, cfg, config.header_of(config.SOURCES_FILE))
        if ref == "france-travail":
            aggregators._FT_TOKEN.clear()
        job = next((j for j in sources.jobs() if j.ref == ref), None)
        try:
            n = len(job.run(Http(retries=0))) if job else 0
            return back("/reglages#cles", f"{g['label']} connecté et activé : {n} offre(s) trouvée(s) au test. Elles arriveront à la prochaine recherche.")
        except SourceError as exc:
            return back("/reglages#cles", f"{g['label']} : clés enregistrées, mais le test échoue : {exc}", "err")
        except Exception as exc:  # noqa: BLE001
            return back("/reglages#cles", f"{g['label']} : clés enregistrées, test impossible ({type(exc).__name__}).", "err")

    @app.post("/reglages/envoi")
    def settings_sending(max_per_day: int = Form(20, alias="max"), pause: int = Form(45), ia: str = Form("")):
        cfg = config.read_yaml(config.APP_FILE)
        c = cfg.setdefault("candidature", {})
        c["max_envois_par_jour"] = min(200, max(1, max_per_day))
        c["pause_entre_envois_secondes"] = min(600, max(10, pause))
        c["reponses_ia"] = bool(ia)
        config.write_yaml(config.APP_FILE, cfg, config.header_of(config.APP_FILE))
        return back("/reglages#envoi", "Réglages d'envoi enregistrés.")

    # ---------- Candidatures (tableau) ----------
    @app.get("/candidatures", response_class=HTMLResponse)
    def board_page(request: Request):
        return render(request, "board.html", nav="board", cols=board_columns())

    @app.post("/candidatures/deplacer")
    def board_move(oid: int = Form(...), colonne: str = Form(...)):
        col_ = next((c for c in BOARD if c["key"] == colonne), None)
        if not col_ or not col_["drop"]:
            return back("/candidatures", "Cette colonne se remplit toute seule (préparation, validation).", "info")
        with db.session() as s:
            o = s.get(Offer, oid)
            if not o:
                raise HTTPException(404)
            if o.status not in col_["statuts"]:
                note = "déplacée dans le tableau" + (" (candidature faite à la main)" if col_["drop"] == "Envoyée" else "")
                db.set_status(s, o, col_["drop"], note)
                db.log(s, "statut", f"offre {oid} : {col_['drop']}")
                s.commit()
        return back("/candidatures", None)

    @app.post("/sources/importer")
    def sources_import(liste: str = Form(...), suivre: str = Form("")):
        n = companies.start(liste, auto_follow=bool(suivre))
        if not n:
            msg = "Un import est déjà en cours." if companies.state["running"] else "Aucune entreprise reconnue dans le texte."
            return back("/sources", msg, "info")
        return back("/sources#import", f"Import de {n} entreprise(s) lancé : l'agent cherche leurs pages carrières "
                                       "(quelques minutes). Les résultats s'affichent ici.", "info")

    @app.post("/sources/surveiller/retirer")
    def sources_unwatch(nom: str = Form(...)):
        cfg = sources.configured()
        cfg["a_surveiller"] = [w for w in cfg.get("a_surveiller") or [] if w.get("entreprise") != nom]
        config.write_yaml(config.SOURCES_FILE, cfg, config.header_of(config.SOURCES_FILE))
        return back("/sources#surveiller", f"{nom} retirée de la liste.")

    @app.post("/navigateur/ouvrir")
    def open_agent_browser(url: str = Form("")):
        url = url.strip()
        if url and not re.match(r"https?://", url):
            return back("/sources#connexions", "Colle une adresse complète (https://…).", "err")
        if not browser_session.open_for_login(url or None):
            return back("/sources#connexions", "Le navigateur de l'agent est déjà ouvert sur ton ordinateur.", "info")
        return back("/sources#connexions", "Le navigateur de l'agent s'ouvre sur ton ordinateur. Connecte-toi à tes espaces candidats, "
                                            "puis ferme la fenêtre : tes connexions sont gardées.")

    @app.post("/sources/chercher", response_class=HTMLResponse)
    def sources_search(request: Request, noms: str = Form(...)):
        names = [n.strip() for n in re.split(r"[\n,;]", noms) if n.strip()][:25]
        http = Http(delay=0.3, retries=0)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda n: (n, ats.discover(http, n)), names))
        found = [{"nom": n, "pages": pages} for n, pages in results]
        return sources_render(request, sources.configured(), found=found, searched=names)

    @app.post("/sources/suivre")
    async def sources_follow(request: Request):
        form = await request.form()
        picks = form.getlist("page")
        cfg = sources.configured()
        boards = cfg.setdefault("pages_carrieres", [])
        known = {f"{b['plateforme']}:{b['id']}" for b in boards}
        added = []
        for pick in picks:
            platform, _, rest = pick.partition("|")
            board, _, company = rest.partition("|")
            if platform in ats.FETCHERS and board and f"{platform}:{board}" not in known:
                boards.append({"plateforme": platform, "id": board, "entreprise": company or board})
                known.add(f"{platform}:{board}")
                added.append(company or board)
        if not added:
            return back("/sources", "Rien de nouveau à suivre.", "info")
        config.write_yaml(config.SOURCES_FILE, cfg, config.header_of(config.SOURCES_FILE))
        with db.session() as s:
            db.log(s, "sources ajoutées", ", ".join(added))
            s.commit()
        return back("/sources", f"{len(added)} entreprise(s) suivie(s) : {', '.join(added)}. Elles seront interrogées à la prochaine recherche.")

    @app.post("/sources/ajouter")
    def sources_add(url: str = Form(...), company: str = Form("")):
        found = ats.detect(url.strip())
        if not found:
            return back("/sources", "Plateforme non reconnue. Colle l'adresse d'une page carrière (Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Recruitee, Personio), "
                        "ou utilise « Trouver par le nom ».", "err")
        platform, board = found
        cfg = sources.configured()
        boards = cfg.setdefault("pages_carrieres", [])
        if any(b["plateforme"] == platform and str(b["id"]) == board for b in boards):
            return back("/sources", f"{board} ({platform}) est déjà suivie.", "info")
        boards.append({"plateforme": platform, "id": board, "entreprise": company.strip() or board})
        config.write_yaml(config.SOURCES_FILE, cfg, config.header_of(config.SOURCES_FILE))
        with db.session() as s:
            db.log(s, "source ajoutée", f"{platform}:{board}")
            s.commit()
        return back("/sources", f"Ajouté : {company or board} ({platform}). Clique sur « Tester » pour vérifier.")

    @app.post("/sources/basculer")
    def sources_toggle(ref: str = Form(...)):
        cfg = sources.configured()
        key = {"adzuna": "adzuna", "france-travail": "france_travail", "email": "alertes_email"}.get(ref)
        if key:
            block = cfg.setdefault(key, {})
            block["active"] = not block.get("active", False)
        else:
            for b in cfg.get("pages_carrieres") or []:
                if f"{b['plateforme']}:{b['id']}" == ref:
                    b["active"] = not b.get("active", True)
        config.write_yaml(config.SOURCES_FILE, cfg, config.header_of(config.SOURCES_FILE))
        return back("/sources", "Source mise à jour.")

    @app.post("/sources/supprimer")
    def sources_remove(ref: str = Form(...)):
        cfg = sources.configured()
        cfg["pages_carrieres"] = [b for b in cfg.get("pages_carrieres") or [] if f"{b['plateforme']}:{b['id']}" != ref]
        config.write_yaml(config.SOURCES_FILE, cfg, config.header_of(config.SOURCES_FILE))
        return back("/sources", "Source retirée. Les offres déjà collectées sont conservées.")

    @app.post("/sources/tester")
    def sources_test(ref: str = Form(...)):
        job = next((j for j in sources.jobs({**sources.configured(), **_force_active(ref)}) if j.ref == ref), None)
        if not job:
            return back("/sources", "Source inconnue.", "err")
        try:
            n = len(job.run(Http()))
        except SourceError as exc:
            return back("/sources", f"{job.label} : {exc}", "err")
        except Exception as exc:  # noqa: BLE001
            return back("/sources", f"{job.label} : erreur {type(exc).__name__}", "err")
        return back("/sources", f"{job.label} répond : {n} offre(s) de stage trouvée(s) (rien n'a été enregistré).")

    # ---------- Journal et données ----------
    @app.get("/journal", response_class=HTMLResponse)
    def journal(request: Request, tout: int = 0):
        with db.session() as s:
            logs = s.exec(select(ActionLog).order_by(col(ActionLog.at).desc()).limit(600)).all()
        noise = {"notation"}  # actions internes, masquées par défaut
        rows, days = [], []
        for l in logs:
            if not tout and l.action in noise:
                continue
            m = re.search(r"offre (\d+)", l.detail or "")
            day = l.at.strftime("%d/%m/%Y")
            if not days or days[-1][0] != day:
                days.append((day, []))
            days[-1][1].append({"at": l.at, "action": l.action, "detail": l.detail, "oid": int(m.group(1)) if m else None})
            rows.append(l)
            if len(rows) >= 300:
                break
        return render(request, "journal.html", days=days, tout=tout)

    @app.get("/donnees/export")
    def export():
        with db.session() as s:
            offers = [o.model_dump(mode="json") for o in s.exec(select(Offer))]
            events = [e.model_dump(mode="json") for e in s.exec(select(StatusEvent))]
            docs = [d.model_dump(mode="json") for d in s.exec(select(Document))]
        body = json.dumps({"offres": offers, "historique": events, "documents": docs}, ensure_ascii=False, indent=1)
        return Response(body, media_type="application/json", headers={"Content-Disposition": "attachment; filename=agent-stage-export.json"})

    @app.post("/donnees/supprimer")
    def purge(confirm: str = Form("")):
        if confirm.strip() != "SUPPRIMER":
            return back("/journal", "Tape SUPPRIMER pour confirmer.", "err")
        from ..cli import purge_data
        purge_data(keep_config=True)
        return back("/", "Toutes les offres, l'historique et le journal ont été supprimés.")


def _force_active(ref: str) -> dict:
    """Pour « Tester » une source désactivée sans modifier la configuration."""
    cfg = sources.configured()
    key = {"adzuna": "adzuna", "france-travail": "france_travail", "email": "alertes_email"}.get(ref)
    if key:
        return {key: {**(cfg.get(key) or {}), "active": True}}
    boards = [{**b, "active": True} if f"{b['plateforme']}:{b['id']}" == ref else b for b in cfg.get("pages_carrieres") or []]
    return {"pages_carrieres": boards}
