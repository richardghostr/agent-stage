"""Pages carrières hébergées sur des ATS qui publient une API publique d'offres.

Ces API sont prévues pour être lues par des programmes (sites carrières, agrégateurs).
On ne garde que les offres de stage. Formats tirés des documentations publiques :
- Greenhouse Job Board API  : boards-api.greenhouse.io/v1/boards/{id}/jobs?content=true
- Lever Postings API        : api.lever.co/v0/postings/{id}?mode=json
- Ashby Job Posting API     : api.ashbyhq.com/posting-api/job-board/{id}
- SmartRecruiters Posting API : api.smartrecruiters.com/v1/companies/{id}/postings
- Workable (widget public)  : apply.workable.com/api/v1/widget/accounts/{id}?details=true
"""

from __future__ import annotations

import re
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


FETCHERS: dict[str, Callable[[Http, str, str | None], list[RawOffer]]] = {
    "greenhouse": greenhouse,
    "lever": lever,
    "ashby": ashby,
    "smartrecruiters": smartrecruiters,
    "workable": workable,
}

URL_PATTERNS = [
    ("greenhouse", re.compile(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([\w-]+)")),
    ("greenhouse", re.compile(r"boards-api\.greenhouse\.io/v1/boards/([\w-]+)")),
    ("lever", re.compile(r"jobs\.(?:eu\.)?lever\.co/([\w.-]+)")),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([\w.%-]+)")),
    ("smartrecruiters", re.compile(r"(?:jobs|careers)\.smartrecruiters\.com/([\w-]+)")),
    ("workable", re.compile(r"apply\.workable\.com/([\w-]+)")),
]


def detect(url: str) -> tuple[str, str] | None:
    """Plateforme et identifiant à partir de l'adresse d'une page carrière ou d'une offre."""
    for platform, pat in URL_PATTERNS:
        m = pat.search(url)
        if m and m.group(1) not in {"embed", "jobs", "v1", "api"}:
            return platform, m.group(1)
    return None
