"""Passage entre le profil (YAML) et le grand formulaire de l'application.

Le formulaire couvre tout ce qu'un candidat remplit d'habitude. Les champs avancés qu'il
n'affiche pas sont conservés tels quels (champ caché « _extra » par élément de liste).
"""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

from .skills import fold

FORM_ITEM_FIELDS = {
    "formation": ["ecole", "ecole_courte", "lieu", "periode_cv", "diplome", "cours", "annee_etudes_post_bac", "diplome_prevu"],
    "experiences": ["poste", "entreprise", "lieu", "periode_cv", "type", "technologies", "puces_cv"],
    "projets": ["titre", "contexte", "travail_en_equipe", "contribution_personnelle", "resume", "resultat", "chiffre_cle",
                "technologies", "puces_cv", "depot"],
    "certifications": ["organisme", "titre", "date", "lien"],
}
LIST_FIELDS = {"cours", "technologies"}  # saisis séparés par des virgules
LINE_FIELDS = {"puces_cv"}  # une ligne = un élément
PREFIX = {"formation": "form", "experiences": "exp", "projets": "proj", "certifications": "cert"}
EXAMPLE_EMAIL = "camille.martin@example.com"

DOMAINS = {
    "data": {
        "label": "Data et intelligence artificielle",
        "familles_cibles": ["data-science", "ia", "data-engineering", "analyse-viz"],
        "langages_cibles": ["Python", "SQL", "R", "Scala"],
        "mots_domaine": ["data", "donnees", "ia", "ai", "ml", "analytics", "analyste", "analyst", "bi"],
        "intitules": ["data scientist", "data analyst", "data engineer", "analytics engineer", "machine learning", "ml engineer",
                      "ai engineer", "ingénieur ia", "ingénieur data", "intelligence artificielle", "data science", "business intelligence"],
    },
    "dev": {
        "label": "Développement logiciel et web",
        "familles_cibles": ["dev-ops", "langage", "cloud"],
        "langages_cibles": ["JavaScript", "TypeScript", "Java", "Python", "PHP", "C#", "C++", "Go"],
        "mots_domaine": ["developpeur", "developpeuse", "developer", "software", "logiciel", "web", "fullstack", "full stack", "backend", "frontend", "devops"],
        "intitules": ["développeur", "développeuse", "developer", "full stack", "fullstack", "backend", "frontend", "front-end", "back-end",
                      "software engineer", "ingénieur logiciel", "devops", "web"],
    },
    "autre": {"label": "Autre (je règle moi-même)"},
}


def blank_profile() -> dict[str, Any]:
    return {
        "identite": {"prenom": "", "nom": "", "statut": "", "email": "", "telephone": "", "ville": "", "linkedin": None,
                     "github": None, "portfolio": None},
        "recherche": {"type": "stage", "intitule_par_defaut": "", "disponibilite": None, "disponibilite_texte": None,
                      "duree_texte": None, "mobilite": ""},
        "formation": [], "experiences": [], "projets": [], "certifications": [], "langues": [],
        "competences_cv": {}, "soft_skills": [], "centres_interet": [],
        "cv": {"profil": "", "email_cv": None, "langues_cv": None, "certifications_cv": None},
        "niveaux_declares": {}, "motivation": {"message_personnel": ""},
        "reponses_formulaires": {"autorise_a_travailler_en_france": None, "convention_de_stage_possible": None,
                                 "gratification_souhaitee": None, "comment_avez_vous_connu_l_offre": None},
        "lettre_base": "",
    }


def is_example_or_empty(p: dict[str, Any] | None) -> bool:
    ident = (p or {}).get("identite") or {}
    return not ident.get("prenom") or ident.get("email") == EXAMPLE_EMAIL


def slugify(text: str) -> str:
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:50] or "projet"


def _clean(v: Any) -> Any:
    if isinstance(v, str):
        v = v.strip()
        return v or None
    return v


def merge_import(base: dict[str, Any], imported: dict[str, Any], replace_lists: bool) -> dict[str, Any]:
    """Ajoute au profil ce que l'import a trouvé, sans écraser ce qui est déjà rempli."""
    out = json.loads(json.dumps(base, default=str))
    for sect in ("identite", "recherche", "cv"):
        for k, v in (imported.get(sect) or {}).items():
            if v and not (out.get(sect) or {}).get(k):
                out.setdefault(sect, {})[k] = v
    for sect in ("formation", "experiences", "projets", "langues", "soft_skills", "centres_interet"):
        if imported.get(sect) and (replace_lists or not out.get(sect)):
            out[sect] = imported[sect]
    if imported.get("competences_cv") and (replace_lists or not out.get("competences_cv")):
        out["competences_cv"] = imported["competences_cv"]
    return out


# ---------- Profil -> formulaire ----------

def to_form(p: dict[str, Any], crit: dict[str, Any] | None = None) -> dict[str, Any]:
    """Valeurs prêtes à afficher (listes jointes, lignes, éléments répétés)."""
    def item_view(sect: str, item: dict[str, Any]) -> dict[str, Any]:
        view = {}
        for f in FORM_ITEM_FIELDS[sect]:
            v = item.get(f)
            if f in LIST_FIELDS:
                v = ", ".join(map(str, v or []))
            elif f in LINE_FIELDS:
                v = "\n".join(map(str, v or []))
            view[f] = "" if v is None else v
        if sect == "formation":
            view["ecole"] = item.get("nom_cv") or item.get("ecole") or ""
        if sect == "experiences" and not view["puces_cv"] and item.get("realisations"):
            view["puces_cv"] = "\n".join(item["realisations"])
        extra = {k: v for k, v in item.items() if k not in FORM_ITEM_FIELDS[sect]}
        view["_extra"] = json.dumps(extra, ensure_ascii=False, default=str) if extra else ""
        return view

    crit = crit or {}
    zones = crit.get("zones") or ["Île-de-France"]
    first = zones[0] if zones else "Île-de-France"
    zone_idf = isinstance(first, str) and fold(first).replace(" ", "-") == "ile-de-france"
    zone_custom = first if isinstance(first, dict) else {"nom": first, "lieux": [first], "codes_postaux": []}
    contrat = crit.get("contrat") or "stage"
    contrat = "les deux" if isinstance(contrat, list) and len(contrat) > 1 else (contrat[0] if isinstance(contrat, list) else contrat)
    domain = next((k for k, d in DOMAINS.items() if d.get("familles_cibles") == crit.get("familles_cibles")), "autre") if crit.get("familles_cibles") else "data"
    return {
        "p": p,
        "items": {sect: [item_view(sect, x) for x in p.get(sect) or []] for sect in FORM_ITEM_FIELDS},
        "competences": "\n".join(f"{k} : {', '.join(v)}" for k, v in (p.get("competences_cv") or {}).items()),
        "langues": "\n".join(f"{l.get('langue')} : {l.get('niveau') or ''}".rstrip(" :") for l in p.get("langues") or []),
        "soft_skills": ", ".join(p.get("soft_skills") or []),
        "centres_interet": ", ".join(p.get("centres_interet") or []),
        "crit": {
            "contrat": contrat, "duree_min": crit.get("duree_min_mois", 4), "duree_max": crit.get("duree_max_mois", 6),
            "debut_min": crit.get("debut_au_plus_tot", ""), "debut_max": crit.get("debut_au_plus_tard", ""),
            "zone_idf": zone_idf, "zone_nom": "" if zone_idf else zone_custom.get("nom", ""),
            "zone_lieux": "" if zone_idf else ", ".join(zone_custom.get("lieux") or []),
            "zone_codes": "" if zone_idf else ", ".join(zone_custom.get("codes_postaux") or []),
            "domaine": domain, "intitules": "\n".join(crit.get("intitules_cibles") or DOMAINS["data"]["intitules"]),
            "teletravail": crit.get("teletravail_complet_accepte", True),
        },
        "domains": DOMAINS,
    }


# ---------- Formulaire -> profil ----------

def _split_list(v: str) -> list[str]:
    return [x.strip() for x in re.split(r"[,;\n]", v or "") if x.strip()]


def _split_lines(v: str) -> list[str]:
    return [re.sub(r"^\s*[-•*–—]\s*", "", x).strip() for x in (v or "").splitlines() if x.strip()]


def from_form(form, base: dict[str, Any]) -> dict[str, Any]:
    """Construit le profil à partir du formulaire, en gardant les champs avancés de « base »."""
    g = lambda k: (form.get(k) or "")  # noqa: E731
    p = json.loads(json.dumps(base or blank_profile(), default=str))
    for k in ("prenom", "nom", "statut", "email", "telephone", "ville", "linkedin", "github", "portfolio"):
        p.setdefault("identite", {})[k] = _clean(g(f"identite.{k}"))
    r = p.setdefault("recherche", {})
    for k in ("type", "intitule_par_defaut", "duree_texte", "mobilite"):
        r[k] = _clean(g(f"recherche.{k}"))
    dispo = _clean(g("recherche.disponibilite"))  # champ <input type="month"> : AAAA-MM
    r["disponibilite"] = dispo
    from .profile import month_text
    r["disponibilite_texte"] = month_text(dispo) if dispo else None

    for sect, fields in FORM_ITEM_FIELDS.items():
        prefix = PREFIX[sect]
        idx = sorted({int(m.group(1)) for k in form.keys() if (m := re.match(rf"{prefix}-(\d+)-", k))})
        items = []
        for i in idx:
            item: dict[str, Any] = {}
            extra = g(f"{prefix}-{i}-_extra")
            if extra:
                try:
                    item.update(json.loads(extra))
                except ValueError:
                    pass
            for f in fields:
                raw = g(f"{prefix}-{i}-{f}")
                if f in LIST_FIELDS:
                    item[f] = _split_list(raw)
                elif f in LINE_FIELDS:
                    item[f] = _split_lines(raw)
                elif f == "travail_en_equipe":
                    item[f] = raw == "on"
                elif f == "annee_etudes_post_bac":
                    item[f] = int(raw) if raw.strip().isdigit() else None
                else:
                    item[f] = _clean(raw)
            key = {"formation": "ecole", "experiences": "poste", "projets": "titre", "certifications": "titre"}[sect]
            if not item.get(key) and not (sect == "experiences" and item.get("entreprise")):
                continue
            if sect == "formation":
                item["nom_cv"] = item.get("ecole")  # le formulaire montre le nom tel qu'affiché sur le CV
                if not item.get("ecole_courte"):
                    item["ecole_courte"] = re.split(r",| – | - ", item.get("ecole") or "")[0].strip()
            if sect == "experiences":
                if item.get("puces_cv"):
                    item.pop("realisations", None)
                if not item.get("type"):
                    item["type"] = "stage"
            if sect == "projets":
                item.setdefault("id", slugify(item.get("titre", "")))
                if not item.get("id"):
                    item["id"] = slugify(item.get("titre", ""))
            items.append(item)
        if sect == "projets":  # identifiants uniques
            seen: set[str] = set()
            for it in items:
                base_id, n = it["id"], 2
                while it["id"] in seen:
                    it["id"] = f"{base_id}-{n}"
                    n += 1
                seen.add(it["id"])
        p[sect] = items

    comps: dict[str, list[str]] = {}
    for line in (g("competences") or "").splitlines():
        if not line.strip():
            continue
        cat, sep, rest = line.partition(":")
        if not sep:
            cat, rest = "Compétences", line
        vals = _split_list(rest)
        if vals:
            comps.setdefault(cat.strip(), []).extend(vals)
    p["competences_cv"] = comps
    langs = []
    for line in (g("langues") or "").splitlines():
        if line.strip():
            lang, _, lvl = line.partition(":")
            langs.append({"langue": lang.strip(), "niveau": lvl.strip() or None})
    p["langues"] = langs
    p["soft_skills"] = _split_list(g("soft_skills"))
    p["centres_interet"] = _split_list(g("centres_interet"))
    cv = p.setdefault("cv", {})
    cv["profil"] = _clean(g("cv.profil"))
    cv["email_cv"] = _clean(g("cv.email_cv"))
    cv["utiliser_original"] = g("cv.utiliser_original") == "on"
    p.setdefault("motivation", {})["message_personnel"] = _clean(g("motivation.message_personnel"))
    rep = p.setdefault("reponses_formulaires", {})
    for k in ("autorise_a_travailler_en_france", "convention_de_stage_possible", "gratification_souhaitee", "comment_avez_vous_connu_l_offre"):
        rep[k] = _clean(g(f"rep.{k}"))
    p["lettre_base"] = (g("lettre_base") or "").strip() or None
    if form.get("documents.cv_original"):
        p.setdefault("documents", {})["cv_original"] = g("documents.cv_original")
    return p


def criteria_from_form(form, crit: dict[str, Any]) -> dict[str, Any]:
    """Partie « Ce que je cherche » du parcours d'inscription -> critères."""
    g = lambda k: (form.get(k) or "").strip()  # noqa: E731
    c = dict(crit or {})
    rtype = g("recherche.type")
    contrat = g("crit.contrat") or {"alternance": "alternance", "stage ou alternance": "les deux"}.get(rtype, "stage")
    c["contrat"] = ["stage", "alternance"] if contrat == "les deux" else contrat
    exclus = [t for t in c.get("termes_exclus_titre") or ["alternance", "alternant", "apprentissage", "apprenti", "cdi", "cdd", "freelance", "v.i.e"]]
    if contrat in ("alternance", "les deux"):
        exclus = [t for t in exclus if t not in ("alternance", "alternant", "apprentissage", "apprenti")]
    c["termes_exclus_titre"] = exclus
    for key, field in (("duree_min_mois", "crit.duree_min"), ("duree_max_mois", "crit.duree_max")):
        if g(field).isdigit():
            c[key] = int(g(field))
    for key, field in (("debut_au_plus_tot", "crit.debut_min"), ("debut_au_plus_tard", "crit.debut_max")):
        if g(field):
            c[key] = g(field)
    if g("crit.zone") == "idf":
        c["zones"] = ["Île-de-France"]
    elif g("crit.zone_nom") or g("crit.zone_lieux"):
        lieux = _split_list(g("crit.zone_lieux")) or [g("crit.zone_nom")]
        c["zones"] = [{"nom": g("crit.zone_nom") or lieux[0], "lieux": lieux,
                       "codes_postaux": [x for x in _split_list(g("crit.zone_codes")) if x.isdigit()]}]
    c["teletravail_complet_accepte"] = g("crit.teletravail") == "on"
    dom = DOMAINS.get(g("crit.domaine"))
    if dom and "familles_cibles" in dom:
        for k in ("familles_cibles", "langages_cibles", "mots_domaine"):
            c[k] = dom[k]
    intitules = [x.strip() for x in g("crit.intitules").splitlines() if x.strip()]
    c["intitules_cibles"] = intitules or (dom or {}).get("intitules") or c.get("intitules_cibles") or []
    c.setdefault("preferences", {"entreprises_prioritaires": [], "entreprises_exclues": [], "secteurs_prioritaires": []})
    return c


def completeness(p: dict[str, Any]) -> tuple[int, list[tuple[str, str, str]]]:
    """Pourcentage de profil rempli et conseils concrets : [(ce qui manque, pourquoi ça compte, ancre)]."""
    ident, rech = p.get("identite") or {}, p.get("recherche") or {}
    rep = p.get("reponses_formulaires") or {}
    projets = p.get("projets") or []
    checks = [
        (bool(ident.get("prenom") and ident.get("nom") and ident.get("email")), "Ton nom et ton e-mail", "obligatoires partout", "s-moi"),
        (bool(ident.get("telephone")), "Ton téléphone", "demandé par presque tous les formulaires", "s-moi"),
        (bool(ident.get("linkedin") or ident.get("github") or ident.get("portfolio")), "Un lien LinkedIn, GitHub ou portfolio", "les recruteurs cliquent", "s-moi"),
        (bool(rech.get("intitule_par_defaut")), "Le poste que tu vises", "devient le titre de ton CV", "s-recherche"),
        (bool(rech.get("disponibilite")), "Ta date de disponibilité", "comparée au début de chaque offre", "s-recherche"),
        (any(f.get("diplome") for f in p.get("formation") or []), "Ta formation et ton diplôme", "pèse dans le score de niveau", "s-formation"),
        (bool(p.get("experiences")) or len(projets) >= 2, "Une expérience ou au moins deux projets", "la matière de ta lettre", "s-experiences"),
        (any(pr.get("technologies") for pr in projets), "Les technologies de tes projets", "servent à choisir les projets mis en avant", "s-projets"),
        (any(pr.get("resultat") for pr in projets), "Un résultat chiffré sur un projet", "ce qui rend une lettre convaincante", "s-projets"),
        (bool(p.get("competences_cv")), "Tes compétences", "comparées à chaque offre", "s-competences"),
        (bool(p.get("langues")), "Tes langues", "souvent demandées", "s-competences"),
        (bool((p.get("cv") or {}).get("profil")), "Le paragraphe « Profil » de ton CV", "trois lignes en haut du CV", "s-documents"),
        (bool(p.get("lettre_base")), "Ta lettre de motivation de base", "l'agent garde ton style", "s-documents"),
        (all(rep.get(k) for k in ("autorise_a_travailler_en_france", "convention_de_stage_possible", "gratification_souhaitee")),
         "Les questions fréquentes des formulaires", "sinon l'envoi automatique s'arrête", "s-questions"),
    ]
    done = sum(1 for ok, *_ in checks if ok)
    return round(100 * done / len(checks)), [(label, why, anchor) for ok, label, why, anchor in checks if not ok]
