"""Collecte → normalisation → dédoublonnage → enregistrement → notation."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlmodel import Session, select

from . import config, db, profile as prof, scoring, sources
from .db import Offer, SourceRun, now
from .skills import fold
from .sources.base import Http, RawOffer, SourceError

log = logging.getLogger("stagent")

_TITLE_NOISE = re.compile(
    r"\b(h/f|f/h|m/f|f/m|h/f/x|m/f/x|f/h/x|m/w/d|h/f/n|f/h/n|m/f/d|x/f/h|stage|stagiaire|internship|intern|"
    r"\d+\s*mois|\d+\s*months?|20\d\d|cdi|paris|ile de france|france)\b"
)


def norm_title(title: str) -> str:
    t = fold(title)
    t = _TITLE_NOISE.sub(" ", t)
    t = re.sub(r"[^a-z0-9+#]+", " ", t)
    return " ".join(sorted(set(t.split())))


def norm_company(company: str | None) -> str:
    c = fold(company or "")
    c = re.sub(r"\b(sas|sa|sarl|group|groupe|france|inc|ltd|gmbh|ai|io)\b", " ", c)
    return re.sub(r"[^a-z0-9]+", "", c)


def fingerprint(o: RawOffer) -> str:
    """Même entreprise + même intitulé normalisé = même offre, quelle que soit la source.
    Sans entreprise connue, on se rabat sur l'URL."""
    company = norm_company(o.company)
    if company:
        key = f"{company}|{norm_title(o.title)}"
    else:
        key = f"url|{o.url.split('?')[0].rstrip('/')}"
    return hashlib.sha1(key.encode()).hexdigest()[:20]


@dataclass
class RunReport:
    source: str
    ok: bool = True
    fetched: int = 0
    kept: int = 0
    new: int = 0
    updated: int = 0
    expired: int = 0
    message: str = ""
    new_ids: list[int] = field(default_factory=list)


def upsert(s: Session, raw: RawOffer, report: RunReport) -> Offer:
    fp = fingerprint(raw)
    offer = s.exec(select(Offer).where(Offer.fingerprint == fp)).first()
    if offer is None:
        offer = s.exec(select(Offer).where(Offer.url == raw.url)).first()
    stamp = now()
    if offer is None:
        offer = Offer(
            fingerprint=fp, source=raw.source, sources=json.dumps([raw.source_ref]), source_ref=raw.source_ref,
            source_id=raw.source_id, url=raw.url, apply_url=raw.apply_url, title=raw.title.strip(),
            company=raw.company, location=raw.location, description=raw.description or "",
            published_at=raw.published_at, contract_hint=raw.contract_hint, remote=raw.remote_hint,
            first_seen=stamp, last_seen=stamp,
        )
        s.add(offer)
        s.flush()
        db.set_status(s, offer, "Nouvelle offre", f"détectée via {raw.source}")
        report.new += 1
        report.new_ids.append(offer.id)
        return offer
    # Offre déjà connue : on complète sans écraser ce qui est meilleur.
    srcs = json.loads(offer.sources or "[]")
    if raw.source_ref not in srcs:
        srcs.append(raw.source_ref)
        offer.sources = json.dumps(srcs)
    changed = False
    if len(raw.description or "") > len(offer.description or ""):
        offer.description = raw.description
        changed = True
    for attr in ("company", "location", "apply_url", "published_at", "contract_hint"):
        if getattr(offer, attr) in (None, "") and getattr(raw, attr, None):
            setattr(offer, attr, getattr(raw, attr))
            changed = True
    if offer.remote is None and raw.remote_hint:
        offer.remote = raw.remote_hint
    # Une source plus riche (ATS) remplace l'URL d'une alerte e-mail.
    if offer.source.startswith("alerte-") and not raw.source.startswith("alerte-"):
        offer.url, offer.source, offer.source_ref, offer.source_id = raw.url, raw.source, raw.source_ref, raw.source_id
        changed = True
    offer.last_seen = stamp
    if offer.expired and raw.source_ref == offer.source_ref:
        offer.expired = False
    if changed:
        offer.score_version = None  # à renoter
        offer.updated_at = stamp
        report.updated += 1
    s.add(offer)
    return offer


def run_source(job: sources.SourceJob, http: Http) -> RunReport:
    report = RunReport(job.ref)
    started = now()
    with db.session() as s:
        run = SourceRun(source=job.ref, started_at=started)
        s.add(run)
        s.commit()
        try:
            raws = job.run(http)
            report.fetched = len(raws)
            seen_ids = set()
            for raw in raws:
                if not raw.title or not raw.url:
                    continue
                upsert(s, raw, report)
                seen_ids.add(raw.source_id)
                report.kept += 1
            if job.complete_listing:
                report.expired = expire_missing(s, job.ref, seen_ids)
            run.ok = True
            run.message = f"{report.new} nouvelle(s), {report.updated} mise(s) à jour, {report.expired} retirée(s)"
        except SourceError as exc:
            report.ok, report.message = False, str(exc)
            s.rollback()  # annule les offres partielles ; le message est posé ensuite pour ne pas être effacé
            run.message = report.message[:500]
            s.add(run)
        except Exception as exc:  # noqa: BLE001 - une source en panne ne doit pas bloquer les autres
            log.exception("source %s en erreur", job.ref)
            report.ok, report.message = False, f"erreur inattendue : {type(exc).__name__}: {exc}"
            s.rollback()
            run.message = report.message[:500]
            s.add(run)
        run.finished_at = now()
        run.fetched, run.kept, run.new = report.fetched, report.kept, report.new
        db.log(s, "collecte", f"{job.ref} : {run.message}")
        s.add(run)
        s.commit()
    return report


def expire_missing(s: Session, source_ref: str, seen_ids: set[str]) -> int:
    """Une offre disparue de la page carrière de l'entreprise est considérée comme retirée."""
    n = 0
    for o in s.exec(select(Offer).where(Offer.source_ref == source_ref, Offer.expired == False)):  # noqa: E712
        if o.source_id not in seen_ids:
            o.expired = True
            if o.status in ("Nouvelle offre", "À analyser", "Sélectionnée", "Candidature à préparer"):
                db.set_status(s, o, "Offre expirée", "retirée de la page carrière")
            s.add(o)
            n += 1
    return n


def collect(only: str | None = None, http: Http | None = None) -> list[RunReport]:
    http = http or Http()
    reports = []
    for job in sources.jobs():
        if only and job.ref != only and not job.ref.startswith(only + ":"):
            continue
        reports.append(run_source(job, http))
    score_all()
    return reports


def scoring_context() -> tuple[dict, dict, dict, int | None, str]:
    p = prof.load()
    crit = config.read_yaml(config.CRITERIA_FILE)
    ev = prof.evidence(p)
    version = prof.fingerprint(p, crit, scoring.WEIGHTS)
    return p, crit, ev, prof.study_year(p), version


def score_offer(offer: Offer, crit: dict, ev: dict, year: int | None, version: str, today: date | None = None) -> None:
    result, extracted = scoring.evaluate(
        title=offer.title, description=offer.description or "", location_raw=offer.location,
        contract_hint=offer.contract_hint, remote_hint=offer.remote, company=offer.company,
        published=offer.published_at.date() if offer.published_at else None,
        criteria=crit, ev=ev, study_year=year, today=today,
    )
    offer.score = result.score
    offer.category = result.category
    offer.score_details = json.dumps(result.to_dict(), ensure_ascii=False)
    offer.extracted = json.dumps(extracted.to_dict(), ensure_ascii=False, default=str)
    offer.score_version = version


def score_all(force: bool = False) -> int:
    _, crit, ev, year, version = scoring_context()
    n = 0
    with db.session() as s:
        for o in s.exec(select(Offer)):
            if force or o.score_version != version:
                score_offer(o, crit, ev, year, version)
                if o.status == "Nouvelle offre" and o.category != "Incompatible":
                    db.set_status(s, o, "À analyser", f"score {o.score}/100 : {o.category}")
                s.add(o)
                n += 1
        if n:
            db.log(s, "notation", f"{n} offre(s) notée(s)")
        s.commit()
    return n


def add_manual(title: str, company: str | None, location: str | None, url: str | None, description: str) -> int:
    raw = RawOffer(source="manuel", source_ref="manuel", source_id=hashlib.sha1((url or title + (company or "")).encode()).hexdigest()[:12],
                   url=url or f"manuel:{title}:{company}", title=title, company=company, location=location,
                   description=description, published_at=datetime.now())
    report = RunReport("manuel")
    with db.session() as s:
        offer = upsert(s, raw, report)
        db.log(s, "ajout manuel", f"offre {offer.id}")
        s.commit()
        oid = offer.id
    score_all()
    return oid


def stale_applications(days: int) -> list[Offer]:
    """Candidatures envoyées sans nouvelle depuis « days » jours : à relancer."""
    limit = now() - timedelta(days=days)
    with db.session() as s:
        return list(s.exec(select(Offer).where(Offer.status.in_(["Envoyée", "Accusé de réception"]), Offer.updated_at < limit)))
