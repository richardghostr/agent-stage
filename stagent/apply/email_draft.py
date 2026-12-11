"""Candidature par e-mail : crée un BROUILLON dans ton Gmail (CV et lettre joints). Tu l'envoies toi-même."""

from __future__ import annotations

import imaplib
import re
import time
from email.message import EmailMessage
from pathlib import Path

from sqlmodel import select

from .. import config, db
from ..db import Document, Offer

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
IGNORED = re.compile(r"(noreply|no-reply|ne-pas-repondre|donotreply|privacy|dpo|rgpd|gdpr|support@|example\.)", re.I)


class DraftError(RuntimeError):
    pass


def recruiter_email(description: str) -> str | None:
    """Adresse de candidature citée dans l'annonce (hors adresses techniques)."""
    for m in EMAIL_RE.finditer(description or ""):
        if not IGNORED.search(m.group(0)):
            return m.group(0)
    return None


def build(offer_id: int, to: str) -> EmailMessage:
    if not EMAIL_RE.fullmatch(to.strip()):
        raise DraftError("Adresse du destinataire invalide.")
    with db.session() as s:
        offer = s.get(Offer, offer_id)
        docs = {d.kind: d for d in s.exec(select(Document).where(Document.offer_id == offer_id))}
    if not offer or "email" not in docs:
        raise DraftError("Prépare d'abord le dossier de candidature.")
    if offer.status != "Prête à envoyer":
        raise DraftError("Valide d'abord le dossier (statut « Prête à envoyer »).")
    subject, _, body = docs["email"].content.partition("\n\n")
    msg = EmailMessage()
    msg["To"] = to.strip()
    msg["From"] = config.secret("GMAIL_ADRESSE") or ""
    msg["Subject"] = subject.strip()
    msg.set_content(body.strip())
    for kind in ("cv", "lettre"):
        d = docs.get(kind)
        if d and d.pdf_path and Path(d.pdf_path).exists():
            msg.add_attachment(Path(d.pdf_path).read_bytes(), maintype="application", subtype="pdf", filename=Path(d.pdf_path).name)
    return msg


def drafts_folder(box) -> str:
    """Nom du dossier Brouillons (« [Gmail]/Brouillons » sur un compte en français)."""
    typ, data = box.list()
    for raw in data or []:
        line = raw.decode(errors="replace") if isinstance(raw, bytes) else str(raw)
        if "\\Drafts" in line:
            m = re.search(r'"([^"]+)"\s*$', line) or re.search(r"(\S+)\s*$", line)
            if m:
                return m.group(1)
    return "[Gmail]/Drafts"


def create(offer_id: int, to: str, imap_factory=imaplib.IMAP4_SSL) -> str:
    user, password = config.secret("GMAIL_ADRESSE"), config.secret("GMAIL_MOT_DE_PASSE_APPLICATION")
    if not (user and password):
        raise DraftError("Gmail n'est pas configuré dans .env.")
    msg = build(offer_id, to)
    box = imap_factory("imap.gmail.com")
    try:
        box.login(user, password)
        folder = drafts_folder(box)
        typ, _ = box.append(f'"{folder}"', "(\\Draft)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
        if typ != "OK":
            raise DraftError("Gmail a refusé la création du brouillon.")
    except imaplib.IMAP4.error as exc:
        raise DraftError(f"Connexion Gmail refusée : {exc}") from exc
    finally:
        try:
            box.logout()
        except Exception:  # noqa: BLE001
            pass
    with db.session() as s:
        db.log(s, "brouillon Gmail créé", f"offre {offer_id}")
        s.commit()
    return folder
