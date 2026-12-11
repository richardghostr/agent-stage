"""Profil candidat : chargement, validation et preuves de compétences.

Le niveau d'une compétence n'est jamais supposé. Il vient :
- d'un niveau que tu as déclaré toi-même (« niveaux_declares ») ;
- sinon des preuves présentes dans le profil : stage, projets, cours, certifications.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

import yaml

from . import config
from .skills import SKILL_BY_NAME, find_skills

REQUIRED_KEYS = ["identite", "formation", "experiences", "projets"]

# Une base de données citée dans un projet prouve aussi l'usage de SQL, etc.
IMPLIES = {
    "MySQL": ["SQL"],
    "PostgreSQL": ["SQL"],
    "SQLite": ["SQL"],
    "scikit-learn": ["Machine learning"],
    "XGBoost": ["Machine learning"],
    "LightGBM": ["Machine learning"],
    "CatBoost": ["Machine learning"],
    "PyTorch": ["Deep learning"],
    "TensorFlow": ["Deep learning"],
    "Streamlit": ["Tableaux de bord"],
    "Plotly": ["Tableaux de bord"],
    "Power BI": ["Tableaux de bord"],
    "Kubernetes": ["Docker"],
}

LEVEL_WEIGHT = {"maîtrisé": 1.0, "utilisé": 0.8, "notions": 0.4, "à développer": 0.1}


@dataclass
class Evidence:
    skill: str
    family: str
    pro: list[str] = field(default_factory=list)  # stages / emplois
    projects: list[str] = field(default_factory=list)
    training: list[str] = field(default_factory=list)  # cours, certifications
    cv: bool = False  # listé dans les compétences de ton CV validé
    declared: str | None = None

    @property
    def level(self) -> str:
        if self.declared:
            return self.declared
        if self.pro or len(self.projects) >= 3:
            return "utilisé"
        if self.projects:
            return "utilisé"
        if self.cv:
            return "déclaré (CV)"
        return "notions"

    @property
    def weight(self) -> float:
        """Poids pour le score technique, entre 0 et 1."""
        if self.declared:
            return LEVEL_WEIGHT.get(self.declared, 0.5)
        if self.pro or len(self.projects) >= 3:
            return 1.0
        if self.projects:
            return 0.8
        if self.cv:
            return 0.6
        return 0.4

    @property
    def summary(self) -> str:
        parts = []
        if self.declared:
            parts.append(f"niveau déclaré : {self.declared}")
        if self.pro:
            parts.append("stage : " + ", ".join(self.pro))
        if self.projects:
            n = len(self.projects)
            parts.append(f"{n} projet{'s' if n > 1 else ''}")
        if self.cv and not (self.pro or self.projects):
            parts.append("listé sur ton CV, sans projet associé")
        if self.training and not (self.pro or self.projects):
            parts.append("formation : " + ", ".join(self.training[:2]))
        return " · ".join(parts)


class ProfileError(ValueError):
    pass


MONTHS_FR = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]


def month_text(value: Any) -> str | None:
    """« 2027-04 » -> « avril 2027 »."""
    s = str(value or "")
    if len(s) >= 7 and s[:4].isdigit() and s[5:7].isdigit():
        return f"{MONTHS_FR[int(s[5:7]) - 1]} {s[:4]}"
    return s or None


def migrate(data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Met à niveau un profil de l'ancien format (V0.5 et avant) vers le format actuel. Ne supprime rien."""
    changed = False
    cv = data.setdefault("cv", {}) if isinstance(data.get("cv"), dict) or "cv" not in data else data["cv"]
    answers = data.get("reponses_formulaires") or {}
    if "recherche" not in data:
        dispo = answers.get("date_de_disponibilite")
        data["recherche"] = {
            "type": "stage",
            "intitule_par_defaut": cv.get("titre_par_defaut"),
            "disponibilite": str(dispo) if dispo else None,
            "disponibilite_texte": month_text(dispo),
            "duree_texte": None,
            "mobilite": cv.get("lieu"),
        }
        changed = True
    ident = data.setdefault("identite", {})
    forms = data.get("formation") or []
    if forms and "statut" not in ident:
        f0 = forms[0]
        niveau = (f0.get("niveau_actuel") or "").split(" du ")[0]
        ingenieur = "ingénieur" in (f0.get("ecole") or "").lower() or "ingénieur" in (f0.get("niveau_actuel") or "").lower()
        ident["statut"] = (f"Élève ingénieur en {niveau}" if ingenieur else f"Étudiant en {niveau}") if niveau else None
        changed = True
    for f in forms:
        if "nom_cv" in f:
            continue
        ecole = f.get("ecole") or ""
        head, _, rest = ecole.partition(", ")
        f["ecole_courte"] = head or ecole
        f["nom_cv"] = f"{head} – {rest[:1].upper()}{rest[1:]}" if rest else ecole
        f["periode_cv"] = (f.get("periode") or "").replace("aujourd'hui", "Présent")
        bits = [f.get("niveau_actuel")]
        if f.get("majeure"):
            bits.append(f"majeure **{f['majeure']}**")
        if f.get("parcours"):
            bits.append(f"parcours **{f['parcours']}**")
        line = ", ".join(b for b in bits if b)
        if f.get("langue_des_cours"):
            line += f" – cours en **{f['langue_des_cours']}**"
        f["diplome"] = line or None
        if f.get("matieres") and "cours" not in f:
            f["cours"] = [m[:1].upper() + m[1:] for m in f["matieres"]]
        changed = True
    puces = cv.pop("experiences_puces", None)
    periodes = cv.pop("periodes_cv", None)
    for i, e in enumerate(data.get("experiences") or []):
        if puces and i < len(puces) and "puces_cv" not in e:
            e["puces_cv"] = puces[i]
            changed = True
        if periodes and i < len(periodes) and "periode_cv" not in e:
            e["periode_cv"] = periodes[i]
            changed = True
    if puces is not None or periodes is not None:
        changed = True
    if "lieu" in cv and data["recherche"].get("mobilite") is None:
        data["recherche"]["mobilite"] = cv["lieu"]
    return data, changed


def _as_text(item: Any) -> Any:
    """En YAML, « Modèle : résultat » non entre guillemets devient un dictionnaire : on le remet en texte."""
    if isinstance(item, dict) and len(item) == 1:
        k, v = next(iter(item.items()))
        return f"{k} : {v}"
    return item


def normalize(data: dict[str, Any]) -> dict[str, Any]:
    for e in data.get("experiences") or []:
        for key in ("puces_cv", "realisations"):
            if isinstance(e.get(key), list):
                e[key] = [_as_text(x) for x in e[key]]
    for p in data.get("projets") or []:
        for key in ("puces_cv", "technologies"):
            if isinstance(p.get(key), list):
                p[key] = [_as_text(x) for x in p[key]]
        for key in ("resume", "resultat", "chiffre_cle", "contribution_personnelle"):
            if isinstance(p.get(key), dict):
                p[key] = _as_text(p[key])
    cv = data.get("cv") or {}
    if isinstance(cv.get("certifications_cv"), list):
        cv["certifications_cv"] = [_as_text(x) for x in cv["certifications_cv"]]
    return data


def load(path=None) -> dict[str, Any]:
    data = config.read_yaml(path or config.PROFILE_FILE)
    if not data:
        raise ProfileError("Profil introuvable : lance « python -m stagent init », puis remplis config/profil.yaml.")
    data, _ = migrate(data)
    normalize(data)
    validate(data)
    return data


def recherche(data: dict[str, Any], criteria: dict[str, Any] | None = None) -> dict[str, str]:
    """Textes de la recherche (type, disponibilité, durée, mobilité), avec des repli sûrs."""
    r = data.get("recherche") or {}
    crit = criteria or {}
    lo, hi = crit.get("duree_min_mois"), crit.get("duree_max_mois")
    duree = r.get("duree_texte") or (f"{lo} mois minimum" if lo else "")
    return {
        "type": r.get("type") or "stage",
        "intitule": r.get("intitule_par_defaut") or "",
        "disponibilite": str(r.get("disponibilite") or ""),
        "disponibilite_texte": r.get("disponibilite_texte") or month_text(r.get("disponibilite")) or "",
        "duree_texte": duree,
        "duree_plage": (f"{lo} à {hi} mois" if lo and hi and lo != hi else f"{lo or hi} mois") if (lo or hi) else "",
        "mobilite": r.get("mobilite") or "",
    }


def validate(data: dict[str, Any]) -> None:
    missing = [k for k in REQUIRED_KEYS if k not in data]
    if missing:
        raise ProfileError("Clés manquantes dans le profil : " + ", ".join(missing))
    if not isinstance(data.get("projets"), list):
        raise ProfileError("« projets » doit être une liste.")
    for i, p in enumerate(data["projets"]):
        if not isinstance(p, dict) or not p.get("titre"):
            raise ProfileError(f"Projet n°{i + 1} : un titre est obligatoire.")
    declared = data.get("niveaux_declares") or {}
    if not isinstance(declared, dict):
        raise ProfileError("« niveaux_declares » doit associer une compétence à un niveau.")
    for skill, level in declared.items():
        if level not in LEVEL_WEIGHT:
            raise ProfileError(f"Niveau inconnu pour {skill} : {level}. Choix : {', '.join(LEVEL_WEIGHT)}.")


def parse_text(text: str) -> dict[str, Any]:
    """Valide un profil saisi dans l'interface avant de l'enregistrer."""
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as exc:
        raise ProfileError(f"YAML invalide : {exc}") from exc
    if not isinstance(data, dict):
        raise ProfileError("Le profil doit être un dictionnaire YAML.")
    validate(normalize(migrate(dict(data))[0]))
    return data


def evidence(data: dict[str, Any]) -> dict[str, Evidence]:
    ev: dict[str, Evidence] = {}

    def add(skill_name: str, kind: str, label: str) -> None:
        for name in [skill_name, *IMPLIES.get(skill_name, [])]:
            skill = SKILL_BY_NAME[name]
            e = ev.setdefault(name, Evidence(name, skill.family))
            bucket = getattr(e, kind)
            if label not in bucket:
                bucket.append(label)

    for exp in data.get("experiences") or []:
        label = exp.get("entreprise") or exp.get("poste") or "stage"
        text = " ".join([*(exp.get("technologies") or []), *(exp.get("realisations") or [])])
        for s in find_skills(text):
            add(s.name, "pro", label)

    for p in data.get("projets") or []:
        for tech in p.get("technologies") or []:
            for s in find_skills(tech):
                add(s.name, "projects", p["titre"])

    for f in data.get("formation") or []:
        for m in [*(f.get("matieres") or []), *(f.get("cours") or []), f.get("majeure") or ""]:
            for s in find_skills(m):
                add(s.name, "training", f"cours {f.get('ecole', '').split(',')[0]}")

    for c in data.get("certifications") or []:
        for s in find_skills(c.get("titre", "")):
            add(s.name, "training", f"certification {c.get('organisme', '')}")

    for items in (data.get("competences_cv") or {}).values():
        for item in items:
            for sk in find_skills(item):
                e = ev.setdefault(sk.name, Evidence(sk.name, sk.family))
                e.cv = True

    for name, level in (data.get("niveaux_declares") or {}).items():
        skill = SKILL_BY_NAME.get(name)
        if skill:
            ev.setdefault(name, Evidence(name, skill.family)).declared = level
    return ev


def study_year(data: dict[str, Any]) -> int | None:
    for f in data.get("formation") or []:
        if f.get("annee_etudes_post_bac"):
            return int(f["annee_etudes_post_bac"])
    return None


def fingerprint(*objs: Any) -> str:
    """Empreinte du profil et des critères : si elle change, les offres sont renotées."""
    raw = json.dumps(objs, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def missing_answers(data: dict[str, Any]) -> list[str]:
    """Questions de formulaire encore sans réponse : à demander, jamais à deviner."""
    answers = data.get("reponses_formulaires") or {}
    return [k for k, v in answers.items() if v in (None, "")]
