"""Catalogue des faits vérifiables du profil, et choix de ceux qui servent une offre donnée.

Chaque fait a un identifiant. La lettre ne peut s'appuyer que sur ces faits ; la vérification
contrôle ensuite que les chiffres et technologies cités en proviennent.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..skills import find_skills, fold


@dataclass
class Fact:
    id: str
    kind: str  # experience | projet | formation | certification | langue
    text: str
    source: str  # où le vérifier
    skills: set[str] = field(default_factory=set)
    team: bool = False


def _plain(s: str) -> str:
    return re.sub(r"\*\*|`", "", s or "").strip()


def catalog(profile: dict) -> list[Fact]:
    facts: list[Fact] = []
    for i, e in enumerate(profile.get("experiences") or []):
        head = f"{e['poste']} chez {e['entreprise']} ({e.get('lieu', '')}, {e.get('debut', '')} à {e.get('fin', '')})"
        facts.append(Fact(f"exp{i}", "experience", head, f"stage {e['entreprise']}"))
        for j, r in enumerate(e.get("realisations") or []):
            facts.append(Fact(f"exp{i}.{j}", "experience", f"{e['entreprise']} : {_plain(r)}", f"stage {e['entreprise']}",
                              {s.name for s in find_skills(r + " " + " ".join(e.get("technologies") or []))}))
    for p in profile.get("projets") or []:
        bits = [p.get("resume"), p.get("resultat")]
        if p.get("chiffre_cle"):
            bits.append(f"chiffre clé : {p['chiffre_cle']}")
        if p.get("travail_en_equipe") and p.get("contribution_personnelle"):
            bits.append(f"ma contribution : {p['contribution_personnelle']}")
        for b in p.get("puces_cv") or []:
            bits.append(_plain(b))
        techs = ", ".join(p.get("technologies") or [])
        text = f"Projet « {p['titre']} »" + (f" ({p['contexte']})" if p.get("contexte") else "") + " : " + " ".join(x for x in bits if x)
        if techs:
            text += f" Technologies : {techs}."
        facts.append(Fact(f"proj:{p['id']}", "projet", text, p.get("page_portfolio") or p["titre"],
                          {s.name for s in find_skills(techs)}, bool(p.get("travail_en_equipe"))))
    for i, f in enumerate(profile.get("formation") or []):
        parts = [f.get("ecole"), f.get("niveau_actuel"), f"majeure {f['majeure']}" if f.get("majeure") else None,
                 f"parcours {f['parcours']}" if f.get("parcours") else None,
                 f"cours en {f['langue_des_cours']}" if f.get("langue_des_cours") else None,
                 ("matières : " + ", ".join(f["matieres"])) if f.get("matieres") else None]
        facts.append(Fact(f"form{i}", "formation", " · ".join(x for x in parts if x), f.get("ecole", "formation"),
                          {s.name for s in find_skills(" ".join(f.get("matieres") or []))}))
    for i, c in enumerate(profile.get("certifications") or []):
        facts.append(Fact(f"cert{i}", "certification", f"Certification {c['organisme']} : {c['titre']}" + (f" ({c['date']})" if c.get("date") else ""),
                          c.get("lien") or c["organisme"], {s.name for s in find_skills(c["titre"])}))
    for i, l in enumerate(profile.get("langues") or []):
        facts.append(Fact(f"lang{i}", "langue", f"{l['langue']} : {l['niveau']}", "langues"))
    return facts


def project_relevance(p: dict, offer_skills: set[str], offer_text: str) -> float:
    techs = {s.name for s in find_skills(" ".join(p.get("technologies") or []))}
    overlap = len(techs & offer_skills)
    score = overlap * 2.0
    cat = fold(p.get("categorie") or "")
    t = fold(offer_text)
    if "machine learning" in cat and re.search(r"(machine learning|data scien|modele|model|predict|prevision)", t):
        score += 3
    if "intelligence artificielle" in cat and re.search(r"(\bia\b|\bai\b|deep learning|vision|llm|generati|nlp)", t):
        score += 3
    if "data engineering" in cat and re.search(r"(data engineer|pipeline|etl|ingestion|airflow|spark)", t):
        score += 3
    if "analyse" in cat and re.search(r"(analyst|analyse|dashboard|tableau de bord|bi\b|reporting)", t):
        score += 3
    if "developpement" in cat:
        score -= 1.5  # projets web : utiles seulement s'ils partagent beaucoup de technologies
    if p.get("chiffre_cle"):
        score += 0.5
    if p.get("puces_cv"):
        score += 0.5  # formulation déjà validée par toi
    return score


def pick_projects(profile: dict, offer_skills: set[str], offer_text: str, n: int = 2) -> list[dict]:
    ranked = sorted(profile.get("projets") or [], key=lambda p: -project_relevance(p, offer_skills, offer_text))
    return ranked[:n]


def facts_for_offer(facts: list[Fact], offer_skills: set[str], projects: list[dict], limit: int = 16) -> list[Fact]:
    chosen_projects = {f"proj:{p['id']}" for p in projects}
    keep = [f for f in facts if f.kind in ("experience", "formation") or f.id in chosen_projects]
    others = [f for f in facts if f.kind == "projet" and f.id not in chosen_projects and f.skills & offer_skills]
    others.sort(key=lambda f: -len(f.skills & offer_skills))
    certs = [f for f in facts if f.kind == "certification" and f.skills & offer_skills][:2]
    langs = [f for f in facts if f.kind == "langue"]
    return (keep + others[:2] + certs + langs)[: limit + len(langs)]
