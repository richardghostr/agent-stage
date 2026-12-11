"""Registre des sources configurées dans config/sources.yaml."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .. import config
from . import aggregators, ats, email_alerts
from .base import Http, RawOffer, SourceError


@dataclass
class SourceJob:
    ref: str  # identifiant stable, ex. « lever:mistral »
    label: str
    run: Callable[[Http], list[RawOffer]]
    # Liste exhaustive des offres de la source à chaque passage : permet de repérer les offres retirées.
    complete_listing: bool = False


def configured() -> dict:
    return config.read_yaml(config.SOURCES_FILE)


def jobs(settings: dict | None = None) -> list[SourceJob]:
    settings = settings if settings is not None else configured()
    out: list[SourceJob] = []
    for b in settings.get("pages_carrieres") or []:
        if b.get("active", True) is False:
            continue
        platform, board, company = b["plateforme"], str(b["id"]), b.get("entreprise")
        fetcher = ats.FETCHERS.get(platform)
        if not fetcher:
            continue
        out.append(SourceJob(f"{platform}:{board}", f"{company or board} ({platform})",
                             (lambda http, f=fetcher, bd=board, c=company: f(http, bd, c)), complete_listing=True))
    adz = settings.get("adzuna") or {}
    if adz.get("active"):
        out.append(SourceJob("adzuna", "Adzuna", lambda http, s=adz: aggregators.adzuna(http, s)))
    ft = settings.get("france_travail") or {}
    if ft.get("active"):
        out.append(SourceJob("france-travail", "France Travail", lambda http, s=ft: aggregators.france_travail(http, s)))
    al = settings.get("alertes_email") or {}
    if al.get("active"):
        out.append(SourceJob("email", "Alertes e-mail", lambda http, s=al: email_alerts.fetch(s)))
    return out


__all__ = ["Http", "RawOffer", "SourceError", "SourceJob", "jobs", "configured"]
