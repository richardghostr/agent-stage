"""Contrôle anti-invention d'un texte généré (lettre, e-mail, réponses).

On ne fait pas confiance au modèle : chaque chiffre et chaque technologie cités doivent
se retrouver dans ton profil (ou, pour les éléments de l'entreprise, dans l'annonce).
Les écarts sont signalés ; c'est toi qui tranches avant tout envoi.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from ..skills import find_skills, fold

NUM = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)(\s?%)?")
BOASTS = re.compile(
    r"\b(expert|expertise|maitrise parfaite|parfaite maitrise|parfaitement|ans d'experience|years of experience|"
    r"senior|leader reconnu|specialiste reconnu|tous les outils|n'importe quel)\b"
)


@dataclass
class Flag:
    level: str  # « erreur » : à corriger ; « attention » : à relire
    message: str

    def to_dict(self) -> dict:
        return asdict(self)


def _numbers(text: str) -> set[str]:
    return {m.group(1).replace(",", ".") for m in NUM.finditer(text)}


def check(text: str, *, allowed_corpus: str, offer_text: str, evidence: dict, company: str | None,
          team_projects_used: list[str], min_words: int = 0, max_words: int = 10_000) -> list[Flag]:
    flags: list[Flag] = []
    allowed_numbers = _numbers(allowed_corpus) | _numbers(offer_text) | {str(y) for y in range(2019, 2031)}
    for n in sorted(_numbers(text) - allowed_numbers, key=float):
        flags.append(Flag("erreur", f"Le chiffre « {n} » ne figure ni dans ton profil ni dans l'annonce : à retirer ou à justifier."))

    offer_skills = {s.name for s in find_skills(offer_text)}
    profile_skills = {s.name for s in find_skills(allowed_corpus)}  # cité quelque part dans ton profil
    for s in find_skills(text):
        if s.name in evidence or s.name in profile_skills:
            continue
        if s.name in offer_skills:
            flags.append(Flag("attention", f"« {s.name} » vient de l'annonce et n'est pas dans ton profil : la lettre ne doit pas laisser croire que tu le pratiques."))
        else:
            flags.append(Flag("erreur", f"« {s.name} » n'apparaît ni dans ton profil ni dans l'annonce."))

    m = BOASTS.search(fold(text))
    if m:
        flags.append(Flag("attention", f"Formulation à vérifier : « {m.group(0)} » (risque de survendre)."))
    for title in team_projects_used:
        flags.append(Flag("attention", f"« {title} » est un projet d'équipe : vérifie que le texte décrit bien ta part, pas tout le projet."))
    if company and fold(company).split()[0] not in fold(text):
        flags.append(Flag("attention", f"Le nom de l'entreprise ({company}) n'apparaît pas : le texte risque de paraître générique."))
    words = len(text.split())
    if words < min_words:
        flags.append(Flag("attention", f"Texte court ({words} mots)."))
    if words > max_words:
        flags.append(Flag("attention", f"Texte long ({words} mots) : un recruteur lit vite."))
    return flags
