"""Navigateur de l'agent et tes connexions aux sites carrières.

L'agent a SON propre navigateur (profil dans data/navigateur), séparé de ton Chrome habituel :
- tu t'y connectes une fois à chaque site carrière (Workday, Taleo, SuccessFactors, sites d'entreprises…) ;
- tes connexions y restent, comme dans un navigateur normal ;
- une copie des cookies (data/session.json, jamais publiée : data/ est exclu de Git) permet aux analyses
  et aux envois en arrière-plan de voir les formulaires comme toi, connecté.

Pourquoi pas ton Chrome principal ? Chrome verrouille son profil quand il est ouvert, les versions récentes
refusent d'être pilotées sur le profil par défaut, et l'agent n'a pas à avoir accès à tout ton compte Google.
L'agent ne saisit jamais un mot de passe : c'est toi qui te connectes dans sa fenêtre.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from pathlib import Path

from .. import config

_visible_lock = threading.Lock()  # un seul navigateur visible à la fois (profil partagé)
_helper: dict = {"open": False}


def profile_dir() -> Path:
    return config.DATA_DIR / "navigateur"


def state_file() -> Path:
    return config.DATA_DIR / "session.json"


def launch_visible(pw):
    """Fenêtre visible sur le profil de l'agent. Utilise Google Chrome s'il est installé, sinon Chromium."""
    kw = {"headless": False, "viewport": None, "accept_downloads": True}
    try:
        return pw.chromium.launch_persistent_context(str(profile_dir()), channel="chrome", **kw)
    except Exception:  # noqa: BLE001 - Chrome absent : Chromium de Playwright
        return pw.chromium.launch_persistent_context(str(profile_dir()), **kw)


def new_headless_context(pw):
    """Contexte invisible qui reprend tes connexions enregistrées (s'il y en a)."""
    browser = pw.chromium.launch()
    st = state_file()
    try:
        ctx = browser.new_context(storage_state=str(st)) if st.exists() else browser.new_context()
    except Exception:  # noqa: BLE001 - fichier abîmé : sans connexion plutôt que pas du tout
        ctx = browser.new_context()
    return ctx


def save(ctx) -> None:
    """Copie des connexions du navigateur visible, pour les passages en arrière-plan."""
    try:
        st = state_file()
        st.parent.mkdir(parents=True, exist_ok=True)
        tmp = st.with_suffix(".tmp")
        ctx.storage_state(path=str(tmp))
        tmp.replace(st)
    except Exception:  # noqa: BLE001 - fenêtre déjà fermée
        pass


class Saver:
    """Enregistre les connexions toutes les quelques secondes pendant qu'une fenêtre est ouverte."""

    def __init__(self, ctx, every: float = 10.0):
        self.ctx, self.every, self.last = ctx, every, 0.0

    def __call__(self) -> None:
        if time.monotonic() - self.last >= self.every:
            self.last = time.monotonic()
            save(self.ctx)


def summary() -> dict:
    """Sites où une connexion est enregistrée (domaines des cookies), et date de mise à jour."""
    st = state_file()
    if not st.exists():
        return {"exists": False, "sites": [], "updated": None}
    try:
        data = json.loads(st.read_text(encoding="utf-8"))
    except ValueError:
        return {"exists": False, "sites": [], "updated": None}
    sites: dict[str, int] = {}
    for c in data.get("cookies") or []:
        dom = (c.get("domain") or "").lstrip(".")
        parts = dom.split(".")
        base = ".".join(parts[-3:]) if len(parts) > 2 and parts[-2] in ("co", "com") else ".".join(parts[-2:])
        if base:
            sites[base] = sites.get(base, 0) + 1
    noise = {"google-analytics.com", "doubleclick.net", "googletagmanager.com", "facebook.com", "hotjar.com", "linkedin.com"}
    names = sorted(d for d in sites if d not in noise)
    return {"exists": True, "sites": names, "updated": datetime.fromtimestamp(st.stat().st_mtime)}


def open_for_login(url: str | None, pw_factory=None, max_minutes: int = 60) -> bool:
    """Ouvre le navigateur de l'agent (arrière-plan) pour que tu te connectes. False s'il est déjà ouvert."""
    if not _visible_lock.acquire(blocking=False):
        return False

    def job():
        from playwright.sync_api import sync_playwright

        _helper["open"] = True
        try:
            with (pw_factory or sync_playwright)() as pw:
                ctx = launch_visible(pw)
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                if url:
                    try:
                        page.goto(url, wait_until="domcontentloaded", timeout=30_000)
                    except Exception:  # noqa: BLE001
                        pass
                saver = Saver(ctx, every=5)
                deadline = time.monotonic() + max_minutes * 60
                while time.monotonic() < deadline:
                    if not ctx.pages:
                        break
                    saver()
                    time.sleep(1)
                save(ctx)
                try:
                    ctx.close()
                except Exception:  # noqa: BLE001
                    pass
        finally:
            _helper["open"] = False
            _visible_lock.release()

    threading.Thread(target=job, daemon=True, name="navigateur").start()
    return True


def is_open() -> bool:
    return _helper["open"] or _visible_lock.locked()
