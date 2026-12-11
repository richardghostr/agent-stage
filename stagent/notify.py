"""Notifications par e-mail (SMTP Gmail, mot de passe d'application)."""

from __future__ import annotations

import html
import smtplib
from email.message import EmailMessage

from sqlmodel import select

from . import config, db
from .db import Offer, now
from .pipeline import stale_applications


class NotifyError(RuntimeError):
    pass


def send(subject: str, text: str, html_body: str, smtp_factory=smtplib.SMTP) -> None:
    user = config.secret("GMAIL_ADRESSE")
    password = config.secret("GMAIL_MOT_DE_PASSE_APPLICATION")
    to = config.secret("NOTIF_DESTINATAIRE") or user
    if not (user and password):
        raise NotifyError("GMAIL_ADRESSE et GMAIL_MOT_DE_PASSE_APPLICATION manquent dans .env")
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, user, to
    msg.set_content(text)
    msg.add_alternative(html_body, subtype="html")
    with smtp_factory("smtp.gmail.com", 587, timeout=30) as smtp:
        smtp.starttls()
        smtp.login(user, password)
        smtp.send_message(msg)


def _row(o: Offer, base: str) -> tuple[str, str]:
    where = " · ".join(x for x in (o.company, o.location) if x)
    text = f"- [{o.score}] {o.title} — {where}\n  {base}/offres/{o.id}"
    h = (f'<tr><td style="padding:6px 10px;font-weight:700">{o.score}</td>'
         f'<td style="padding:6px 10px"><a href="{base}/offres/{o.id}">{html.escape(o.title)}</a><br>'
         f'<span style="color:#666">{html.escape(where)} · {html.escape(o.category or "")}</span></td></tr>')
    return text, h


def digest(only_new: bool = True, send_fn=send) -> int:
    """Envoie les offres pertinentes pas encore signalées, plus les relances dues. Renvoie le nombre d'offres."""
    settings = config.app_settings()
    cats = settings["notifications"]["categories"]
    srv = settings["serveur"]
    base = f"http://{srv['hote']}:{srv['port']}"
    with db.session() as s:
        q = select(Offer).where(Offer.category.in_(cats), Offer.expired == False)  # noqa: E712
        if only_new:
            q = q.where(Offer.notified_at == None)  # noqa: E711
        offers = sorted(s.exec(q), key=lambda o: -(o.score or 0))
        reminders = stale_applications(int(settings["notifications"]["relance_apres_jours"]))
        if not offers and not reminders:
            return 0
        rows = [_row(o, base) for o in offers]
        rem = [_row(o, base) for o in reminders]
        n = len(offers)
        subject = f"Stage : {n} nouvelle(s) offre(s) pertinente(s)" if n else "Stage : candidatures à relancer"
        text = "\n".join(r[0] for r in rows)
        body = ""
        if rows:
            body += f"<h2 style='font-family:sans-serif'>{n} offre(s) à regarder</h2><table>{''.join(r[1] for r in rows)}</table>"
        if rem:
            text += "\n\nÀ relancer :\n" + "\n".join(r[0] for r in rem)
            body += f"<h2 style='font-family:sans-serif'>À relancer ({len(rem)})</h2><table>{''.join(r[1] for r in rem)}</table>"
        body += "<p style='color:#888;font-family:sans-serif'>Envoyé par ton agent de stage. Rien n'a été envoyé à un recruteur.</p>"
        send_fn(subject, text, f"<div style='font-family:sans-serif'>{body}</div>")
        stamp = now()
        for o in offers:
            o.notified_at = stamp
            s.add(o)
        db.log(s, "notification", f"{n} offre(s), {len(rem)} relance(s)")
        s.commit()
        return n
