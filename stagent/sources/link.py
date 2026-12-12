"""Ajouter une offre à partir de son adresse.

Ordre d'essai :
1. API publique de l'ATS pour une offre précise (Greenhouse, Lever, SmartRecruiters) ;
2. données structurées schema.org « JobPosting » de la page (format publié par les sites
   pour Google for Jobs, prévu pour être lu par des programmes) ;
3. sinon, brouillon (titre, texte principal) que tu complètes avant d'enregistrer.

Les sites qui interdisent la lecture automatique (LinkedIn, Indeed, Glassdoor…) ne sont jamais
téléchargés par l'agent : pour eux, le favori « Envoyer à l'agent » lit la page que TU as ouverte.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from .base import Http, RawOffer, SourceError, html_to_text, parse_date

NO_FETCH = ("linkedin.com", "indeed.", "glassdoor.", "monster.", "jobteaser.com", "hellowork.com")


@dataclass
class LinkResult:
    offer: RawOffer | None = None  # complète : on peut l'enregistrer directement
    draft: dict[str, Any] = field(default_factory=dict)  # sinon, champs pré-remplis à vérifier
    message: str = ""


def blocked(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    return any(d in host for d in NO_FETCH)


def _ats_single(http: Http, url: str) -> RawOffer | None:
    m = re.search(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/([\w-]+)/jobs/(\d+)", url)
    if m:
        board, jid = m.group(1), m.group(2)
        j = http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{jid}")
        return RawOffer(source="lien", source_ref="lien", source_id=f"greenhouse:{jid}", url=j.get("absolute_url") or url,
                        title=j.get("title", ""), company=board, location=(j.get("location") or {}).get("name"),
                        description=html_to_text(j.get("content")), published_at=parse_date(j.get("updated_at")))
    m = re.search(r"jobs\.(eu\.)?lever\.co/([\w.-]+)/([0-9a-f-]{36})", url)
    if m:
        eu, board, jid = m.groups()
        j = http.get_json(f"https://api.{'eu.' if eu else ''}lever.co/v0/postings/{board}/{jid}")
        cat = j.get("categories") or {}
        parts = [j.get("descriptionPlain") or html_to_text(j.get("description"))]
        parts += [f"{x.get('text', '')}\n{html_to_text(x.get('content'))}" for x in j.get("lists") or []]
        return RawOffer(source="lien", source_ref="lien", source_id=f"lever:{jid}", url=j.get("hostedUrl") or url,
                        apply_url=j.get("applyUrl"), title=j.get("text", ""), company=board, location=cat.get("location"),
                        description="\n\n".join(p for p in parts if p), published_at=parse_date(j.get("createdAt")),
                        contract_hint=cat.get("commitment"))
    m = re.search(r"(?:jobs|careers)\.smartrecruiters\.com/([\w-]+)/(\d+)", url)
    if m:
        company, jid = m.groups()
        j = http.get_json(f"https://api.smartrecruiters.com/v1/companies/{company}/postings/{jid}")
        sec = (j.get("jobAd") or {}).get("sections") or {}
        loc = j.get("location") or {}
        return RawOffer(source="lien", source_ref="lien", source_id=f"smartrecruiters:{jid}", url=j.get("postingUrl") or url,
                        apply_url=j.get("applyUrl"), title=j.get("name", ""), company=(j.get("company") or {}).get("name") or company,
                        location=", ".join(x for x in (loc.get("city"), loc.get("country")) if x) or None,
                        description="\n\n".join(html_to_text((sec.get(k) or {}).get("text")) for k in ("jobDescription", "qualifications", "additionalInformation")),
                        published_at=parse_date(j.get("releasedDate")))
    return None


def _walk(node: Any):
    if isinstance(node, list):
        for x in node:
            yield from _walk(x)
    elif isinstance(node, dict):
        yield node
        for k in ("@graph", "mainEntity", "itemListElement"):
            if k in node:
                yield from _walk(node[k])


def _location(jp: dict) -> str | None:
    locs = jp.get("jobLocation")
    out = []
    for loc in locs if isinstance(locs, list) else [locs]:
        if not isinstance(loc, dict):
            continue
        a = loc.get("address") or {}
        if isinstance(a, str):
            out.append(a)
        elif isinstance(a, dict):
            out.append(", ".join(str(a[k]) for k in ("addressLocality", "addressRegion", "addressCountry")
                                 if a.get(k) and isinstance(a[k], str)))
    if not any(out) and str(jp.get("jobLocationType", "")).upper() == "TELECOMMUTE":
        return "Télétravail"
    return " / ".join(x for x in out if x) or None


def posting_in_json(text: str) -> dict | None:
    """Objet JobPosting dans un bloc JSON-LD (texte brut)."""
    try:
        data = json.loads(text, strict=False)
    except ValueError:
        return None
    for node in _walk(data):
        t = node.get("@type")
        if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
            return node
    return None


def job_posting(html: str) -> dict | None:
    """Premier objet schema.org JobPosting trouvé dans la page."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all("script", attrs={"type": re.compile("ld\\+json", re.I)}):
        jp = posting_in_json(tag.string or tag.get_text() or "")
        if jp:
            return jp
    return None


def from_posting(jp: dict, url: str, source: str = "lien") -> RawOffer:
    org = jp.get("hiringOrganization")
    company = org.get("name") if isinstance(org, dict) else (org if isinstance(org, str) else None)
    emp = jp.get("employmentType")
    emp = ", ".join(emp) if isinstance(emp, list) else emp
    ident = jp.get("identifier")
    ident = ident.get("value") if isinstance(ident, dict) else ident
    return RawOffer(source=source, source_ref=source, source_id=str(ident or jp.get("url") or url)[:120],
                    url=jp.get("url") if isinstance(jp.get("url"), str) and jp["url"].startswith("http") else url,
                    title=html_to_text(str(jp.get("title") or "")).strip(), company=company, location=_location(jp),
                    description=html_to_text(str(jp.get("description") or "")), published_at=parse_date(jp.get("datePosted")),
                    contract_hint=emp, remote_hint="remote" if str(jp.get("jobLocationType", "")).upper() == "TELECOMMUTE" else None)


def page_draft(html: str, url: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    meta = lambda prop: (soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop}) or {}).get("content")  # noqa: E731
    for t in soup(["script", "style", "nav", "header", "footer", "noscript", "form"]):
        t.decompose()
    main = soup.find("main") or soup.find("article") or soup.body or soup
    text = re.sub(r"\n{3,}", "\n\n", main.get_text("\n")).strip()
    title = meta("og:title") or (soup.title.string if soup.title else "") or ""
    return {"title": title.strip()[:200], "company": meta("og:site_name") or "", "url": url, "description": text[:20000]}


def from_url(http: Http, url: str) -> LinkResult:
    url = url.strip()
    if not re.match(r"https?://", url):
        return LinkResult(message="Colle une adresse complète, qui commence par https://")
    if blocked(url):
        return LinkResult(draft={"url": url}, message="Ce site interdit la lecture automatique : ouvre l'offre dans ton navigateur "
                          "et clique sur le favori « Envoyer à l'agent » (voir plus bas), ou colle le texte de l'annonce.")
    try:
        raw = _ats_single(http, url)
        if raw and raw.title:
            return LinkResult(offer=raw)
        html = http.get_text(url)
    except SourceError as exc:
        return LinkResult(draft={"url": url}, message=f"Page non lue ({exc}). Colle le texte de l'annonce ci-dessous.")
    jp = job_posting(html)
    if jp:
        raw = from_posting(jp, url)
        if raw.title and len(raw.description) > 80:
            return LinkResult(offer=raw)
    return LinkResult(draft=page_draft(html, url), message="Pas de fiche d'offre structurée sur cette page : vérifie les champs pré-remplis, "
                      "surtout la description (garde seulement l'annonce), puis ajoute.")


APPLY_TEXT = re.compile(r"(postuler|candidater|apply|voir l['’]offre|view job|see job|acc[eé]der [àa] l['’]offre|continuer)", re.I)


def resolve_apply(http: Http, url: str, aggregator_hosts: tuple[str, ...] = ("adzuna.", "jooble.", "optioncarriere.", "jobijoba.")) -> str | None:
    """Suit le lien d'une annonce relayée (Adzuna…) jusqu'à la page de l'employeur, comme un clic sur « Postuler ».
    Renvoie l'adresse finale si elle n'est plus chez l'agrégateur, sinon None."""
    def outside(u: str) -> bool:
        return bool(u) and not any(h in urlparse(u).netloc.lower() for h in aggregator_hosts)

    current = url
    for _ in range(3):  # au plus trois pages intermédiaires
        try:
            r = http._request("GET", current, follow_redirects=True)
        except SourceError:
            return None
        final = str(r.url)
        if outside(final):
            return final
        soup = BeautifulSoup(r.text or "", "html.parser")
        nxt = None
        meta = soup.find("meta", attrs={"http-equiv": re.compile("refresh", re.I)})
        if meta and "url=" in (meta.get("content") or "").lower():
            nxt = meta["content"].split("=", 1)[1].strip(" '\"")
        if not nxt:
            for a in soup.find_all("a", href=True):
                if APPLY_TEXT.search(a.get_text(" ", strip=True)) or APPLY_TEXT.search(a.get("aria-label") or ""):
                    nxt = a["href"]
                    break
        if not nxt:
            return None
        from urllib.parse import urljoin
        current = urljoin(final, nxt)
        if outside(current):
            return current
    return None
