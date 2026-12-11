"""Préparation complète d'une candidature : CV, lettre, e-mail, présentation courte, vérifications."""

from __future__ import annotations

import json
import re
import shutil
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from jinja2 import Environment, FileSystemLoader
from sqlmodel import select

from .. import config, db, profile as prof
from ..db import APPLIED, Document, Offer, now
from ..skills import find_skills
from . import cv, facts as fct, letter, verify

HERE = Path(__file__).parent


class PrepError(RuntimeError):
    pass


def slug(text: str | None, fallback: str = "entreprise") -> str:
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    t = re.sub(r"[^A-Za-z0-9]+", "_", t).strip("_")
    return t[:40] or fallback


def folder(offer: Offer) -> Path:
    return config.DATA_DIR / "candidatures" / f"{offer.id}-{slug(offer.company)}"


@dataclass
class Prepared:
    cv_pdf: Path
    cv_tex: Path
    letter_pdf: Path
    flags: list[dict]
    generator: str
    notes: list[str]


def _allowed_corpus(profile: dict, chosen: list[fct.Fact]) -> str:
    cvp = profile.get("cv") or {}
    crit = config.read_yaml(config.CRITERIA_FILE)
    parts = [f.text for f in chosen]
    parts.append(f"{crit.get('duree_min_mois', '')} à {crit.get('duree_max_mois', '')} mois")
    parts.append(json.dumps(profile.get("recherche") or {}, ensure_ascii=False))
    parts += [cvp.get("profil", ""), json.dumps([e.get("puces_cv") or [] for e in profile.get("experiences") or []], ensure_ascii=False)]
    parts.append(profile.get("lettre_base") or "")  # tes propres mots : chiffres et outils autorisés
    parts += [json.dumps(profile.get("formation") or [], ensure_ascii=False), json.dumps(profile.get("identite") or {}, ensure_ascii=False)]
    return "\n".join(parts)


def verify_texts(profile: dict, evidence: dict, offer: Offer, chosen: list[fct.Fact], texts: dict[str, str], used_ids: list[str]) -> dict[str, list[dict]]:
    corpus = _allowed_corpus(profile, chosen)
    offer_text = f"{offer.title}\n{offer.company or ''}\n{offer.location or ''}\n{offer.description or ''}"
    team = [re.match(r"Projet « (.+?) »", f.text).group(1) for f in chosen if f.team and f.id in used_ids and f.text.startswith("Projet «")]
    limits = {"lettre": (200, 420), "email": (40, 160), "presentation": (15, 80)}
    out = {}
    for kind, text in texts.items():
        lo, hi = limits.get(kind, (0, 10_000))
        flags = verify.check(text, allowed_corpus=corpus, offer_text=offer_text, evidence=evidence, company=offer.company,
                             team_projects_used=team if kind == "lettre" else [], min_words=lo, max_words=hi)
        if kind == "presentation":
            flags = [f for f in flags if "entreprise" not in f.message]  # présentation réutilisable, sans nom d'entreprise
        out[kind] = [f.to_dict() for f in flags]
    return out


def render_letter_pdf(profile: dict, offer: Offer, paragraphs: list[str], dest: Path, english: bool) -> None:
    env = Environment(loader=FileSystemLoader(HERE / "templates"), autoescape=True)
    title = letter.clean_title(offer.title)
    html = env.get_template("lettre.html.j2").render(
        p=profile, cvp=profile.get("cv") or {}, company=offer.company, location=offer.location, title=title,
        paragraphs=paragraphs, date=letter.letter_date(), english=english, fonts=cv.FONTS.resolve().as_uri(),
    )
    cv.to_pdf(html, dest)


def prepare(offer_id: int, client=None) -> Prepared:
    p = prof.load()
    ev = prof.evidence(p)
    crit = config.read_yaml(config.CRITERIA_FILE)
    with db.session() as s:
        offer = s.get(Offer, offer_id)
        if not offer:
            raise PrepError("Offre introuvable.")
        if offer.status in APPLIED:
            raise PrepError("Une candidature a déjà été envoyée pour cette offre.")
        extracted = json.loads(offer.extracted or "{}")
        description = offer.description or ""
        offer_skills = {sk.name for sk in find_skills(f"{offer.title}\n{description}")}
        english = extracted.get("language") == "en"

        # 1. CV
        data = cv.build(p, ev, offer.title, description)
        out = folder(offer)
        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True)
        who = f"{slug(p['identite']['prenom'])}_{slug(p['identite']['nom'])}"
        cv_pdf = out / f"CV_{who}_{slug(offer.company)}.pdf"
        cv_tex = out / f"CV_{who}_{slug(offer.company)}.tex"
        notes = []
        original = (p.get("documents") or {}).get("cv_original")
        use_original = bool((p.get("cv") or {}).get("utiliser_original") and original and Path(original).exists())
        if use_original:
            shutil.copy2(original, cv_pdf)
            pages = 1
            notes.append("CV joint : ton CV importé, tel quel (option choisie dans ton profil).")
        else:
            pages = cv.to_pdf(cv.render_html(p, data), cv_pdf)
        if pages > 1 and not use_original:
            for pr in data.projects:
                pr.techs = ", ".join(pr.techs.split(", ")[:5])
            data.projects[-1].bullets = data.projects[-1].bullets[:1]
            pages = cv.to_pdf(cv.render_html(p, data), cv_pdf)
            notes.append("CV raccourci pour tenir sur une page (technologies et dernière puce du 2e projet).")
            if pages > 1:
                notes.append("Le CV dépasse une page : retire une puce dans le profil ou choisis un projet plus court.")
        cv_tex.write_text(cv.render_tex(p, data), encoding="utf-8")
        cv_choices = {
            "intitule": data.target,
            "projets": [{"titre": x.title, "raison": x.reason} for x in data.projects],
            "competences_mises_en_avant": data.emphasized,
            "competences_ajoutees": data.added_skills,
            "pages": pages,
        }

        # 2. Lettre, e-mail, présentation
        catalog = fct.catalog(p)
        chosen_projects = [pp for pp in (p.get("projets") or []) if (pp.get("titre_cv") or pp["titre"].replace(" — ", " -- ")) in {x.title for x in data.projects}]
        chosen = fct.facts_for_offer(catalog, offer_skills, chosen_projects)
        dur = letter.duration_label(extracted, crit)
        offer_dict = {"title": offer.title, "company": offer.company, "location": offer.location, "description": description,
                      "language": extracted.get("language"), "missions_hint": None if english else letter.missions_hint(description)}
        res = letter.generate(p, offer_dict, chosen, dur, client=client)
        notes += res.notes
        if english and not res.generator.startswith("ollama"):
            notes.append("Annonce en anglais : la lettre sans IA est en français. Avec Ollama, elle serait rédigée en anglais.")
        letter_pdf = out / f"Lettre_{who}_{slug(offer.company)}.pdf"
        render_letter_pdf(p, offer, res.paragraphs, letter_pdf, english and res.generator.startswith("ollama"))

        texts = {"lettre": res.text, "email": f"{res.email_subject}\n\n{res.email_body}", "presentation": res.pitch}
        flags = verify_texts(p, ev, offer, chosen, texts, res.used_facts)

        # 3. Enregistrement (remplace la préparation précédente)
        for old in s.exec(select(Document).where(Document.offer_id == offer.id)):
            s.delete(old)
        s.add(Document(offer_id=offer.id, kind="cv", content=json.dumps(cv_choices, ensure_ascii=False), pdf_path=str(cv_pdf), tex_path=str(cv_tex), generator="profil"))
        s.add(Document(offer_id=offer.id, kind="lettre", content=res.text, pdf_path=str(letter_pdf), flags=json.dumps(flags["lettre"], ensure_ascii=False),
                       generator=res.generator))
        s.add(Document(offer_id=offer.id, kind="email", content=texts["email"], flags=json.dumps(flags["email"], ensure_ascii=False), generator=res.generator))
        s.add(Document(offer_id=offer.id, kind="presentation", content=res.pitch, flags=json.dumps(flags["presentation"], ensure_ascii=False), generator=res.generator))
        s.add(Document(offer_id=offer.id, kind="faits", content=json.dumps([{"id": f.id, "texte": f.text} for f in chosen if f.id in res.used_facts or not res.generator.startswith("ollama")], ensure_ascii=False)))
        db.set_status(s, offer, "En attente de validation", f"dossier préparé ({res.generator})")
        db.log(s, "candidature préparée", f"offre {offer.id} · {res.generator}")
        s.commit()
        all_flags = [dict(f, document=k) for k, fl in flags.items() for f in fl]
        return Prepared(cv_pdf, cv_tex, letter_pdf, all_flags, res.generator, notes)


def update_text(doc_id: int, text: str) -> list[dict]:
    """Enregistre une correction faite par toi, revérifie, et régénère le PDF de la lettre."""
    p = prof.load()
    ev = prof.evidence(p)
    with db.session() as s:
        doc = s.get(Document, doc_id)
        if not doc or doc.kind not in ("lettre", "email", "presentation"):
            raise PrepError("Document introuvable.")
        offer = s.get(Offer, doc.offer_id)
        facts_doc = s.exec(select(Document).where(Document.offer_id == offer.id, Document.kind == "faits")).first()
        catalog = {f.id: f for f in fct.catalog(p)}
        ids = [x["id"] for x in json.loads(facts_doc.content)] if facts_doc else []
        chosen = [catalog[i] for i in ids if i in catalog] or list(catalog.values())
        text = text.replace("\r\n", "\n").strip()
        flags = verify_texts(p, ev, offer, chosen, {doc.kind: text}, ids)[doc.kind]
        doc.content, doc.flags, doc.updated_at, doc.validated_at = text, json.dumps(flags, ensure_ascii=False), now(), None
        if doc.kind == "lettre" and doc.pdf_path:
            english = json.loads(offer.extracted or "{}").get("language") == "en" and doc.generator.startswith("ollama")
            render_letter_pdf(p, offer, [x.strip() for x in text.split("\n\n") if x.strip()], Path(doc.pdf_path), english)
        if offer.status == "Prête à envoyer":
            db.set_status(s, offer, "En attente de validation", "document modifié après validation")
        s.add(doc)
        db.log(s, "document modifié", f"offre {offer.id} · {doc.kind}")
        s.commit()
        return flags


def validate(offer_id: int) -> None:
    with db.session() as s:
        offer = s.get(Offer, offer_id)
        docs = s.exec(select(Document).where(Document.offer_id == offer_id)).all()
        if not docs:
            raise PrepError("Aucun dossier préparé pour cette offre.")
        errors = [d.kind for d in docs if any(f["level"] == "erreur" for f in json.loads(d.flags or "[]"))]
        if errors:
            raise PrepError("Corrige d'abord les erreurs signalées dans : " + ", ".join(sorted(set(errors))) + ".")
        stamp = now()
        for d in docs:
            d.validated_at = stamp
            s.add(d)
        db.set_status(s, offer, "Prête à envoyer", "dossier relu et validé")
        db.log(s, "dossier validé", f"offre {offer_id}")
        s.commit()
