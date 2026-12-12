"""Éléments communs aux sources d'offres."""

from __future__ import annotations

import html
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

log = logging.getLogger("stagent.sources")

USER_AGENT = "agent-stage/0.1 (outil personnel de recherche de stage)"


class SourceError(RuntimeError):
    """Erreur d'une source, avec un message compréhensible."""


@dataclass
class RawOffer:
    source: str  # « lever », « adzuna », « linkedin-alerte »…
    source_ref: str  # « lever:mistral », « adzuna », « email:linkedin »
    source_id: str
    url: str
    title: str
    company: str | None = None
    location: str | None = None
    description: str = ""
    apply_url: str | None = None
    published_at: datetime | None = None
    contract_hint: str | None = None
    remote_hint: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def html_to_text(raw: str | None) -> str:
    """Texte lisible depuis du HTML (y compris du HTML échappé, comme chez Greenhouse)."""
    if not raw:
        return ""
    if "&lt;" in raw and "<" not in raw:
        raw = html.unescape(raw)
    soup = BeautifulSoup(raw, "html.parser")
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for tag in soup.find_all(["p", "li", "h1", "h2", "h3", "h4", "div", "tr"]):
        tag.insert_before("\n")
        if tag.name == "li":
            tag.insert(0, "• ")
    text = soup.get_text()
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return text.strip()


def parse_date(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)):  # millisecondes (Lever)
            return datetime.fromtimestamp(value / 1000, tz=timezone.utc).replace(tzinfo=None)
        s = str(value).replace("Z", "+00:00")
        d = datetime.fromisoformat(s)
        return d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d
    except (ValueError, OSError):
        return None


class Http:
    """Client HTTP prudent et partagé entre threads.

    - délai minimal entre deux requêtes vers un même site (les sites différents sont interrogés en parallèle) ;
    - connexions réutilisées (keep-alive, HTTP/1.1), compression acceptée ;
    - nouvelles tentatives limitées, erreurs lisibles.
    """

    def __init__(self, client: httpx.Client | None = None, delay: float = 1.0, retries: int = 2):
        self.client = client or httpx.Client(
            timeout=httpx.Timeout(20, connect=8), follow_redirects=True,
            headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip, deflate"},
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
        self.delay = delay
        self.retries = retries
        self._next: dict[str, float] = {}
        self._lock = threading.Lock()

    def _wait_turn(self, url: str) -> None:
        """Réserve le prochain créneau pour ce site, puis attend hors du verrou."""
        if not self.delay:
            return
        host = urlparse(url).netloc
        with self._lock:
            t = time.monotonic()
            slot = max(t, self._next.get(host, 0.0))
            self._next[host] = slot + self.delay
        if slot > t:
            time.sleep(slot - t)

    def get_text(self, url: str, **kw) -> str:
        return self._request("GET", url, **kw).text

    def get_json(self, url: str, **kw) -> Any:
        r = self._request("GET", url, **kw)
        try:
            return r.json()
        except ValueError as exc:
            kind = r.headers.get("content-type", "inconnu").split(";")[0]
            raise SourceError(f"réponse illisible ({kind}, {len(r.content)} octets) sur {_short(url)} : "
                              "la plateforme a peut-être changé ou bloque les requêtes automatiques") from exc

    def post_form(self, url: str, data: dict, **kw) -> Any:
        return self._request("POST", url, data=data, **kw).json()

    def _request(self, method: str, url: str, **kw) -> httpx.Response:
        last_exc: Exception | None = None
        for attempt in range(self.retries + 1):
            self._wait_turn(url)
            try:
                r = self.client.request(method, url, **kw)
            except httpx.HTTPError as exc:
                last_exc = exc
                time.sleep(2 * (attempt + 1) if self.delay else 0)
                continue
            if r.status_code in (429, 500, 502, 503, 504) and attempt < self.retries:
                time.sleep((5 * (attempt + 1)) if self.delay else 0)
                continue
            if r.status_code == 404:
                raise SourceError(f"introuvable (404) : vérifie l'identifiant de la page carrière ({_short(url)})")
            if r.status_code in (401, 403):
                raise SourceError(f"accès refusé ({r.status_code}) : clé d'API absente ou invalide ({_short(url)})")
            if r.status_code >= 400:
                raise SourceError(f"erreur {r.status_code} sur {_short(url)}")
            return r
        raise SourceError(f"connexion impossible à {_short(url)} : {last_exc}")


def _short(url: str) -> str:
    return re.sub(r"(app_key|client_secret|app_id)=[^&]+", r"\1=***", url.split("#")[0])[:120]


# Offres gardées : stages et alternances (le choix final dépend de « contrat » dans tes critères).
INTERN_RE = re.compile(r"\b(stage|stagiaire|intern|internship|interns|trainee|praktikum|working student|alternance|alternant|alternante|"
                       r"apprentissage|apprenti|apprentie|apprenticeship|work[- ]study)\b", re.I)


def looks_like_internship(*fields: str | None) -> bool:
    return any(f and INTERN_RE.search(f) for f in fields)
