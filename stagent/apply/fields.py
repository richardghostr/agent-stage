"""Reconnaissance des champs d'un formulaire de candidature et valeurs à y mettre.

Chaque champ est classé à partir de son libellé (français ou anglais). La valeur vient
toujours de ton profil, de ton dossier validé ou d'une réponse que tu as déjà donnée.
Ce qui n'a pas de réponse connue est laissé vide et listé : rien n'est deviné.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass

from ..skills import fold

# Clé sémantique -> motif sur le libellé normalisé (sans accents, minuscules).
RULES: list[tuple[str, str]] = [
    ("eeo", r"(gender|genre|ethnicit|race|veteran|disabilit|handicap|sexual orientation|pronoun|pronom)"),
    ("consent", r"(consent|j'accepte|i agree|i accept|politique de confidentialit|privacy policy|rgpd|gdpr|terms|conditions generales|traitement de mes donnees)"),
    ("cover_file", r"(lettre de motivation|cover letter|motivation letter).*(fichier|file|upload|joindre|attach|pdf)|^(cover letter|lettre de motivation)$"),
    ("resume_file", r"(^|\b)(cv|resume|curriculum)(\b|$)"),
    ("first_name", r"(prenom|first name|given name|firstname)"),
    ("last_name", r"(nom de famille|last name|family name|surname|lastname)"),
    ("full_name", r"(nom complet|full name|^name\b|^nom\b|^nom et prenom|^name \*|votre nom)"),
    ("email", r"(e-?mail|courriel|adresse electronique)"),
    ("phone", r"(telephone|phone|mobile|portable|numero de tel)"),
    ("linkedin", r"linkedin"),
    ("github", r"github"),
    ("portfolio", r"(portfolio|website|site web|site internet|personal site|other url|autre lien)"),
    ("location", r"(ville|city|location|localisation|lieu de residence|where are you based|current location|adresse)"),
    ("school", r"(ecole|school|universit|etablissement|institution)"),
    ("degree", r"(diplome prepare|degree|discipline|field of study|formation|cursus|specialisation|major)"),
    ("graduation", r"(graduation|date de diplom|fin d'etudes|obtention du diplome|year of study|annee d'obtention)"),
    ("start_date", r"(date de debut|start date|disponibilit|available from|earliest start|when can you start|a partir de quand)"),
    ("duration", r"(duree|duration|how long|combien de mois)"),
    ("salary", r"(salaire|remuneration|gratification|salary|compensation|pretention|expected pay)"),
    ("authorization", r"(autoris.{0,30}travail|work authori|right to work|eligible to work|legally authori|visa|sponsor|titre de sejour|permis de travail)"),
    ("convention", r"(convention de stage|internship agreement|convention tripartite|internship contract)"),
    ("how_heard", r"(comment avez.vous|how did you hear|how did you find|source de candidature|referred by|ou avez-vous vu)"),
    ("company", r"(entreprise actuelle|current company|current employer|^company\b|^org\b|organisation actuelle)"),
    ("cover_text", r"(lettre de motivation|cover letter|motivation|why do you want|pourquoi (souhaitez|voulez|nous)|why (us|this)|what makes you|additional information|informations complementaires|anything else)"),
]

LABELS_FR = {
    "first_name": "Prénom", "last_name": "Nom", "full_name": "Nom complet", "email": "E-mail", "phone": "Téléphone",
    "linkedin": "LinkedIn", "github": "GitHub", "portfolio": "Portfolio", "location": "Ville / lieu", "school": "École",
    "degree": "Formation", "graduation": "Date de diplôme", "start_date": "Date de début", "duration": "Durée",
    "salary": "Gratification", "authorization": "Autorisation de travail", "convention": "Convention de stage",
    "how_heard": "Source de l'offre", "company": "Entreprise actuelle", "cover_text": "Motivation (texte)",
    "resume_file": "CV (fichier)", "cover_file": "Lettre (fichier)", "consent": "Consentement", "eeo": "Question de diversité",
}

# Champs que l'agent ne remplit jamais : c'est à toi de décider.
NEVER_FILL = {"consent", "eeo"}


@dataclass
class Field:
    agent_id: str
    tag: str  # input | textarea | select
    type: str
    label: str
    required: bool
    options: list[str]
    option_ids: list[str] | None = None  # boutons radio : un identifiant par option
    frame: int = 0
    maxlength: int | None = None
    key: str | None = None
    value: str | None = None
    source: str = ""
    status: str = ""  # rempli | proposé (texte de l'IA ou d'un modèle, à relire) | manquant | à toi | ignoré

    def to_dict(self) -> dict:
        return asdict(self)


def classify(label: str, ftype: str) -> str | None:
    lab = fold(label).strip()
    if not lab:
        return None
    if ftype == "file":
        if re.search(r"(lettre|cover|motivation)", lab):
            return "cover_file"
        if re.search(r"(cv|resume|curriculum|attach|joindre|upload|telecharger|document)", lab):
            return "resume_file"
        return None
    for key, pat in RULES:
        if key in ("resume_file", "cover_file"):
            continue
        if re.search(pat, lab):
            return key
    return None


def norm_question(q: str) -> str:
    t = re.sub(r"[^a-z0-9 ]+", " ", fold(q))
    t = re.sub(r"\b(le|la|les|de|des|du|un|une|vous|votre|vos|the|a|an|your|you|do|are|is|of|to|in|for|et|and|ou|or)\b", " ", t)
    return " ".join(t.split())


def similar(a: str, b: str) -> float:
    sa, sb = set(norm_question(a).split()), set(norm_question(b).split())
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def profile_values(profile: dict, criteria: dict, offer_sources: list[str], letter_text: str | None) -> dict[str, tuple[str, str]]:
    """Clé -> (valeur, source). Une valeur absente du profil n'apparaît pas."""
    ident = profile.get("identite") or {}
    cvp = profile.get("cv") or {}
    form = (profile.get("formation") or [{}])[0]
    answers = profile.get("reponses_formulaires") or {}
    v: dict[str, tuple[str, str]] = {}

    def put(key: str, value, source: str) -> None:
        if value not in (None, ""):
            v[key] = (str(value), source)

    put("first_name", ident.get("prenom"), "profil")
    put("last_name", ident.get("nom"), "profil")
    if ident.get("prenom") and ident.get("nom"):
        put("full_name", f"{ident['prenom']} {ident['nom']}", "profil")
    put("email", ident.get("email"), "profil")
    put("phone", ident.get("telephone"), "profil")
    put("linkedin", ident.get("linkedin"), "profil")
    put("github", ident.get("github"), "profil")
    put("portfolio", ident.get("portfolio"), "profil")
    rech = profile.get("recherche") or {}
    put("location", ident.get("ville") or (rech.get("mobilite") or (cvp.get("lieu") or "")).split(" (")[0] or None, "profil")
    put("school", form.get("ecole_courte") or (form.get("ecole") or "").split(",")[0] or None, "profil")
    put("degree", re.sub(r"\*\*", "", form.get("diplome") or "") or form.get("niveau_actuel"), "profil")
    put("graduation", form.get("diplome_prevu"), "profil")
    dispo_text = rech.get("disponibilite_texte") or rech.get("disponibilite") or answers.get("date_de_disponibilite")
    put("start_date", str(dispo_text).capitalize() if dispo_text else None, "profil (disponibilité)")
    lo, hi = criteria.get("duree_min_mois"), criteria.get("duree_max_mois")
    if lo and hi:
        put("duration", f"{lo} à {hi} mois" if lo != hi else f"{lo} mois", "critères")
    put("salary", answers.get("gratification_souhaitee"), "réponses du profil")
    put("authorization", answers.get("autorise_a_travailler_en_france"), "réponses du profil")
    put("convention", answers.get("convention_de_stage_possible"), "réponses du profil")
    src = how_heard(offer_sources) or answers.get("comment_avez_vous_connu_l_offre")
    put("how_heard", src, "source de l'offre")
    if letter_text:
        put("cover_text", letter_text, "lettre validée")
    return v


def how_heard(sources: list[str]) -> str | None:
    for s in sources:
        if s.startswith("email:linkedin"):
            return "LinkedIn"
        if s.startswith("email:wttj"):
            return "Welcome to the Jungle"
        if s.startswith("email:indeed"):
            return "Indeed"
        if s.startswith("email:jobteaser"):
            return "JobTeaser"
    for s in sources:
        if s.split(":")[0] in ("greenhouse", "lever", "ashby", "smartrecruiters", "workable"):
            return "Site carrière de l'entreprise"
        if s == "adzuna":
            return "Adzuna"
        if s == "france-travail":
            return "France Travail"
    return None


YES = re.compile(r"^(oui|yes|y|true)\b")
NO = re.compile(r"^(non|no|n|false)\b")


def pick_option(options: list[str], value: str) -> str | None:
    """Option d'une liste qui correspond à la valeur, ou None si rien n'est sûr."""
    fv = fold(value).strip()
    opts = [(o, fold(o).strip()) for o in options if o and fold(o).strip() not in ("", "select", "selectionner", "choisir", "--", "please select", "select...")]
    for o, fo in opts:
        if fo == fv:
            return o
    if YES.match(fv):
        return next((o for o, fo in opts if YES.match(fo)), None)
    if NO.match(fv):
        return next((o for o, fo in opts if NO.match(fo)), None)
    hits = [o for o, fo in opts if fv and (fv in fo or fo in fv)]
    return hits[0] if len(hits) == 1 else None


def plan_fields(fields: list[Field], values: dict[str, tuple[str, str]], saved: list[tuple[str, str]],
                files: dict[str, str]) -> list[Field]:
    """Associe une valeur à chaque champ ; marque ce qui manque."""
    for f in fields:
        f.key = classify(f.label, f.type)
    # « Nom » à côté d'un champ « Prénom » désigne le nom de famille.
    if any(f.key == "first_name" for f in fields):
        for f in fields:
            if f.key == "full_name" and fold(f.label).startswith("nom") and "complet" not in fold(f.label):
                f.key = "last_name"
    for f in fields:
        if f.key in NEVER_FILL:
            f.status = "à toi"
            f.source = "consentement ou question personnelle : à cocher ou à laisser par toi" if f.key == "consent" else "question facultative : laissée vide"
            continue
        if f.type == "file":
            path = files.get(f.key or "")
            if path:
                f.value, f.source, f.status = path, "dossier validé", "rempli"
            else:
                f.status = "manquant" if f.required else "ignoré"
            continue
        val = values.get(f.key or "")
        if not val:
            best = max(saved, key=lambda qa: similar(qa[0], f.label), default=None)
            if best and similar(best[0], f.label) >= 0.6:
                val = (best[1], "réponse déjà donnée")
        if val and (f.tag == "select" or f.type == "radio"):
            choice = pick_option(f.options, val[0])
            if choice:
                f.value, f.source, f.status = choice, val[1], "rempli"
            else:
                f.status, f.source = ("manquant" if f.required else "ignoré"), f"aucune option ne correspond à « {val[0][:40]} »"
            continue
        if f.type == "checkbox":
            f.status = "à toi" if f.required else "ignoré"
            f.source = "case à cocher : à décider par toi"
            continue
        if val:
            f.value, f.source, f.status = val[0], val[1], "rempli"
        else:
            f.status = "manquant" if f.required else "ignoré"
    return fields


def dumps(fields: list[Field]) -> str:
    return json.dumps([f.to_dict() for f in fields], ensure_ascii=False)
