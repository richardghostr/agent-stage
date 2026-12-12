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


def _probe(http: Http, platform: str, slug: str) -> dict | None:
    """Une page répond-elle ? Renvoie le nombre d'offres (toutes) et de stages."""
    try:
        if platform == "greenhouse":
            jobs = http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs").get("jobs", [])
            titles = [j.get("title", "") for j in jobs]
        elif platform == "lever":
            data = http.get_json(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"})
            if not isinstance(data, list):
                return None
            titles = [j.get("text", "") + " " + str((j.get("categories") or {}).get("commitment") or "") for j in data]
        elif platform == "ashby":
            titles = [j.get("title", "") + " " + str(j.get("employmentType") or "")
                      for j in http.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}").get("jobs", [])]
        elif platform == "smartrecruiters":
            data = http.get_json(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings", params={"limit": 100})
            if not data.get("totalFound"):
                return None
            titles = [j.get("name", "") + " " + str((j.get("typeOfEmployment") or {}).get("label") or "") for j in data.get("content", [])]
        elif platform == "workable":
            titles = [j.get("title", "") + " " + str(j.get("employment_type") or "")
                      for j in http.get_json(f"https://apply.workable.com/api/v1/widget/accounts/{slug}").get("jobs", [])]
        elif platform == "recruitee":
            titles = [j.get("title", "") + " " + str(j.get("employment_type_code") or "")
                      for j in http.get_json(f"https://{slug}.recruitee.com/api/offers/").get("offers", [])]
        elif platform == "personio":
            root = ET.fromstring(http.get_text(f"https://{slug}.jobs.personio.de/xml"))
            titles = [(p.findtext("name") or "") + " " + (p.findtext("employmentType") or "") for p in root.iter("position")]
        else:
            return None
    except (SourceError, ET.ParseError, ValueError, AttributeError):
        return None
    return {"total": len(titles), "stages": sum(1 for t in titles if looks_like_internship(t))}


def discover(http: Http, name: str, platforms: list[str] | None = None) -> list[dict]:
    """Essaie les identifiants plausibles sur chaque plateforme, en parallèle (un site à la fois chacun)."""
    platforms = platforms or list(FETCHERS)
    tries = [(p, s) for p in platforms for s in slug_candidates(name)]
    found: list[dict] = []
    with ThreadPoolExecutor(max_workers=min(8, len(tries) or 1)) as pool:
        for (p, s), res in zip(tries, pool.map(lambda t: _probe(http, *t), tries)):
            if res is not None and res["total"] > 0:
                found.append({"plateforme": p, "id": s, "entreprise": name.strip(), **res})
    # une seule entrée par plateforme : celle qui a le plus d'offres
    best: dict[str, dict] = {}
    for f in found:
        if f["plateforme"] not in best or f["total"] > best[f["plateforme"]]["total"]:
            best[f["plateforme"]] = f
    return sorted(best.values(), key=lambda f: (-f["stages"], -f["total"]))
