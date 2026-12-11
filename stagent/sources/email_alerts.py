"""Alertes e-mail des plateformes (LinkedIn, Welcome to the Jungle, Indeed, JobTeaser…).

Ces plateformes n'ont pas d'API publique d'offres et interdisent le scraping. En revanche,
elles t'envoient elles-mêmes des alertes par e-mail : on lit ces e-mails dans ta boîte
(IMAP, lecture seule) et on en extrait les liens d'offres.

On ne visite pas les pages des plateformes. Une offre venue d'une alerte a donc souvent
un titre, une entreprise et un lieu, mais pas de description : tu peux la coller dans
la fiche de l'offre pour obtenir un score complet.
"""

from __future__ import annotations

import email
import imaplib
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.header import decode_header, make_header
from email.message import Message
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qs, unquote, urlparse

from bs4 import BeautifulSoup

from .. import config
from .base import RawOffer, SourceError


@dataclass
class Platform:
    key: str
    label: str
    senders: tuple[str, ...]
    pattern: re.Pattern[str]

    def canonical(self, m: re.Match[str]) -> tuple[str, str]:
        """Identifiant stable et URL propre d'une offre."""
        if self.key == "linkedin":
            return m.group(1), f"https://www.linkedin.com/jobs/view/{m.group(1)}/"
        if self.key == "indeed":
            return m.group(1), f"https://fr.indeed.com/viewjob?jk={m.group(1)}"
        if self.key == "wttj":
            return f"{m.group(1)}/{m.group(2)}", f"https://www.welcometothejungle.com/fr/companies/{m.group(1)}/jobs/{m.group(2)}"
        if self.key == "jobteaser":
            slug = m.group(2) or ""
            return m.group(1), f"https://www.jobteaser.com/fr/job-offers/{m.group(1)}" + (f"-{slug}" if slug else "")
        return m.group(0), m.group(0)


PLATFORMS = [
    Platform("linkedin", "LinkedIn", ("linkedin.com",), re.compile(r"linkedin\.com/(?:comm/)?jobs/view/(\d{6,})")),
    Platform("indeed", "Indeed", ("indeed.com", "indeed.fr"), re.compile(r"indeed\.[a-z.]+/[^\s\"'<>]*?[?&](?:amp;)?jk=([0-9a-f]{12,20})")),
    Platform("wttj", "Welcome to the Jungle", ("welcometothejungle.com", "wttj.co"),
             re.compile(r"welcometothejungle\.com/(?:[a-z]{2}/)?companies/([\w-]+)/jobs/([\w-]+)")),
    Platform("jobteaser", "JobTeaser", ("jobteaser.com",),
             re.compile(r"jobteaser\.com/(?:[a-z]{2}/)?job-offers/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?:-([\w-]+))?")),
]
PLATFORM_BY_KEY = {p.key: p for p in PLATFORMS}


def _unwrap(href: str) -> str:
    """Certaines alertes encapsulent le lien réel dans un paramètre (url=, u=, redirect=)."""
    href = href.replace("&amp;", "&")
    q = parse_qs(urlparse(href).query)
    for key in ("url", "u", "redirect", "redirect_url", "target", "dest"):
        if key in q and q[key][0].startswith("http"):
            return unquote(q[key][0])
    return href


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip(" ·-|‌ ")


def _title_from_slug(slug: str) -> tuple[str, str | None]:
    """« stage-data-scientist_paris_ABC » -> (« Stage data scientist », « Paris »)."""
    parts = slug.split("_")
    title = parts[0].replace("-", " ").strip().capitalize()
    city = parts[1].replace("-", " ").title() if len(parts) > 1 else None
    return title, city


NOISE = re.compile(r"^(voir|view|postuler|apply|see|plus|more|offre|job|jobs|cliquez|click|\d+ (?:new )?(?:jobs|offres))\b", re.I)


def parse_message_html(html: str, platform: Platform, received: datetime | None = None) -> list[RawOffer]:
    soup = BeautifulSoup(html, "html.parser")
    offers: dict[str, RawOffer] = {}
    for a in soup.find_all("a", href=True):
        href = _unwrap(a["href"])
        m = platform.pattern.search(href)
        if not m:
            continue
        oid, url = platform.canonical(m)
        title = _clean(a.get_text(" "))
        # Lignes de texte du bloc de l'offre (titre, entreprise, lieu…)
        block = a
        for _ in range(4):
            if block.parent is None:
                break
            block = block.parent
            lines = [_clean(x) for x in block.get_text("\n").split("\n")]
            lines = [x for x in lines if x and len(x) < 140]
            if len(lines) >= 3:
                break
        else:
            lines = []
        if not title or NOISE.match(title) or len(title) < 4:
            title = next((x for x in lines if not NOISE.match(x) and len(x) > 4), "")
        company = location = None
        if title in lines:
            after = [x for x in lines[lines.index(title) + 1:] if not NOISE.match(x)]
            company = after[0] if after else None
            location = after[1] if len(after) > 1 else None
        if platform.key == "wttj":
            slug_title, city = _title_from_slug(m.group(2))
            title = title or slug_title
            company = company or m.group(1).replace("-", " ").title()
            location = location or city
        if not title:
            continue
        existing = offers.get(oid)
        if existing and len(existing.title) >= len(title):
            continue
        offers[oid] = RawOffer(
            source=f"alerte-{platform.key}", source_ref=f"email:{platform.key}", source_id=oid,
            url=url, title=title[:200], company=company, location=location,
            published_at=received, extra={"plateforme": platform.label},
        )
    return list(offers.values())


def _html_of(msg: Message) -> str:
    html, text = "", ""
    for part in msg.walk():
        ctype = part.get_content_type()
        if part.get_content_maintype() == "multipart":
            continue
        payload = part.get_payload(decode=True) or b""
        charset = part.get_content_charset() or "utf-8"
        try:
            decoded = payload.decode(charset, errors="replace")
        except LookupError:
            decoded = payload.decode("utf-8", errors="replace")
        if ctype == "text/html":
            html += decoded
        elif ctype == "text/plain":
            text += decoded
    if html:
        return html
    # Texte brut : on fabrique des liens pour réutiliser le même analyseur.
    return "".join(f'<p><a href="{u}">{u}</a></p>' for u in re.findall(r"https?://\S+", text))


def platform_of(sender: str) -> Platform | None:
    s = sender.lower()
    return next((p for p in PLATFORMS if any(d in s for d in p.senders)), None)


def parse_message(raw: bytes) -> list[RawOffer]:
    msg = email.message_from_bytes(raw)
    sender = str(make_header(decode_header(msg.get("From", ""))))
    platform = platform_of(sender)
    if not platform:
        return []
    try:
        received = parsedate_to_datetime(msg.get("Date")).replace(tzinfo=None)
    except (TypeError, ValueError):
        received = None
    return parse_message_html(_html_of(msg), platform, received)


def fetch(settings: dict, imap_factory=imaplib.IMAP4_SSL) -> list[RawOffer]:
    user = config.secret("GMAIL_ADRESSE")
    password = config.secret("GMAIL_MOT_DE_PASSE_APPLICATION")
    if not (user and password):
        raise SourceError("accès Gmail absent : renseigne GMAIL_ADRESSE et GMAIL_MOT_DE_PASSE_APPLICATION dans .env")
    days = int(settings.get("jours", 3))
    keys = settings.get("plateformes") or [p.key for p in PLATFORMS]
    since = (datetime.now() - timedelta(days=days)).strftime("%d-%b-%Y")
    out: dict[str, RawOffer] = {}
    try:
        box = imap_factory(settings.get("serveur", "imap.gmail.com"))
        box.login(user, password)
    except imaplib.IMAP4.error as exc:
        raise SourceError(f"connexion Gmail refusée : vérifie le mot de passe d'application ({exc})") from exc
    try:
        box.select(settings.get("dossier", "INBOX"), readonly=True)
        for key in keys:
            platform = PLATFORM_BY_KEY.get(key)
            if not platform:
                continue
            for domain in platform.senders:
                typ, data = box.search(None, "SINCE", since, "FROM", domain)
                if typ != "OK":
                    continue
                for num in data[0].split()[-200:]:
                    typ, msg_data = box.fetch(num, "(BODY.PEEK[])")
                    if typ != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                        continue
                    for o in parse_message(msg_data[0][1]):
                        out.setdefault(o.source_ref + o.source_id, o)
    finally:
        try:
            box.logout()
        except Exception:  # noqa: BLE001
            pass
    return list(out.values())
