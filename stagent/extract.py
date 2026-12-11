"""Extraction des informations utiles d'une annonce : contrat, durée, date de début, niveau, lieu.

Tout est fait par règles lisibles, sans modèle de langage : chaque valeur extraite garde
l'extrait de texte qui l'a justifiée, pour que le score reste vérifiable.
Une information introuvable reste « None » : elle n'est jamais devinée.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import date

from .skills import fold

MONTHS = {
    "janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6, "juillet": 7,
    "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11, "decembre": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7,
    "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "janv": 1, "fev": 2, "fevr": 2, "avr": 4, "juil": 7, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9,
}
_MONTH_RE = "|".join(sorted(MONTHS, key=len, reverse=True))

IDF_PLACES = [
    "ile-de-france", "ile de france", "idf", "paris", "la defense", "puteaux", "courbevoie", "nanterre",
    "boulogne", "issy", "levallois", "neuilly", "saint-denis", "saint denis", "saint-ouen", "montrouge",
    "malakoff", "massy", "saclay", "palaiseau", "orsay", "versailles", "velizy", "rueil", "clichy", "ivry",
    "montreuil", "guyancourt", "saint-quentin-en-yvelines", "cergy", "evry", "marne-la-vallee", "noisy",
    "roissy", "orly", "chatillon", "gentilly", "vincennes", "pantin", "arcueil", "plessis-robinson", "meudon",
    "sevres", "suresnes", "clamart", "antony", "rungis", "creteil", "colombes", "gennevilliers", "asnieres",
    "bobigny", "aubervilliers", "fontenay", "charenton", "chatou", "saint-cloud", "saint-germain-en-laye",
    "les ulis", "gif-sur-yvette", "trappes", "poissy", "melun", "meaux", "le kremlin-bicetre", "villejuif",
]
IDF_POSTCODE = re.compile(r"\b(75|77|78|91|92|93|94|95)\d{3}\b")
FRANCE_WORDS = ["france", "fr", "remote", "teletravail"]

FOREIGN_LANG = re.compile(
    r"\b(allemand|german|espagnol|spanish|italien|italian|neerlandais|dutch|japonais|japanese|mandarin|portugais|portuguese|arabe|arabic)\b"
    r"[^.\n]{0,40}\b(courant|fluent|natif|native|bilingue|bilingual|required|obligatoire|exige|indispensable)\b"
    r"|\b(courant|fluent|native|natif|bilingue)\b[^.\n]{0,15}\b(allemand|german|espagnol|spanish|italien|italian|neerlandais|dutch|japonais|japanese|portugais|portuguese)\b"
)


@dataclass
class Found:
    value: object
    evidence: str


@dataclass
class Extracted:
    contract: Found | None = None
    duration: Found | None = None  # value = (min_mois, max_mois)
    start: Found | None = None  # value = "AAAA-MM", "AAAA", "asap"
    level: Found | None = None  # value = "fin d'études" | "M1/Bac+4" | "Bac+3" | "césure"
    location: Found | None = None  # value = "idf" | "france-remote" | "hors-idf" | "inconnu"
    remote: Found | None = None  # value = "complet" | "hybride"
    foreign_language: Found | None = None
    language: str = "fr"
    has_description: bool = False
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _snippet(text: str, m: re.Match, width: int = 35) -> str:
    a, b = max(0, m.start() - width), min(len(text), m.end() + width)
    return ("…" if a else "") + text[a:b].replace("\n", " ").strip() + ("…" if b < len(text) else "")


CONTRACT_PATTERNS = [
    ("alternance", re.compile(r"\b(alternance|alternant|apprentissage|apprenti|work[- ]study|apprenticeship)\b")),
    ("VIE", re.compile(r"\b(v\.?i\.?e\.?|volontariat international)\b")),
    ("CDI", re.compile(r"\b(cdi|permanent contract|full[- ]time permanent)\b")),
    ("CDD", re.compile(r"\b(cdd|fixed[- ]term)\b")),
    ("freelance", re.compile(r"\b(freelance|independant|contractor)\b")),
    ("stage", re.compile(r"\b(stage|stagiaire|internship|intern|interns|trainee|stage de fin d'etudes|graduate internship)\b")),
]


def contract(title: str, structured: str | None, description: str) -> Found | None:
    """Type de contrat. Le titre et les champs structurés priment : une description de stage
    cite souvent « CDI » (perspective d'embauche) sans que l'offre en soit un."""
    for zone, label in ((title, "titre"), (structured or "", "champ de la plateforme")):
        z = fold(zone)
        hits = [name for name, pat in CONTRACT_PATTERNS if pat.search(z)]
        if hits:
            # « Stage ou alternance » : l'offre reste ouverte en stage.
            name = "stage" if "stage" in hits else hits[0]
            return Found(name, f"{label} : « {zone.strip()[:80]} »")
    d = fold(description[:3000])
    for name, pat in reversed(CONTRACT_PATTERNS):  # stage d'abord dans la description
        m = pat.search(d)
        if m:
            return Found(name, "description : " + _snippet(description[:3000], m))
    return None


_DUR_RANGE = re.compile(r"(\d{1,2})\s*(?:a|-|–|to|ou|or)\s*(\d{1,2})\s*(?:mois|months?)\b")
_DUR_ONE = re.compile(r"(\d{1,2})\s*(?:-\s*)?(?:mois|months?|month)\b")
_DUR_CONTEXT = re.compile(r"(duree|duration|stage|internship|intern|periode|length|pendant|during|for)")


def duration(text: str) -> Found | None:
    t = fold(text)
    candidates: list[tuple[int, tuple[int, int], re.Match]] = []
    for m in _DUR_RANGE.finditer(t):
        a, b = int(m.group(1)), int(m.group(2))
        if 1 <= a <= 36 and a <= b <= 36:
            candidates.append((m.start(), (a, b), m))
    covered = [(m.start(), m.end()) for _, _, m in candidates]
    for m in _DUR_ONE.finditer(t):
        if any(a <= m.start() < b for a, b in covered):
            continue
        n = int(m.group(1))
        if not 1 <= n <= 36:
            continue
        before = t[max(0, m.start() - 60):m.start()]
        if re.search(r"(il y a|ago|experience|depuis|since|anciennete|tous les|every|dans les)\s*$", before[-25:]):
            continue
        candidates.append((m.start(), (n, n), m))
    if not candidates:
        return None
    # Préférer une mention proche de « durée / stage / internship ».
    def rank(c):
        pos, _, m = c
        ctx = t[max(0, pos - 60):m.end() + 20]
        return (0 if _DUR_CONTEXT.search(ctx) else 1, pos)

    pos, value, m = sorted(candidates, key=rank)[0]
    return Found(value, _snippet(text, m))


_START_CTX = r"(?:debut|demarrage|start(?:ing)?|a partir d[eu]|a compter d[eu]|des|from|des le mois d[e']|en|in|commencant|begin(?:ning)?|disponible)"
_START_MONTH = re.compile(rf"{_START_CTX}\s*:?\s*(?:le\s+|en\s+|du\s+mois\s+d[e']\s*|of\s+)?(?:\d{{1,2}}(?:er)?\s+)?({_MONTH_RE})\.?\s*(20\d\d)")
_MONTH_YEAR = re.compile(rf"\b({_MONTH_RE})\.?\s*(20\d\d)\b")
_ASAP = re.compile(r"\b(asap|des que possible|as soon as possible|immediatement|immediate start|au plus vite|des maintenant)\b")
_NUM_DATE = re.compile(r"(?:debut|start|a partir du|des le)\s*:?\s*(?:le\s+)?(\d{1,2})/(\d{1,2})/(20\d\d)")
_YEAR_IN_TITLE = re.compile(r"\b(?:stage|internship|intern)\b[^\n]{0,30}\b(20\d\d)\b|\b(20\d\d)\b[^\n]{0,30}\b(?:stage|internship|intern)\b")


def start(title: str, text: str) -> Found | None:
    t = fold(text)
    m = _NUM_DATE.search(t)
    if m:
        return Found(f"{m.group(3)}-{int(m.group(2)):02d}", _snippet(text, m))
    m = _START_MONTH.search(t)
    if m:
        return Found(f"{m.group(2)}-{MONTHS[m.group(1)]:02d}", _snippet(text, m))
    m = _ASAP.search(t)
    if m:
        return Found("asap", _snippet(text, m))
    # Un mois + année cité près de « stage », sans mot de début explicite.
    for m in _MONTH_YEAR.finditer(t):
        ctx = t[max(0, m.start() - 80):m.end() + 40]
        if re.search(r"(stage|internship|intern|poste|position)", ctx):
            return Found(f"{m.group(2)}-{MONTHS[m.group(1)]:02d}", _snippet(text, m))
    m = _YEAR_IN_TITLE.search(fold(title))
    if m:
        return Found(m.group(1) or m.group(2), f"titre : « {title.strip()[:80]} »")
    return None


LEVEL_PATTERNS = [
    ("fin d'études", re.compile(r"(stage de fin d'etudes|fin d'etudes|end[- ]of[- ]studies|final[- ]year|derniere annee|last year of (?:your )?studies|graduation internship|pfe\b)")),
    ("césure", re.compile(r"(cesure|gap year)")),
    ("M1/Bac+4", re.compile(r"(bac\s*\+\s*4|\bm1\b|master 1|4(?:e|eme|th) annee|4th[- ]year|first year of (?:a )?master)")),
    ("M2/Bac+5", re.compile(r"(bac\s*\+\s*5|\bm2\b|master 2|5(?:e|eme|th) annee|5th[- ]year|ecole d'ingenieur.{0,30}derniere|second year of (?:a )?master)")),
    ("Bac+3", re.compile(r"(bac\s*\+\s*3|licence 3|\bl3\b|bachelor)")),
]


def level(text: str) -> Found | None:
    t = fold(text)
    hits = []
    for name, pat in LEVEL_PATTERNS:
        m = pat.search(t)
        if m:
            hits.append((name, m))
    if not hits:
        return None
    names = [h[0] for h in hits]
    # « Bac+4/5 », « M1 ou M2 » : ouvert aux deux.
    if "M1/Bac+4" in names:
        name, m = next(h for h in hits if h[0] == "M1/Bac+4")
        return Found(name, _snippet(text, m))
    if "césure" in names:
        name, m = next(h for h in hits if h[0] == "césure")
        return Found(name, _snippet(text, m))
    name, m = hits[0]
    return Found(name, _snippet(text, m))


# Zones prêtes à l'emploi : il suffit d'écrire leur nom dans config/criteres.yaml.
PRESET_ZONES = {
    "ile-de-france": {"nom": "Île-de-France", "lieux": IDF_PLACES, "codes_postaux": ["75", "77", "78", "91", "92", "93", "94", "95"]},
}


def zone_specs(zones) -> list[dict]:
    """« Île-de-France », « Lyon » ou {nom, lieux, codes_postaux} -> zones normalisées."""
    out = []
    for z in zones or ["Île-de-France"]:
        if isinstance(z, str):
            key = fold(z).strip().replace(" ", "-")
            out.append(PRESET_ZONES.get(key) or {"nom": z, "lieux": [fold(z)], "codes_postaux": []})
        elif isinstance(z, dict) and z.get("nom"):
            out.append({"nom": z["nom"], "lieux": [fold(x) for x in z.get("lieux") or [z["nom"]]],
                        "codes_postaux": [str(c) for c in z.get("codes_postaux") or []]})
    return out


def _in_zone(f: str, zone: dict) -> bool:
    if zone["codes_postaux"] and re.search(rf"\b({'|'.join(map(re.escape, zone['codes_postaux']))})\d{{{5 - min(len(c) for c in zone['codes_postaux'])}}}\b", f):
        return True
    return any(re.search(rf"(?<![a-z]){re.escape(p)}(?![a-z])", f) for p in zone["lieux"])


def location(loc: str | None, text: str, zones=None) -> Found:
    specs = zone_specs(zones)
    raw = loc or ""
    f = fold(raw)
    for z in specs:
        if f and _in_zone(f, z):
            return Found("zone", f"{z['nom']} (lieu : {raw})")
    if f and re.search(r"(remote|teletravail|full[- ]remote|a distance)", f) and re.search(r"(france|europe|emea|\bfr\b)", f + " " + fold(text[:500])):
        return Found("france-remote", f"lieu : {raw}")
    if f.strip() in {"france", "fr"}:
        return Found("inconnu", f"lieu imprécis : {raw}")
    if f:
        return Found("hors-zone", f"lieu : {raw}")
    t = fold(text[:4000])
    for z in specs:
        m = re.search("|".join(rf"(?<![a-z]){re.escape(p)}(?![a-z])" for p in z["lieux"]), t)
        if m:
            return Found("zone", f"{z['nom']} (description : " + _snippet(text[:4000], m) + ")")
    return Found("inconnu", "lieu non précisé")


def remote(structured: str | None, text: str) -> Found | None:
    t = fold((structured or "") + " " + text[:6000])
    m = re.search(r"(full[- ]remote|100\s*% (?:remote|teletravail)|teletravail (?:complet|total|a 100)|fully remote)", t)
    if m:
        return Found("complet", _snippet(t, m))
    m = re.search(r"(hybride?|hybrid|teletravail|remote)", t)
    if m:
        return Found("hybride", _snippet(t, m))
    return None


def offer_language(text: str) -> str:
    t = f" {fold(text[:3000])} "
    fr = sum(t.count(w) for w in (" le ", " la ", " les ", " des ", " et ", " vous ", " nous ", " pour "))
    en = sum(t.count(w) for w in (" the ", " and ", " you ", " we ", " our ", " for ", " with ", " will "))
    return "en" if en > fr * 1.2 else "fr"


def extract(title: str, description: str, location_raw: str | None, contract_hint: str | None, remote_hint: str | None = None,
            zones=None) -> Extracted:
    full = f"{title}\n{description}"
    e = Extracted()
    e.contract = contract(title, contract_hint, description)
    e.duration = duration(full)
    e.start = start(title, full)
    e.level = level(full)
    e.location = location(location_raw, description, zones)
    e.remote = remote(remote_hint, description)
    m = FOREIGN_LANG.search(fold(description))
    if m:
        e.foreign_language = Found(m.group(0), _snippet(fold(description), m))
    e.language = offer_language(full)
    e.has_description = len(description.strip()) >= 200
    if not e.has_description:
        e.warnings.append("Description absente ou très courte : score calculé surtout sur le titre.")
    return e


def month_value(s: str) -> date | None:
    if re.fullmatch(r"20\d\d-\d\d", s or ""):
        y, m = map(int, s.split("-"))
        return date(y, m, 1)
    return None
