"""Ouverture du formulaire de candidature, analyse, pré-remplissage, puis attente de TON envoi.

L'agent ne clique jamais sur le bouton d'envoi. Il remplit ce qu'il sait, joint les fichiers,
encadre le bouton d'envoi, puis surveille la page : la candidature ne passe à « Envoyée »
que si la plateforme affiche une confirmation.
Il s'arrête dès qu'il voit une page de connexion ; il signale les CAPTCHA sans y toucher.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from .fields import Field

SCAN_JS = (Path(__file__).parent / "scan.js").read_text(encoding="utf-8")

# Plateformes où l'automatisation est interdite par les conditions d'utilisation ou impose ton compte.
BLOCKED = {
    "linkedin.com": "LinkedIn interdit l'automatisation et exige ta connexion",
    "indeed.": "Indeed interdit l'automatisation des candidatures",
    "welcometothejungle.com": "Welcome to the Jungle exige ta connexion et interdit les robots",
    "jobteaser.com": "JobTeaser exige ta connexion avec le compte de ton école",
}

# Sites à compte candidat : pré-remplissage dans la fenêtre de l'agent, où tu es connecté (ou te connectes).
# Jamais d'envoi automatique : parcours en plusieurs étapes, propres à ton compte.
ACCOUNT_SITES = {
    "myworkdayjobs.com": "Workday", "myworkday.com": "Workday", "taleo.net": "Taleo", "successfactors": "SuccessFactors",
    "icims.com": "iCIMS", "jobvite.com": "Jobvite", "brassring.com": "BrassRing", "csod.com": "Cornerstone",
    "oraclecloud.com": "Oracle Recruiting", "avature.net": "Avature", "softgarden": "Softgarden",
}

# Agrégateurs : la page relaie l'annonce, le vrai formulaire est ailleurs (site de l'entreprise ou autre job board).
# L'agent n'y remplit rien : un formulaire trouvé sur ces pages (alerte e-mail, recherche…) n'est pas une candidature.
AGGREGATORS = {
    "adzuna.": "annonce relayée par Adzuna : ouvre-la et suis « Postuler » jusqu'au site de l'entreprise, puis colle ce lien dans la fiche",
    "francetravail.fr": "annonce France Travail : la candidature se fait sur leur site (compte) ou chez l'employeur",
    "jooble.": "annonce relayée par Jooble",
    "optioncarriere.": "annonce relayée par Optioncarrière",
    "jobijoba.": "annonce relayée par Jobijoba",
}

CONFIRM = re.compile(
    r"(thank you for (your )?appl|application (has been )?(submitted|received)|we('ve| have) received your application|"
    r"merci pour votre candidature|votre candidature a (bien )?ete (envoyee|transmise|recue|enregistree)|candidature (envoyee|transmise|recue)|"
    r"nous avons (bien )?recu votre candidature)",
    re.I,
)


@dataclass
class Target:
    url: str | None
    platform: str
    blocked: str | None = None
    account: str | None = None  # site à compte candidat (nom de la plateforme)


def target(offer_url: str, apply_url: str | None, source: str) -> Target:
    url = apply_url or offer_url
    if not url or url.startswith("manuel:"):
        return Target(None, "inconnue", "aucun lien de candidature : ajoute-le dans la fiche de l'offre")
    host = (urlparse(url).hostname or "").lower()
    for dom, why in BLOCKED.items():
        if dom in host:
            return Target(url, dom.split(".")[0], why)
    for dom, why in AGGREGATORS.items():
        if dom in host:
            return Target(url, dom.split(".")[0], why)
    for dom, name in ACCOUNT_SITES.items():
        if dom in host:
            return Target(url, name, account=name)
    if "lever.co" in host:
        if not apply_url and not url.rstrip("/").endswith("/apply"):
            url = url.rstrip("/") + "/apply"
        return Target(url, "lever")
    if "ashbyhq.com" in host:
        if not apply_url and not url.rstrip("/").endswith("/application"):
            url = url.rstrip("/") + "/application"
        return Target(url, "ashby")
    if "greenhouse.io" in host:
        return Target(url, "greenhouse")
    if "workable.com" in host:
        return Target(apply_url or (url.rstrip("/") + "/apply/" if "/j/" in url and not url.rstrip("/").endswith("apply") else url), "workable")
    if "smartrecruiters.com" in host:
        return Target(url, "smartrecruiters")
    if "recruitee.com" in host:
        return Target(apply_url or (url.rstrip("/") + "/c/new" if "/o/" in url and not apply_url else url), "recruitee")
    if "personio." in host:
        return Target(url, "personio")
    return Target(url, "site de l'entreprise")


@dataclass
class ScanResult:
    fields: list[Field]
    captcha: bool
    login: bool
    submit_count: int
    url: str
    title: str
    frames: int = 1
    notes: list[str] = field(default_factory=list)


def scan(page) -> ScanResult:
    """Analyse la page et ses cadres (formulaires intégrés en iframe, fréquents chez Greenhouse)."""
    fields: list[Field] = []
    captcha = login = False
    submits = 0
    for idx, frame in enumerate(page.frames):
        try:
            info = frame.evaluate(SCAN_JS)
        except Exception:  # noqa: BLE001 - cadre inaccessible ou détaché
            continue
        for f in info["fields"]:
            fields.append(Field(agent_id=f["agent_id"], tag=f["tag"], type=f["type"], label=f["label"], required=bool(f["required"]),
                                options=f.get("options") or [], option_ids=f.get("option_ids"), frame=idx, maxlength=f.get("maxlength")))
        captcha |= bool(info["captcha"])
        login |= bool(info["login"])
        submits += int(info["submit_count"])
    return ScanResult(fields, captcha, login, submits, page.url, page.title(), len(page.frames))


def _date_value(value: str, ftype: str) -> str:
    m = re.search(r"(20\d\d)-(\d\d)", value)
    months = {"janvier": 1, "fevrier": 2, "février": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6, "juillet": 7,
              "aout": 8, "août": 8, "septembre": 9, "octobre": 10, "novembre": 11, "decembre": 12, "décembre": 12}
    if not m:
        mm = re.search(r"([a-zéû]+)\s+(20\d\d)", value.lower())
        if mm and mm.group(1) in months:
            y, mo = mm.group(2), months[mm.group(1)]
        else:
            return value
    else:
        y, mo = m.group(1), int(m.group(2))
    return f"{y}-{int(mo):02d}" if ftype == "month" else f"{y}-{int(mo):02d}-01"


EMPTY_JS = """(e) => {
  if (e.type === 'file') return !(e.files && e.files.length);
  if (e.type === 'checkbox') return !e.checked;
  if (e.type === 'radio') return !document.querySelector(`input[type=radio][name="${CSS.escape(e.name)}"]:checked`);
  if (e.tagName === 'SELECT') return e.selectedIndex <= 0;
  return !e.value;
}"""


def fill(page, fields: list[Field], only_empty: bool = False) -> list[Field]:
    """Remplit les champs « rempli » et « proposé », relit chaque valeur, et ne touche à rien d'autre.
    only_empty : ne touche pas à ce qui est déjà rempli (page suivante d'un parcours, saisie de ta part)."""
    frames = page.frames
    for f in fields:
        if f.status not in ("rempli", "proposé") or f.value is None:
            continue
        frame = frames[f.frame] if f.frame < len(frames) else page.main_frame
        loc = frame.locator(f'[data-agent-id="{f.agent_id}"]').first
        try:
            if only_empty and not loc.evaluate(EMPTY_JS):
                f.status, f.source = "déjà rempli", "laissé tel quel"
                continue
            if f.type == "file":
                loc.set_input_files(f.value)
                ok = loc.evaluate("e => e.files && e.files.length > 0")
            elif f.type == "checkbox":
                loc.check()
                ok = loc.is_checked()
            elif f.tag == "select":
                loc.select_option(label=f.value)
                ok = loc.evaluate("e => e.options[e.selectedIndex] && e.options[e.selectedIndex].textContent.trim()") == f.value.strip()
            elif f.type == "radio":
                idx = f.options.index(f.value)
                opt = frame.locator(f'[data-agent-id="{f.option_ids[idx]}"]').first
                opt.check()
                ok = opt.is_checked()
            else:
                value = _date_value(f.value, f.type) if f.type in ("date", "month") else f.value
                loc.fill(value)
                ok = loc.input_value() == value
            f.status = f.status if ok else "à vérifier"
            if not ok:
                f.source += " (valeur non confirmée par la page)"
        except Exception as exc:  # noqa: BLE001 - un champ récalcitrant ne doit pas tout arrêter
            f.status, f.source = "à vérifier", f"remplissage impossible : {type(exc).__name__}"
    return fields


HIGHLIGHT_JS = """() => {
  const b = document.querySelectorAll('[data-agent-submit]');
  b.forEach((x) => { x.style.outline = '4px solid #f2b45e'; x.style.outlineOffset = '3px'; x.scrollIntoView({block: 'center'}); });
  const note = document.createElement('div');
  note.textContent = "Agent de stage : formulaire pré-rempli. Vérifie chaque champ, complète ce qui manque, puis clique toi-même sur le bouton d'envoi encadré.";
  Object.assign(note.style, {position: 'fixed', top: '0', left: '0', right: '0', zIndex: '2147483647', padding: '10px 16px',
    background: '#0b131d', color: '#f2b45e', font: '600 14px system-ui, sans-serif', textAlign: 'center'});
  document.body.appendChild(note);
  return b.length;
}"""


def highlight(page) -> None:
    for frame in page.frames:
        try:
            frame.evaluate(HIGHLIGHT_JS)
        except Exception:  # noqa: BLE001
            pass


def confirmation(page) -> str | None:
    """Texte de confirmation affiché par la plateforme après TON envoi, sinon None."""
    for frame in page.frames:
        try:
            text = frame.evaluate("() => document.body ? document.body.innerText.slice(0, 20000) : ''")
        except Exception:  # noqa: BLE001
            continue
        from ..skills import fold
        m = CONFIRM.search(fold(text))
        if m:
            a = max(0, m.start() - 60)
            return re.sub(r"\s+", " ", text[a:m.end() + 200]).strip()
    return None


def wait_for_submission(page, timeout_s: int = 2700, poll_s: float = 2.0, on_tick=None, baseline: str | None = None) -> tuple[str, str]:
    """Attend que tu envoies (confirmation détectée) ou que tu fermes la fenêtre.
    « baseline » : texte de confirmation déjà présent avant le remplissage, ignoré."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if page.is_closed():
            return "fenêtre fermée", ""
        text = confirmation(page)
        if text and text != baseline:
            return "confirmée", text
        if on_tick:
            on_tick()
        try:
            page.wait_for_timeout(poll_s * 1000)
        except Exception:  # noqa: BLE001 - fenêtre fermée pendant l'attente
            return "fenêtre fermée", ""
    return "délai dépassé", ""
