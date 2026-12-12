"""Pré-remplissage des formulaires sur des pages locales d'exemple (aucun site réel)."""

import json
from pathlib import Path

import pytest
from sqlmodel import select

from stagent import config, db, pipeline
from stagent.apply import email_draft, fields as fl, filler, runner
from stagent.db import ApplicationRun, Document, Offer
from stagent.docgen import package

FIX = Path(__file__).parent / "fixtures"
DESC = ("Missions : modèles de machine learning en Python avec pandas et scikit-learn, déploiement Docker. "
        "Stage de 6 mois à partir d'avril 2027, Bac+4/5, Paris. Candidature à jobs@acme-exemple.fr ou dpo@acme-exemple.fr.") * 2


class Down:
    model = "x"

    def json(self, *a):
        from stagent import llm
        raise llm.LLMUnavailable("hors ligne")


def ready_offer(fixture: str, answers: dict | None = None) -> int:
    url = (FIX / fixture).resolve().as_uri()
    title = "Stage Data Scientist " + fixture.split("_")[1].split(".")[0]  # une offre distincte par page d'exemple
    oid = pipeline.add_manual(title, "Acme", "Paris", url, DESC)
    package.prepare(oid, client=Down())
    package.validate(oid)
    if answers:
        p = config.read_yaml(config.PROFILE_FILE)
        p["reponses_formulaires"].update(answers)
        config.write_yaml(config.PROFILE_FILE, p)
    return oid


def plan(run_id):
    with db.session() as s:
        run = s.get(ApplicationRun, run_id)
        return run, {f["label"]: f for f in json.loads(run.fields)}


def test_targets_and_blocked_platforms():
    assert filler.target("https://jobs.lever.co/acme/123", None, "lever").url == "https://jobs.lever.co/acme/123/apply"
    assert filler.target("https://jobs.ashbyhq.com/acme/abc", None, "ashby").url.endswith("/application")
    t = filler.target("https://www.linkedin.com/jobs/view/1/", None, "alerte-linkedin")
    assert t.blocked and "LinkedIn" in t.blocked
    wd = filler.target("https://acme.wd3.myworkdayjobs.com/x", None, "manuel")
    assert not wd.blocked and wd.account == "Workday"  # site à compte : pré-remplissage dans la fenêtre, jamais d'envoi auto


def test_classification_fr_en():
    c = fl.classify
    assert c("Prénom", "text") == "first_name" and c("Last name", "text") == "last_name"
    assert c("Adresse e-mail *", "email") == "email" and c("Resume/CV", "file") == "resume_file"
    assert c("Cover letter", "file") == "cover_file" and c("Êtes-vous autorisé à travailler en France ?", "radio") == "authorization"
    assert c("Gender (optional)", "select") == "eeo" and c("J'accepte la politique de confidentialité", "checkbox") == "consent"
    assert fl.pick_option(["Select...", "Yes", "No"], "Oui") == "Yes"
    assert fl.pick_option(["A", "B"], "Oui") is None


def test_dossier_must_be_validated_first(workspace):
    oid = pipeline.add_manual("Stage Data", "Acme", "Paris", (FIX / "form_lever.html").resolve().as_uri(), DESC)
    with pytest.raises(runner.ApplyError, match="dossier"):
        runner.analyse(oid)


def test_analyse_lists_fields_without_filling(workspace):
    oid = ready_offer("form_lever.html")
    run, f = plan(runner.analyse(oid))
    assert run.state == "analysée" and not run.captcha and not run.login
    assert f["Full name"]["value"] == "Camille Martin"
    assert f["Resume/CV"]["status"] == "rempli" and f["Resume/CV"]["value"].endswith(".pdf")
    assert f["How did you hear about us?"]["value"] == "Site carrière de l'entreprise" or f["How did you hear about us?"]["status"] in ("manquant",)
    # Réponses inconnues : signalées, jamais inventées.
    assert f["Are you legally authorized to work in France?"]["status"] == "manquant"
    assert f["What is your favourite dataset?"]["status"] == "manquant"
    # Consentement et diversité : laissés à l'utilisateur.
    assert f["I agree to the privacy policy"]["status"] == "à toi"
    assert f["Gender (optional)"]["status"] == "à toi"


def test_fill_stops_before_submit(workspace):
    oid = ready_offer("form_lever.html", {"autorise_a_travailler_en_france": "Oui"})
    runner.save_answers([("What is your favourite dataset?", "Les données BAAC des accidents de la route")])
    run_id = runner.start_fill(oid, visible=False, timeout_s=4, wait=True)
    run, f = plan(run_id)
    assert run.state == "délai dépassé"  # personne n'a cliqué : l'agent n'envoie jamais lui-même
    assert f["Are you legally authorized to work in France?"]["value"] == "Yes"
    assert f["What is your favourite dataset?"]["source"] == "réponse déjà donnée"
    assert f["Earliest start date"]["status"] == "rempli"
    assert all(x["status"] != "à vérifier" for x in f.values()), [x for x in f.values() if x["status"] == "à vérifier"]
    with db.session() as s:
        assert s.get(Offer, oid).status == "Prête à envoyer"


def test_confirmation_marks_sent(workspace):
    oid = ready_offer("form_lever.html", {"autorise_a_travailler_en_france": "Oui"})
    with db.session() as s:
        o = s.get(Offer, oid)
        o.apply_url = (FIX / "form_lever.html").resolve().as_uri() + "#utilisateur-envoie"
        s.add(o)
        s.commit()
    run_id = runner.start_fill(oid, visible=False, timeout_s=20, wait=True)
    run, _ = plan(run_id)
    assert run.state == "confirmée", run.message
    assert "Thank you for applying" in run.confirmation and "CV_Camille_Martin_Acme.pdf" in run.confirmation
    with db.session() as s:
        assert s.get(Offer, oid).status == "Envoyée"
    with pytest.raises(runner.ApplyError, match="déjà"):
        runner.start_fill(oid, visible=False)


def test_login_and_captcha_are_detected(workspace):
    oid = ready_offer("form_login.html")
    run, _ = plan(runner.analyse(oid))
    assert run.login and run.state == "bloquée"
    oid2 = ready_offer("form_captcha.html")
    run, f = plan(runner.analyse(oid2))
    assert run.captcha and "CAPTCHA" in run.message
    assert f["Prénom"]["value"] == "Camille" and f["Nom"]["value"] == "Martin"


def test_manual_sheet_for_blocked_platform(workspace):
    oid = pipeline.add_manual("Stage Data Scientist", "Acme", "Paris", "https://www.linkedin.com/jobs/view/42/", DESC)
    package.prepare(oid, client=Down())
    package.validate(oid)
    with pytest.raises(runner.ApplyError, match="LinkedIn"):
        runner.start_fill(oid)
    sheet = runner.manual_sheet(oid)
    assert "LinkedIn" in sheet["raison"] and sheet["fichiers"]["resume_file"].endswith(".pdf")
    assert any(r["champ"] == "E-mail" for r in sheet["lignes"])


def test_gmail_draft(workspace, monkeypatch):
    monkeypatch.setenv("GMAIL_ADRESSE", "moi@gmail.com")
    monkeypatch.setenv("GMAIL_MOT_DE_PASSE_APPLICATION", "x")
    oid = ready_offer("form_lever.html")
    assert email_draft.recruiter_email(DESC) == "jobs@acme-exemple.fr"
    stored = {}

    class FakeImap:
        def __init__(self, host): pass
        def login(self, u, p): pass
        def list(self): return ("OK", [b'(\\HasNoChildren \\Drafts) "/" "[Gmail]/Brouillons"', b'(\\HasNoChildren) "/" "INBOX"'])
        def append(self, folder, flags, date, raw):
            stored.update(folder=folder, flags=flags, raw=raw)
            return ("OK", [b""])
        def logout(self): pass

    assert email_draft.create(oid, "jobs@acme-exemple.fr", imap_factory=FakeImap) == "[Gmail]/Brouillons"
    assert stored["flags"] == "(\\Draft)" and b"CV_Camille_Martin_Acme.pdf" in stored["raw"]
    with pytest.raises(email_draft.DraftError):
        email_draft.build(oid, "pas-une-adresse")
