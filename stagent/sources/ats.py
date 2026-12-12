"""Pages carrières hébergées sur des ATS qui publient une API publique d'offres.

Ces API sont prévues pour être lues par des programmes (sites carrières, agrégateurs).
On ne garde que les offres de stage. Formats tirés des documentations publiques :
- Greenhouse Job Board API  : boards-api.greenhouse.io/v1/boards/{id}/jobs?content=true
- Lever Postings API        : api.lever.co/v0/postings/{id}?mode=json
- Ashby Job Posting API     : api.ashbyhq.com/posting-api/job-board/{id}
- SmartRecruiters Posting API : api.smartrecruiters.com/v1/companies/{id}/postings
- Workable (widget public)  : apply.workable.com/api/v1/widget/accounts/{id}?details=true
- Recruitee Careers Site API : {id}.recruitee.com/api/offers/
- Personio (flux XML public) : {id}.jobs.personio.de/xml
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from .base import Http, RawOffer, SourceError, html_to_text, looks_like_internship, parse_date


def greenhouse(http: Http, board: str, company: str | None) -> list[RawOffer]:
    data = http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs", params={"content": "true"})
    out = []
    for j in data.get("jobs", []):
        title = j.get("title", "")
        meta = " ".join(str(m.get("value") or "") for m in j.get("metadata") or [] if isinstance(m, dict))
        if not looks_like_internship(title, meta):
            continue
        out.append(RawOffer(
            source="greenhouse", source_ref=f"greenhouse:{board}", source_id=str(j.get("id")),
            url=j.get("absolute_url") or f"https://job-boards.greenhouse.io/{board}/jobs/{j.get('id')}",
            title=title, company=company or board,
            location=(j.get("location") or {}).get("name"),
            description=html_to_text(j.get("content")),
            published_at=parse_date(j.get("first_published") or j.get("updated_at")),
            contract_hint=meta or None,
        ))
    return out


def lever(http: Http, board: str, company: str | None) -> list[RawOffer]:
    # Lever a deux instances : mondiale (api.lever.co) et européenne (api.eu.lever.co).
    try:
        data = http.get_json(f"https://api.lever.co/v0/postings/{board}", params={"mode": "json"})
    except SourceError as exc:
        if "404" not in str(exc):
            raise
        try:
            data = http.get_json(f"https://api.eu.lever.co/v0/postings/{board}", params={"mode": "json"})
        except SourceError as exc_eu:
            if "404" in str(exc_eu):
                raise SourceError(f"Lever : page « {board} » introuvable. L'entreprise a peut-être changé de plateforme : "
                                  "ouvre une de ses offres et colle l'adresse dans « Ajouter ».") from exc_eu
            raise
    if isinstance(data, dict) and data.get("ok") is False:
        raise SourceError(f"Lever : {data.get('error', 'page inconnue')}")
    out = []
    for j in data:
        cat = j.get("categories") or {}
        title = j.get("text", "")
        if not looks_like_internship(title, cat.get("commitment")):
            continue
        parts = [j.get("descriptionPlain") or html_to_text(j.get("description"))]
        for lst in j.get("lists") or []:
            parts.append(f"{lst.get('text', '')}\n{html_to_text(lst.get('content'))}")
        parts.append(j.get("additionalPlain") or html_to_text(j.get("additional")))
        out.append(RawOffer(
            source="lever", source_ref=f"lever:{board}", source_id=str(j.get("id")),
            url=j.get("hostedUrl") or f"https://jobs.lever.co/{board}/{j.get('id')}",
            apply_url=j.get("applyUrl"),
            title=title, company=company or board,
            location=cat.get("location") or ", ".join(cat.get("allLocations") or []) or None,
            description="\n\n".join(p for p in parts if p).strip(),
            published_at=parse_date(j.get("createdAt")),
            contract_hint=cat.get("commitment"),
            remote_hint=j.get("workplaceType"),
        ))
    return out


def ashby(http: Http, board: str, company: str | None) -> list[RawOffer]:
    data = http.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{board}", params={"includeCompensation": "false"})
    out = []
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        title = j.get("title", "")
        if not looks_like_internship(title, j.get("employmentType")):
            continue
        locs = [j.get("location")] + [s.get("location") for s in j.get("secondaryLocations") or [] if isinstance(s, dict)]
        out.append(RawOffer(
            source="ashby", source_ref=f"ashby:{board}", source_id=str(j.get("id") or j.get("jobUrl")),
            url=j.get("jobUrl") or f"https://jobs.ashbyhq.com/{board}",
            apply_url=j.get("applyUrl"),
            title=title, company=company or board,
            location=", ".join(x for x in locs if x) or None,
            description=j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml")),
            published_at=parse_date(j.get("publishedAt")),
            contract_hint=j.get("employmentType"),
            remote_hint="remote" if j.get("isRemote") else j.get("workplaceType"),
        ))
    return out


def smartrecruiters(http: Http, board: str, company: str | None) -> list[RawOffer]:
    out = []
    offset = 0
    while True:
        data = http.get_json(f"https://api.smartrecruiters.com/v1/companies/{board}/postings", params={"limit": 100, "offset": offset})
        content = data.get("content", [])
        for j in content:
            title = j.get("name", "")
            emp = (j.get("typeOfEmployment") or {}).get("label")
            exp = (j.get("experienceLevel") or {}).get("label")
            if not looks_like_internship(title, emp, exp):
                continue
            detail = http.get_json(f"https://api.smartrecruiters.com/v1/companies/{board}/postings/{j['id']}")
            sections = ((detail.get("jobAd") or {}).get("sections") or {})
            desc = "\n\n".join(html_to_text((sections.get(k) or {}).get("text")) for k in ("jobDescription", "qualifications", "additionalInformation", "companyDescription"))
            loc = j.get("location") or {}
            out.append(RawOffer(
                source="smartrecruiters", source_ref=f"smartrecruiters:{board}", source_id=str(j.get("id")),
                url=detail.get("postingUrl") or f"https://jobs.smartrecruiters.com/{board}/{j.get('id')}",
                apply_url=detail.get("applyUrl"),
                title=title, company=(j.get("company") or {}).get("name") or company or board,
                location=", ".join(x for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x) or None,
                description=desc.strip(),
                published_at=parse_date(j.get("releasedDate")),
                contract_hint=" ".join(x for x in (emp, exp) if x) or None,
                remote_hint="remote" if loc.get("remote") else None,
            ))
        offset += len(content)
        if not content or offset >= data.get("totalFound", 0) or offset >= 1000:
            break
    return out


def workable(http: Http, board: str, company: str | None) -> list[RawOffer]:
    data = http.get_json(f"https://apply.workable.com/api/v1/widget/accounts/{board}", params={"details": "true"})
    out = []
    for j in data.get("jobs", []):
        title = j.get("title", "")
        if not looks_like_internship(title, j.get("employment_type"), j.get("experience")):
            continue
        loc = ", ".join(x for x in (j.get("city"), j.get("state"), j.get("country")) if x)
        out.append(RawOffer(
            source="workable", source_ref=f"workable:{board}", source_id=str(j.get("shortcode") or j.get("code") or j.get("url")),
            url=j.get("url") or j.get("shortlink") or f"https://apply.workable.com/{board}/",
            apply_url=j.get("application_url"),
            title=title, company=data.get("name") or company or board,
            location=loc or None,
            description=html_to_text(j.get("description")) + ("\n\n" + html_to_text(j.get("requirements")) if j.get("requirements") else ""),
            published_at=parse_date(j.get("published_on") or j.get("created_at")),
            contract_hint=j.get("employment_type"),
            remote_hint="remote" if j.get("telecommuting") else None,
        ))
    return out


def recruitee(http: Http, board: str, company: str | None) -> list[RawOffer]:
    data = http.get_json(f"https://{board}.recruitee.com/api/offers/")
    out = []
    for j in data.get("offers", []):
        title = j.get("title", "")
        emp = j.get("employment_type_code") or ""
        if not looks_like_internship(title, emp.replace("_", " "), j.get("category_code")):
            continue
        desc = html_to_text(j.get("description")) + ("\n\n" + html_to_text(j.get("requirements")) if j.get("requirements") else "")
        loc = j.get("location") or ", ".join(x for x in (j.get("city"), j.get("country")) if x)
        out.append(RawOffer(
            source="recruitee", source_ref=f"recruitee:{board}", source_id=str(j.get("id") or j.get("slug")),
            url=j.get("careers_url") or f"https://{board}.recruitee.com/o/{j.get('slug')}",
            apply_url=j.get("careers_apply_url"),
            title=title, company=j.get("company_name") or company or board,
            location=loc or None, description=desc.strip(),
            published_at=parse_date(j.get("published_at") or j.get("created_at")),
            contract_hint=emp or None,
            remote_hint="remote" if j.get("remote") else None,
        ))
    return out


def personio(http: Http, board: str, company: str | None) -> list[RawOffer]:
    raw = http.get_text(f"https://{board}.jobs.personio.de/xml", params={"language": "fr"})
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise SourceError(f"Personio : flux illisible pour « {board} »") from exc
    out = []
    for pos in root.iter("position"):
        g = lambda tag: (pos.findtext(tag) or "").strip()  # noqa: E731
        title = g("name")
        if not looks_like_internship(title, g("employmentType"), g("seniority")):
            continue
        parts = []
        for d in pos.iter("jobDescription"):
            parts.append(f"{(d.findtext('name') or '').strip()}\n{html_to_text(d.findtext('value'))}")
        jid = g("id")
        out.append(RawOffer(
            source="personio", source_ref=f"personio:{board}", source_id=jid,
            url=f"https://{board}.jobs.personio.de/job/{jid}",
            title=title, company=g("subcompany") or company or board,
            location=g("office") or None, description="\n\n".join(parts).strip(),
            published_at=parse_date(g("createdAt")),
            contract_hint=" ".join(x for x in (g("employmentType"), g("schedule")) if x) or None,
        ))
    return out


FETCHERS: dict[str, Callable[[Http, str, str | None], list[RawOffer]]] = {
    "greenhouse": greenhouse,
    "lever": lever,
    "ashby": ashby,
    "smartrecruiters": smartrecruiters,
    "workable": workable,
    "recruitee": recruitee,
    "personio": personio,
}

PLATFORM_LABELS = {"greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby", "smartrecruiters": "SmartRecruiters",
                   "workable": "Workable", "recruitee": "Recruitee", "personio": "Personio"}

URL_PATTERNS = [
    ("greenhouse", re.compile(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([\w-]+)")),
    ("greenhouse", re.compile(r"boards-api\.greenhouse\.io/v1/boards/([\w-]+)")),
    ("lever", re.compile(r"jobs\.(?:eu\.)?lever\.co/([\w.-]+)")),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([\w.%-]+)")),
    ("smartrecruiters", re.compile(r"(?:jobs|careers)\.smartrecruiters\.com/([\w-]+)")),
    ("workable", re.compile(r"apply\.workable\.com/([\w-]+)")),
    ("recruitee", re.compile(r"([\w-]+)\.recruitee\.com")),
    ("personio", re.compile(r"([\w-]+)\.jobs\.personio\.(?:de|com)")),
]


def detect(url: str) -> tuple[str, str] | None:
    """Plateforme et identifiant à partir de l'adresse d'une page carrière ou d'une offre."""
    for platform, pat in URL_PATTERNS:
        m = pat.search(url)
        if m and m.group(1) not in {"embed", "jobs", "v1", "api"}:
            return platform, m.group(1)
    return None


# ---------- Trouver la page carrière d'une entreprise à partir de son nom ----------

def slug_candidates(name: str) -> list[str]:
    """Identifiants plausibles : « BNP Paribas » -> bnpparibas, bnp-paribas, bnp_paribas, bnp…"""
    import unicodedata
    base = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    base = re.sub(r"\b(sas|sa|group|groupe|inc|ltd)\b", " ", base)
    words = re.findall(r"[a-z0-9]+", base)
    if not words:
        return []
    cands = ["".join(words), "-".join(words), words[0]]
    if len(words) >= 2 and words[-1] in ("ai", "io", "co"):
        cands.insert(0, ".".join(words))
    if name.strip().lower().endswith((".ai", ".io")):
        cands.insert(0, name.strip().lower())
    seen, out = set(), []
    for c in cands:
        if c and c not in seen:
            seen.add(c)
            out.append(c)
    return out[:4]


FR_RE = re.compile(r"\b(france|paris|lyon|marseille|toulouse|lille|nantes|bordeaux|rennes|grenoble|nice|montpellier|strasbourg|"
                   r"sophia|la defense|la défense|issy|boulogne|saint-denis|neuilly|courbevoie|puteaux|massy|palaiseau|saclay|ile-de-france|île-de-france)\b", re.I)


def _probe(http: Http, platform: str, slug: str) -> dict | None:
    """Une page répond-elle ? Nombre d'offres, de stages, d'offres en France, et nom affiché par la plateforme."""
    name = None
    try:
        if platform == "greenhouse":
            jobs = http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs").get("jobs", [])
            rows = [(j.get("title", ""), (j.get("location") or {}).get("name") or "") for j in jobs]
            if rows:
                try:
                    name = http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}").get("name")
                except SourceError:
                    pass
        elif platform == "lever":
            data = http.get_json(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"})
            if not isinstance(data, list):
                return None
            rows = [(j.get("text", "") + " " + str((j.get("categories") or {}).get("commitment") or ""),
                     str((j.get("categories") or {}).get("location") or "")) for j in data]
        elif platform == "ashby":
            rows = [(j.get("title", "") + " " + str(j.get("employmentType") or ""), str(j.get("location") or ""))
                    for j in http.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}").get("jobs", [])]
        elif platform == "smartrecruiters":
            data = http.get_json(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings", params={"limit": 100})
            if not data.get("totalFound"):
                return None
            content = data.get("content", [])
            rows = [(j.get("name", "") + " " + str((j.get("typeOfEmployment") or {}).get("label") or ""),
                     " ".join(str(v) for v in (j.get("location") or {}).values() if isinstance(v, str))) for j in content]
            name = next(((j.get("company") or {}).get("name") for j in content if (j.get("company") or {}).get("name")), None)
        elif platform == "workable":
            data = http.get_json(f"https://apply.workable.com/api/v1/widget/accounts/{slug}")
            name = data.get("name")
            rows = [(j.get("title", "") + " " + str(j.get("employment_type") or ""), f"{j.get('city') or ''} {j.get('country') or ''}")
                    for j in data.get("jobs", [])]
        elif platform == "recruitee":
            offers = http.get_json(f"https://{slug}.recruitee.com/api/offers/").get("offers", [])
            rows = [(j.get("title", "") + " " + str(j.get("employment_type_code") or ""), f"{j.get('city') or ''} {j.get('country') or ''}")
                    for j in offers]
            name = next((j.get("company_name") for j in offers if j.get("company_name")), None)
        elif platform == "personio":
            root = ET.fromstring(http.get_text(f"https://{slug}.jobs.personio.de/xml"))
            rows = [((p.findtext("name") or "") + " " + (p.findtext("employmentType") or ""), p.findtext("office") or "")
                    for p in root.iter("position")]
        else:
            return None
    except (SourceError, ET.ParseError, ValueError, AttributeError):
        return None
    return {"total": len(rows), "stages": sum(1 for t, _ in rows if looks_like_internship(t)),
            "fr": sum(1 for _, loc in rows if FR_RE.search(loc or "")), "nom_affiche": name}


def _fold(t: str) -> str:
    import unicodedata
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower())


def trustworthy(found: dict, name: str) -> bool:
    """Pour un ajout automatique : le nom affiché par la plateforme correspond, ou à défaut des offres en France
    (évite de suivre une homonyme étrangère qui aurait le même identifiant)."""
    if found.get("nom_affiche"):
        a, b = _fold(found["nom_affiche"]), _fold(name)
        return bool(a and b and (a in b or b in a or a[:6] == b[:6]))
    return found.get("fr", 0) > 0


def domain_slugs(url: str | None) -> list[str]:
    """Identifiants plausibles tirés de l'adresse du site carrière : « careers.doctolib.com » -> doctolib."""
    if not url:
        return []
    host = re.sub(r"^https?://", "", url.strip().lower()).split("/")[0]
    parts = [p for p in host.split(".") if p not in ("www", "group", "groupe", "careers", "career", "jobs", "job", "emploi", "recrutement",
                                                     "talents", "apply", "com", "fr", "co", "io", "ai", "org", "net", "eu")]
    out = []
    for p in parts:
        for c in (p, re.sub(r"(jobs|careers|carrieres)$", "", p)):
            if c and len(c) > 2 and c not in out:
                out.append(c)
    return out[:2]


def discover(http: Http, name: str, platforms: list[str] | None = None, url: str | None = None) -> list[dict]:
    """Essaie les identifiants plausibles sur chaque plateforme, en parallèle (un site à la fois chacun).
    Si l'adresse donnée est déjà une page d'ATS connue, elle est vérifiée directement."""
    direct = detect(url) if url else None
    if direct:
        res = _probe(http, *direct)
        return [{"plateforme": direct[0], "id": direct[1], "entreprise": name.strip(), "direct": True, **res}] if res else []
    platforms = platforms or list(FETCHERS)
    slugs = list(dict.fromkeys(slug_candidates(name) + domain_slugs(url)))[:5]
    tries = [(p, s) for p in platforms for s in slugs]
    found: list[dict] = []
    with ThreadPoolExecutor(max_workers=min(8, len(tries) or 1)) as pool:
        for (p, s), res in zip(tries, pool.map(lambda t: _probe(http, *t), tries)):
            if res is not None and res["total"] > 0:
                found.append({"plateforme": p, "id": s, "entreprise": name.strip(), **res})
    best: dict[str, dict] = {}
    for f in found:
        if f["plateforme"] not in best or f["total"] > best[f["plateforme"]]["total"]:
            best[f["plateforme"]] = f
    return sorted(best.values(), key=lambda f: (-trustworthy(f, name), -f["stages"], -f["total"]))


def parse_company_list(text: str) -> list[tuple[str, str | None]]:
    """« Nom : site » par ligne (les titres de rubrique sans « : » sont ignorés), ou des noms séparés par des virgules."""
    lines = [l.strip(" -•*\t") for l in text.splitlines() if l.strip()]
    with_sep = [l for l in lines if re.search(r"\s:\s|\s:$", l)]
    out: list[tuple[str, str | None]] = []
    if with_sep:
        for l in with_sep:
            name, _, rest = l.partition(" :")
            site = re.split(r"\s|\(", rest.strip())[0] if rest.strip() else ""
            if site and "." in site:
                site = site if site.startswith("http") else "https://" + site
            else:
                site = None
            name = re.sub(r"\s*\(.*?\)\s*", " ", name).strip()  # « QuantumBlack (McKinsey) » -> QuantumBlack
            if name:
                out.append((name, site))
    else:
        out = [(n.strip(), None) for n in re.split(r"[\n,;]", text) if n.strip()]
    seen, uniq = set(), []
    for n, u in out:
        if n.lower() not in seen:
            seen.add(n.lower())
            uniq.append((n, u))
    return uniq
