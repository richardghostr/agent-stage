"""Score de compatibilité sur 100, explicable critère par critère.

Pondération (modifiable ici, documentée dans le README) :
  missions 30 · technique 30 · niveau d'études 10 · durée 10 · date de début 10 · lieu 10

Les critères éliminatoires sont évalués à part : une offre qui en enfreint un est classée
« Incompatible », quel que soit son score.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any

from . import extract as ex
from .profile import Evidence
from .skills import FAMILY_LABELS, find_skills, fold

WEIGHTS = {"missions": 30, "technique": 30, "niveau": 10, "duree": 10, "debut": 10, "lieu": 10}
LABELS = {
    "missions": "Missions",
    "technique": "Technique",
    "niveau": "Niveau d'études",
    "duree": "Durée",
    "debut": "Date de début",
    "lieu": "Lieu",
}

DATA_FAMILIES = {"data-science", "ia", "data-engineering", "analyse-viz"}
DATA_LANGS = {"Python", "SQL", "R", "Scala"}
# Compétences trop générales pour peser dans le score technique.
GENERIC = {"REST API", "Machine learning", "Tableaux de bord", "Statistiques", "Git"}
# Titres hors cible, sauf s'ils contiennent aussi un intitulé data/IA.
OFF_TARGET_TITLE = re.compile(
    r"(business develop|commercial|sales|vente|marketing(?! data)|comptab|account(ing|ant)|ressources humaines|\brh\b|recrutement|talent|"
    r"achat|supply chain|juridique|legal|communication|event|evenementiel|community manager|office manager|assistant(e)? de direction|"
    r"customer success|support client|ux|ui designer|graphi)"
)
CONTRACT_TERMS = {"alternance", "alternant", "apprentissage", "apprenti", "cdi", "cdd", "freelance", "v.i.e"}


@dataclass
class Criterion:
    key: str
    label: str
    points: float
    max: int
    reason: str


@dataclass
class Result:
    score: int
    category: str
    criteria: list[Criterion]
    eliminatory: list[str]
    matched: list[dict[str, str]] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _month(s: str) -> date:
    y, m, *_ = map(int, s.split("-"))
    return date(y, m, 1)


def score_missions(title: str, description: str, offer_skills, criteria: dict) -> Criterion:
    t = fold(title)
    targets = [fold(x) for x in criteria.get("intitules_cibles") or []]
    hit = next((x for x in targets if re.search(rf"(?<![a-z]){re.escape(x)}(?![a-z])", t)), None)
    families = set(criteria.get("familles_cibles") or DATA_FAMILIES)
    langs = set(criteria.get("langages_cibles") or DATA_LANGS)
    # Mots génériques du domaine visé (par défaut la data) : comptent à moitié sans intitulé précis.
    generic_words = criteria.get("mots_domaine") or ["data", "donnees", "ia", "ai", "ml", "analytics", "analyste", "analyst", "bi"]
    generic_data = re.search(r"(?<![a-z])(" + "|".join(re.escape(fold(w)) for w in generic_words) + r")(?![a-z])", t) if generic_words else None
    off_target = OFF_TARGET_TITLE.search(t)

    if hit:
        title_part, why = 1.0, f"intitulé ciblé dans le titre (« {hit} »)"
    elif generic_data and not off_target:
        title_part, why = 0.6, "titre lié à ton domaine, sans intitulé précis"
    elif generic_data:
        title_part, why = 0.3, "titre mêlant ton domaine et un métier hors cible"
    else:
        title_part, why = 0.0, "titre sans lien direct avec les intitulés que tu vises"
    if off_target and hit:
        title_part, why = 0.8, why + ", dans un contexte métier (" + off_target.group(0) + ")"

    data_skills = [s for s in offer_skills if s.family in families or s.name in langs]
    if offer_skills:
        body_part = 1.0 if len(data_skills) >= 4 else len(data_skills) / len(offer_skills)
        body_why = f"{len(data_skills)} technologie(s) de ton domaine sur {len(offer_skills)} citée(s)"
    else:
        body_part = 0.5 if title_part >= 0.6 else 0.2
        body_why = "aucune technologie citée"
    if not description.strip():
        body_part = title_part * 0.6
        body_why = "pas de description pour vérifier les missions"
    pts = WEIGHTS["missions"] * (0.6 * title_part + 0.4 * body_part)
    return Criterion("missions", LABELS["missions"], round(pts, 1), WEIGHTS["missions"], f"{why} ; {body_why}.")


def score_technique(offer_skills, ev: dict[str, Evidence]) -> tuple[Criterion, list[dict[str, str]], list[str]]:
    wanted = [s for s in offer_skills if s.name not in GENERIC]
    matched, missing = [], []
    total = 0.0
    for s in wanted:
        e = ev.get(s.name)
        if e:
            total += e.weight
            matched.append({"competence": s.name, "niveau": e.level, "preuve": e.summary})
        else:
            missing.append(s.name)
    if not wanted:
        return Criterion("technique", LABELS["technique"], WEIGHTS["technique"] * 0.5, WEIGHTS["technique"],
                         "aucune technologie précise demandée : score neutre."), matched, missing
    ratio = total / len(wanted)
    # Peu de technologies citées = peu d'information : on rapproche le score du neutre.
    confidence = min(1.0, len(wanted) / 4)
    ratio = 0.5 + (ratio - 0.5) * confidence
    reason = f"{len(matched)} sur {len(wanted)} technologies demandées figurent dans ton profil"
    if confidence < 1:
        reason += " (peu de technologies citées : score modéré)"
    if missing:
        reason += " ; absentes : " + ", ".join(missing[:6])
    return Criterion("technique", LABELS["technique"], round(WEIGHTS["technique"] * ratio, 1), WEIGHTS["technique"], reason + "."), matched, missing


def score_level(e: ex.Extracted, year: int | None) -> tuple[Criterion, list[str]]:
    w = WEIGHTS["niveau"]
    warn = []
    if not e.level:
        return Criterion("niveau", LABELS["niveau"], w * 0.8, w, "niveau non précisé."), warn
    lv = e.level.value
    if (year or 0) >= 5 and lv in ("M2/Bac+5", "fin d'études"):
        return Criterion("niveau", LABELS["niveau"], w, w, f"niveau demandé : {lv}, adapté à ta {year}e année ({e.level.evidence})."), warn
    if (year or 0) <= 3 and lv == "M1/Bac+4":
        return Criterion("niveau", LABELS["niveau"], w * 0.5, w, f"Bac+4 / M1 cité ; tu es en {year}e année ({e.level.evidence})."), warn
    if lv in ("M1/Bac+4", "césure"):
        return Criterion("niveau", LABELS["niveau"], w, w, f"niveau demandé : {lv} ({e.level.evidence})."), warn
    if lv == "Bac+3":
        return Criterion("niveau", LABELS["niveau"], w, w, "niveau Bac+3 demandé : ton niveau le couvre."), warn
    if not year:
        return Criterion("niveau", LABELS["niveau"], w * 0.6, w, f"niveau demandé : {lv} ; indique annee_etudes_post_bac dans ton profil pour le comparer."), warn
    if lv == "M2/Bac+5":
        pts = 0.6 if (year or 0) >= 4 else 0.3
        return Criterion("niveau", LABELS["niveau"], w * pts, w, f"Bac+5 / M2 cité ; tu es en {year or '?'}e année ({e.level.evidence})."), warn
    warn.append("Stage de fin d'études : souvent réservé aux élèves en dernière année. À vérifier avant de postuler.")
    return Criterion("niveau", LABELS["niveau"], w * 0.2, w, f"stage de fin d'études ({e.level.evidence})."), warn


def score_duration(e: ex.Extracted, crit: dict) -> tuple[Criterion, str | None]:
    w = WEIGHTS["duree"]
    lo, hi = crit.get("duree_min_mois", 4), crit.get("duree_max_mois", 6)
    if not e.duration:
        return Criterion("duree", LABELS["duree"], w * 0.5, w, "durée non précisée."), None
    a, b = e.duration.value
    label = f"{a} mois" if a == b else f"{a} à {b} mois"
    if b < lo:
        return Criterion("duree", LABELS["duree"], 0, w, f"{label}, sous ton minimum de {lo} mois."), f"Durée trop courte ({label} < {lo} mois)"
    if a > hi:
        return Criterion("duree", LABELS["duree"], 0, w, f"{label}, au-delà de {hi} mois."), f"Durée trop longue ({label} > {hi} mois)"
    return Criterion("duree", LABELS["duree"], w, w, f"{label}, compatible ({e.duration.evidence})."), None


def score_start(e: ex.Extracted, crit: dict, published: date | None, today: date) -> tuple[Criterion, str | None]:
    w = WEIGHTS["debut"]
    early = _month(crit.get("debut_au_plus_tot", "2027-04-01"))
    late = _month(crit.get("debut_au_plus_tard", "2027-06-30"))
    if not e.start:
        return Criterion("debut", LABELS["debut"], w * 0.5, w, "date de début non précisée."), None
    v = e.start.value
    if v == "asap":
        ref = published or today
        # Une offre « dès que possible » publiée peu avant ta disponibilité peut encore convenir.
        gap = (early.year - ref.year) * 12 + early.month - ref.month
        if gap <= 1:
            return Criterion("debut", LABELS["debut"], w * 0.8, w, "début dès que possible, proche de ta disponibilité."), None
        return Criterion("debut", LABELS["debut"], w * 0.2, w, f"début dès que possible, alors que tu es disponible en {early:%m/%Y} ({e.start.evidence})."), None
    if re.fullmatch(r"20\d\d", v):
        y = int(v)
        if y < early.year:
            return Criterion("debut", LABELS["debut"], 0, w, f"stage {y}, avant ta disponibilité."), f"Début en {y}, avant {early:%m/%Y}"
        if y > late.year:
            return Criterion("debut", LABELS["debut"], 0, w, f"stage {y}, après ta fenêtre."), f"Début en {y}, après {late:%m/%Y}"
        return Criterion("debut", LABELS["debut"], w * 0.7, w, f"année {y} indiquée, mois inconnu."), None
    d = _month(v)
    if d < early:
        return Criterion("debut", LABELS["debut"], 0, w, f"début {d:%m/%Y}, avant ta disponibilité ({e.start.evidence})."), f"Début {d:%m/%Y}, avant {early:%m/%Y}"
    if d > late:
        return Criterion("debut", LABELS["debut"], 0, w, f"début {d:%m/%Y}, après ta fenêtre ({e.start.evidence})."), f"Début {d:%m/%Y}, après {late:%m/%Y}"
    return Criterion("debut", LABELS["debut"], w, w, f"début {d:%m/%Y}, dans ta fenêtre."), None


def score_location(e: ex.Extracted, crit: dict) -> tuple[Criterion, str | None]:
    w = WEIGHTS["lieu"]
    v = e.location.value if e.location else "inconnu"
    full_remote = e.remote and e.remote.value == "complet"
    if v == "zone":
        return Criterion("lieu", LABELS["lieu"], w, w, f"dans ta zone : {e.location.evidence}."), None
    if v == "france-remote" or (full_remote and crit.get("teletravail_complet_accepte", True)):
        return Criterion("lieu", LABELS["lieu"], w * 0.9, w, "télétravail complet possible."), None
    if v == "hors-zone":
        zones = ", ".join(z["nom"] for z in ex.zone_specs(crit.get("zones")))
        return Criterion("lieu", LABELS["lieu"], 0, w, f"hors de ta zone ({zones}) : {e.location.evidence}."), f"Lieu hors zone : {e.location.evidence.removeprefix('lieu : ')}"
    return Criterion("lieu", LABELS["lieu"], w * 0.5, w, "lieu non précisé."), None


def crit_zones(criteria: dict):
    return criteria.get("zones") or ["Île-de-France"]


def category_of(score: int, eliminatory: list[str], has_description: bool, missions_ratio: float = 1.0) -> str:
    if eliminatory:
        return "Incompatible"
    if score >= 75:
        cat = "Très pertinente"
    elif score >= 60:
        cat = "Pertinente"
    elif score >= 45:
        cat = "À examiner"
    else:
        cat = "Peu pertinente"
    # Des missions hors de ton domaine ne sont pas rattrapées par la durée ou le lieu.
    if missions_ratio < 0.45 and cat in ("Très pertinente", "Pertinente", "À examiner"):
        cat = "Peu pertinente"
    # Sans description, on ne peut pas affirmer qu'une offre est très pertinente.
    if not has_description and cat in ("Très pertinente", "Pertinente"):
        cat = "À examiner"
    return cat


def evaluate(
    *,
    title: str,
    description: str,
    location_raw: str | None,
    contract_hint: str | None,
    remote_hint: str | None,
    company: str | None,
    published: date | None,
    criteria: dict,
    ev: dict[str, Evidence],
    study_year: int | None,
    today: date | None = None,
) -> tuple[Result, ex.Extracted]:
    today = today or date.today()
    e = ex.extract(title, description, location_raw, contract_hint, remote_hint, crit_zones(criteria))
    offer_skills = find_skills(f"{title}\n{description}")
    elim: list[str] = []
    warnings = list(e.warnings)

    # Contrat : celui (ou ceux) que tu cherches, réglé par « contrat » dans les critères.
    wanted_types = criteria.get("contrat") or "stage"
    wanted_types = [wanted_types] if isinstance(wanted_types, str) else list(wanted_types)
    title_types = {name for name, pat in ex.CONTRACT_PATTERNS if pat.search(fold(title))}
    contract_ok = bool(e.contract and (e.contract.value in wanted_types or title_types & set(wanted_types)))
    if e.contract and not contract_ok:
        elim.append(f"Contrat {e.contract.value}, pas {' ou '.join(wanted_types)} ({e.contract.evidence})")
    elif not e.contract:
        warnings.append(f"Type de contrat non précisé : vérifier qu'il s'agit bien d'un contrat {' ou '.join(wanted_types)}.")
    # Termes exclus dans le titre
    ft = fold(title)
    is_stage_title = bool(contract_ok and e.contract.evidence.startswith("titre"))
    for term in criteria.get("termes_exclus_titre") or []:
        if is_stage_title and term in CONTRACT_TERMS:
            continue
        if re.search(rf"(?<![a-z]){re.escape(fold(term))}(?![a-z])", ft):
            elim.append(f"Terme exclu dans le titre : « {term} »")
    # Entreprises exclues
    excluded = [fold(c) for c in (criteria.get("preferences") or {}).get("entreprises_exclues") or []]
    if company and fold(company) in excluded:
        elim.append(f"Entreprise exclue : {company}")
    # Langue étrangère exigée
    if e.foreign_language:
        elim.append(f"Langue exigée hors de ton profil : « {e.foreign_language.value} »")

    crits: list[Criterion] = []
    crits.append(score_missions(title, description, offer_skills, criteria))
    tech, matched, missing = score_technique(offer_skills, ev)
    crits.append(tech)
    lvl, lvl_warn = score_level(e, study_year)
    crits.append(lvl)
    warnings += lvl_warn
    for fn in (score_duration, score_location):
        c, el = fn(e, criteria)
        crits.append(c)
        if el:
            elim.append(el)
    c, el = score_start(e, criteria, published, today)
    crits.insert(4, c)
    if el:
        elim.append(el)

    score = round(sum(c.points for c in crits))
    prio = [fold(c) for c in (criteria.get("preferences") or {}).get("entreprises_prioritaires") or []]
    if company and fold(company) in prio:
        score = min(100, score + 5)
        warnings.append("Entreprise prioritaire : +5 points.")
    missions = crits[0]
    if missions.points / missions.max < 0.45 and score > 44:
        score = 44
        warnings.append("Missions éloignées de ton domaine : score plafonné à 44, quels que soient la durée, la date ou le lieu.")
    cat = category_of(score, elim, e.has_description, missions.points / missions.max)

    unknown = [c.label.lower() for c in crits if "non précis" in c.reason]
    strong = [c.label.lower() for c in crits if c.points >= c.max * 0.9]
    weak = [c.label.lower() for c in crits if c.points <= c.max * 0.4]
    if elim:
        summary = "Incompatible : " + elim[0] + "."
    else:
        summary = f"{score}/100. Points forts : {', '.join(strong) or 'aucun'}. Points faibles : {', '.join(weak) or 'aucun'}."
        if unknown:
            summary += f" Non précisé dans l'annonce : {', '.join(unknown)}."
    return Result(score, cat, crits, elim, matched, missing, warnings, summary), e


def families_of(skills: list[str]) -> list[str]:
    from .skills import SKILL_BY_NAME

    fams = []
    for s in skills:
        f = SKILL_BY_NAME[s].family if s in SKILL_BY_NAME else None
        if f and FAMILY_LABELS[f] not in fams:
            fams.append(FAMILY_LABELS[f])
    return fams
