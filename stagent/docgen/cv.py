"""CV adapté à une offre, à partir de ton CV validé.

Ce qui change d'une offre à l'autre :
- l'intitulé recherché en en-tête ;
- l'ordre des compétences dans chaque ligne (celles de l'offre en premier, en gras) ;
- l'ajout d'une compétence demandée par l'offre seulement si un projet ou un stage la prouve ;
- les deux projets présentés, choisis pour leur proximité avec l'offre.
Ce qui ne change jamais : expériences, formation, certifications, langues.

Sorties : PDF (rendu HTML par Chromium via Playwright) et .tex pour Overleaf.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from ..skills import SKILL_BY_NAME, find_skills, fold
from . import facts as fct

HERE = Path(__file__).parent
FONTS = HERE / "fonts"

# Famille de compétence -> ligne du CV où l'ajouter
FAMILY_TO_LINE = {
    "langage": "Langages",
    "data-science": "Data & ML",
    "ia": "IA générative",
    "data-engineering": "Bases de données",
    "analyse-viz": "BI & Reporting",
    "dev-ops": "Outils",
    "cloud": "Mise en production & Cloud",
}
DEVOPS_TO_PROD = {"Docker", "Kubernetes", "CI/CD", "Prometheus/Grafana"}
IA_TO_ML = {"PyTorch", "TensorFlow", "Deep learning", "Computer vision", "Hugging Face"}
# Notions trop générales pour devenir une compétence du CV ou une « technologie en commun ».
GENERAL = {"Machine learning", "Statistiques", "Séries temporelles", "Tableaux de bord", "ETL", "Qualité des données",
           "REST API", "Git", "Deep learning", "IA générative", "Data warehouse"}

TITLE_RULES = [
    (r"(data engineer|ingenieur data|analytics engineer|data ops|dataops|big data)", "Data Engineer"),
    (r"(data analyst|analyste|business intelligence|\bbi\b|reporting)", "Data Analyst"),
    (r"(mlops|ml engineer|machine learning engineer|ingenieur machine learning)", "Machine Learning Engineer"),
    (r"(llm|nlp|computer vision|vision par ordinateur|ia generative|generative ai|deep learning|ingenieur ia|ai engineer)", "Ingénieur IA / Data Scientist"),
    (r"(data scien|machine learning|\bml\b)", "Data Scientist"),
]


@dataclass
class CvLine:
    label: str
    items: list[tuple[str, bool]]  # (texte, en gras)


@dataclass
class CvProject:
    title: str
    techs: str
    bullets: list[str]
    reason: str


@dataclass
class CvData:
    target: str
    lines_left: list[CvLine]
    lines_right: list[CvLine]
    projects: list[CvProject]
    added_skills: list[str] = field(default_factory=list)
    emphasized: list[str] = field(default_factory=list)


def target_title(offer_title: str, default: str) -> str:
    t = fold(offer_title)
    for pat, label in TITLE_RULES:
        if re.search(pat, t):
            return label
    from .letter import clean_title
    cleaned = clean_title(offer_title)
    return cleaned if 3 <= len(cleaned) <= 60 else default


def _item_skills(item: str) -> set[str]:
    return {s.name for s in find_skills(item)}


def build(profile: dict, evidence: dict, offer_title: str, offer_text: str) -> CvData:
    cvp = profile.get("cv") or {}
    offer_skills = {s.name for s in find_skills(f"{offer_title}\n{offer_text}")}
    lines: dict[str, list[tuple[str, bool]]] = {}
    present: set[str] = set()
    emphasized: list[str] = []
    for label, items in (profile.get("competences_cv") or {}).items():
        scored = []
        for i, it in enumerate(items):
            sk = _item_skills(it)
            present |= sk
            hit = bool(sk & offer_skills)
            if hit:
                emphasized.append(it)
            scored.append((0 if hit else 1, i, it, hit))
        lines[label] = [(it, hit) for _, _, it, hit in sorted(scored)]

    # Compétences demandées, absentes du CV, mais prouvées par un stage ou un projet.
    added = []
    for name in sorted(offer_skills - present):
        e = evidence.get(name)
        if not e or not (e.pro or e.projects) or name in GENERAL:
            continue
        fam = SKILL_BY_NAME[name].family
        line = "Mise en production & Cloud" if name in DEVOPS_TO_PROD else "Data & ML" if name in IA_TO_ML else FAMILY_TO_LINE.get(fam, "Outils")
        if line not in lines:
            line = "Outils"
        lines.setdefault(line, []).insert(0, (name, True))
        added.append(f"{name} (prouvé par : {e.summary})")

    labels = list(lines)
    half = (len(labels) + 1) // 2
    left = [CvLine(lb, lines[lb]) for lb in labels[:half]]
    right = [CvLine(lb, lines[lb]) for lb in labels[half:]]

    projects = []
    for p in fct.pick_projects(profile, offer_skills, f"{offer_title}\n{offer_text}", n=2):
        techs = p.get("technologies") or []
        common = [t for t in techs if _item_skills(t) & (offer_skills - GENERAL)]
        ordered = common + [t for t in techs if t not in common]
        if p.get("puces_cv"):
            bullets = list(p["puces_cv"])
        else:
            bullets = default_bullets(p)
        reason = f"{len(common)} technologie(s) en commun avec l'offre" + (f" ({', '.join(common[:4])})" if common else "")
        projects.append(CvProject(p.get("titre_cv") or p["titre"].replace(" — ", " -- "), ", ".join(ordered[:8]), bullets, reason))

    default = (profile.get("recherche") or {}).get("intitule_par_defaut") or cvp.get("titre_par_defaut") or ""
    return CvData(target_title(offer_title, default),
                  left, right, projects, added, emphasized)


def _short(sentence: str, limit: int = 190) -> str:
    s = re.sub(r"\s+", " ", sentence or "").strip().rstrip(".")
    if len(s) <= limit:
        return s
    cut = s[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",;:") + "…"


def default_bullets(p: dict) -> list[str]:
    """Puces tirées de la fiche du projet, sans reformulation (donc sans invention)."""
    out = [_short(p.get("resume") or p.get("objectif") or "")]
    if p.get("chiffre_cle"):
        value, _, label = p["chiffre_cle"].partition(" : ")
        out.append(f"Résultat : **{value}** {label}".strip())
    elif p.get("resultat"):
        out.append(_short(p["resultat"]))
    if p.get("travail_en_equipe") and p.get("contribution_personnelle"):
        out.append("Ma part : " + _short(p["contribution_personnelle"], 150))
    return [b for b in out if b][:3]


# ---------- Rendu ----------

def _md_html(s: str) -> str:
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(s).replace("--", "–"))


TEX_SPECIAL = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
               "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}


def _tex(s: str) -> str:
    out = "".join(TEX_SPECIAL.get(c, c) for c in str(s))
    out = out.replace("…", r"\ldots{}").replace("|", r"\enspace|\enspace")
    return re.sub(r"\*\*(.+?)\*\*", r"\\textbf{\1}", out)


def _env() -> Environment:
    env = Environment(loader=FileSystemLoader(HERE / "templates"), autoescape=False, trim_blocks=True, lstrip_blocks=True)
    env.filters["md"] = _md_html
    env.filters["e"] = lambda s: html.escape(str(s))
    env.filters["tex"] = _tex
    return env


def _tex_env() -> Environment:
    env = Environment(loader=FileSystemLoader(HERE / "templates"), autoescape=False, trim_blocks=True, lstrip_blocks=True,
                      block_start_string="<%", block_end_string="%>", variable_start_string="<<", variable_end_string=">>",
                      comment_start_string="<#", comment_end_string="#>")
    env.filters["tex"] = _tex
    return env


def _period(e: dict) -> str:
    if e.get("periode_cv"):
        return e["periode_cv"]
    from ..profile import month_text
    a, b = month_text(e.get("debut")), month_text(e.get("fin"))
    return " -- ".join(x for x in (a, b) if x)


def context(profile: dict, data: CvData) -> dict:
    from .. import config
    from ..profile import recherche

    cvp = profile.get("cv") or {}
    ident = profile.get("identite") or {}
    r = recherche(profile, config.read_yaml(config.CRITERIA_FILE))
    exps = [{
        "entreprise": e.get("entreprise", ""), "lieu": e.get("lieu", ""), "poste": e.get("poste", ""),
        "periode": _period(e), "puces": e.get("puces_cv") or e.get("realisations") or [],
    } for e in profile.get("experiences") or []]
    email = cvp.get("email_cv") or ident.get("email")
    contact = [(k, v) for k, v in (("tel", ident.get("telephone")), ("email", email), ("lieu", r["mobilite"])) if v]
    links = [(re.sub(r"^https?://(www\.)?", "", ident[k]).rstrip("/"), ident[k]) for k in ("linkedin", "github") if ident.get(k)]
    certs = cvp.get("certifications_cv") or [
        f"**{c['organisme']}** -- {c['titre']}" + (f" ({str(c['date'])[:4]})" if c.get("date") else "")
        for c in (profile.get("certifications") or [])[:6]]
    langues = cvp.get("langues_cv") or " | ".join(f"{l['langue']} ({l['niveau']})" for l in profile.get("langues") or [])
    return {"p": profile, "cv": cvp, "d": data, "exps": exps, "r": r, "contact": contact, "links": links,
            "certs": certs, "langues": langues, "fonts": FONTS.resolve().as_uri()}


def render_html(profile: dict, data: CvData) -> str:
    return _env().get_template("cv.html.j2").render(**context(profile, data))


def render_tex(profile: dict, data: CvData) -> str:
    return _tex_env().get_template("cv.tex.j2").render(**context(profile, data))


A4_HEIGHT_PX = 1122  # 297 mm à 96 ppp


class _PdfRenderer:
    """Un seul Chromium, gardé ouvert quelques minutes et partagé par toutes les préparations.

    Lancer Chromium coûte 1 à 3 s ; un dossier en demande 2 ou 3 et une préparation en lot des dizaines.
    Playwright (API synchrone) doit rester dans le thread qui l'a démarré : un thread dédié reçoit les travaux.
    """

    IDLE = 180  # secondes sans travail avant de fermer le navigateur

    def __init__(self) -> None:
        import queue
        import threading

        self._q: "queue.Queue" = queue.Queue()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def render(self, src: Path, dest: Path) -> float:
        from concurrent.futures import Future
        import threading

        fut: Future = Future()
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._loop, name="pdf", daemon=True)
                self._thread.start()
            self._q.put((src, dest, fut))
        return fut.result(timeout=120)

    def _loop(self) -> None:
        import queue

        from playwright.sync_api import sync_playwright

        pw = sync_playwright().start()
        browser = None
        try:
            while True:
                try:
                    src, dest, fut = self._q.get(timeout=self.IDLE)
                except queue.Empty:
                    with self._lock:
                        if self._q.empty():
                            return
                    continue
                try:
                    if browser is None or not browser.is_connected():
                        browser = pw.chromium.launch()
                    page = browser.new_page()
                    try:
                        page.goto(src.resolve().as_uri(), wait_until="load")
                        page.evaluate("document.fonts.ready")
                        height = page.evaluate("(document.querySelector('.page') || document.body).scrollHeight")
                        page.pdf(path=str(dest), format="A4", print_background=True,
                                 margin={"top": "0", "bottom": "0", "left": "0", "right": "0"})
                    finally:
                        page.close()
                    fut.set_result(height)
                except Exception as exc:  # noqa: BLE001 - transmis à l'appelant
                    fut.set_exception(exc)
        finally:
            try:
                if browser is not None:
                    browser.close()
            finally:
                pw.stop()


_renderer = _PdfRenderer()


def to_pdf(html_text: str, dest: Path, browser=None) -> int:
    """Écrit le PDF et renvoie le nombre de pages estimé (hauteur du contenu / hauteur A4)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    src = dest.with_suffix(".html")
    src.write_text(html_text, encoding="utf-8")
    height = _renderer.render(src, dest)
    return max(1, -(-int(height) // A4_HEIGHT_PX))
