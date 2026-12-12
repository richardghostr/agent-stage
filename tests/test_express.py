"""Réponses rédigées, envoi automatique et candidature express, sur des pages locales d'exemple."""

import json

from fastapi.testclient import TestClient
from sqlmodel import select

from stagent import config, db
from stagent.apply import answers, express, fields as fl, runner
from stagent.db import ApplicationRun, Offer
from stagent.web.app import create_app

from test_apply import Down, ready_offer


class FakeLLM:
    """IA locale simulée : répond à chaque question posée, comme le ferait le modèle."""

    model = "fake"

    def __init__(self, text="J'aime le jeu de données BAAC, que j'ai utilisé dans un projet de prévision."):
        self.text, self.calls = text, 0

    def json(self, system, user, schema):
        self.calls += 1
        if "reponses" in schema.get("properties", {}):
            qs = json.loads(user.split("Questions du formulaire (JSON) :\n", 1)[1])
            return {"reponses": [{"id": q["id"], "reponse": q["options"][0] if q.get("options") else self.text} for q in qs]}
        from stagent import llm
        raise llm.LLMUnavailable("seulement les réponses")


def _field(label, tag="input", ftype="text", required=True, options=None, status="manquant"):
    return fl.Field(agent_id=label[:5], tag=tag, type=ftype, label=label, required=required, options=options or [], status=status)


def test_complete_uses_ai_then_checks_facts(workspace):
    from stagent import profile as prof
    p = prof.load()
    fs = [_field("Racontez une anecdote professionnelle", tag="textarea"), _field("Niveau d'anglais", tag="select", options=["Select...", "B2", "C1"])]
    res = answers.complete(fs, p, {"title": "Stage", "company": "Acme", "description": "Python"}, "Lettre.", client=FakeLLM())
    assert res["ia"] and fs[0].status == "proposé" and "BAAC" in fs[0].value and fs[1].value == "B2"
    bad = [_field("Votre plus grande réussite", tag="textarea")]
    answers.complete(bad, p, {"description": ""}, None, client=FakeLLM("J'ai fait gagner 97 % de temps avec Kubernetes."))
    assert bad[0].status == "à vérifier"  # chiffre et outil absents du profil : signalés, pas envoyés


def test_complete_without_ai_uses_real_projects(workspace):
    from stagent import profile as prof
    p = prof.load()
    fs = [_field("Tell us about a project you are proud of", tag="textarea"), _field("What is your favourite dataset?")]
    res = answers.complete(fs, p, {"description": "python"}, "Premier paragraphe.\n\nSecond.", client=Down())
    assert not res["ia"]
    assert fs[0].status == "proposé" and any(pr["titre"] in fs[0].value for pr in p["projets"])
    assert fs[1].status == "manquant"  # champ court sans IA : laissé, jamais rempli au hasard


def test_auto_submit_simple_form(workspace):
    oid = ready_offer("form_lever.html", {"autorise_a_travailler_en_france": "Oui"})
    state, msg = runner.submit(oid, client=FakeLLM(), accept_consent=True, wait_s=10)
    assert state == "confirmée", msg
    assert "Thank you for applying" in msg
    with db.session() as s:
        assert s.get(Offer, oid).status == "Envoyée"
        run = s.exec(select(ApplicationRun).where(ApplicationRun.mode == "envoi auto")).first()
        plan = {f["label"]: f for f in json.loads(run.fields)}
    assert plan["What is your favourite dataset?"]["status"] == "proposé"
    assert (config.DATA_DIR / "captures" / f"offre-{oid}.png").exists()


def test_auto_submit_never_clicks_without_consent_or_with_captcha(workspace):
    oid = ready_offer("form_lever.html", {"autorise_a_travailler_en_france": "Oui"})
    state, msg = runner.submit(oid, client=FakeLLM(), accept_consent=False, wait_s=3)
    assert state == "à finir toi-même" and "privacy" in msg
    oid2 = ready_offer("form_captcha.html")
    state, msg = runner.submit(oid2, client=FakeLLM(), accept_consent=True, wait_s=3)
    assert state in ("à finir toi-même", "bloquée") and ("CAPTCHA" in msg or "connexion" in msg)
    with db.session() as s:
        assert s.get(Offer, oid).status != "Envoyée" and s.get(Offer, oid2).status != "Envoyée"


def test_express_end_to_end(workspace, monkeypatch):
    oid = ready_offer("form_lever.html", {"autorise_a_travailler_en_france": "Oui"})
    with db.session() as s:
        o = s.get(Offer, oid)
        o.score, o.category = 88, "Très pertinente"
        o.score_version = "fixe"
        s.add(o)
        s.commit()
    monkeypatch.setattr("stagent.pipeline.score_all", lambda force=False: 0)
    assert express.start_prepare(5, 60, client=FakeLLM(), wait=True)
    assert express.state["results"][0]["etat"] == "prête", express.state["results"]
    items = express.review()
    assert items and items[0]["auto"] and items[0]["proposed"]
    with TestClient(create_app(with_scheduler=False), headers={"Sec-Fetch-Site": "same-origin"}) as c:
        page = c.get("/express").text
        assert "envoi automatique" in page and "What is your favourite dataset?" in page
    edited = {oid: {"What is your favourite dataset?": "Les données ouvertes de la SNCF."}}
    assert express.start_send([oid], edited, accept_consent=True, pause_s=0, client=FakeLLM(), wait=True) == 1
    assert express.state["results"][0]["etat"] == "confirmée", express.state["results"]
    with db.session() as s:
        run = s.exec(select(ApplicationRun).where(ApplicationRun.mode == "envoi auto")).first()
        plan = {f["label"]: f for f in json.loads(run.fields)}
    assert plan["What is your favourite dataset?"]["value"] == "Les données ouvertes de la SNCF."


def test_daily_cap(workspace, monkeypatch):
    monkeypatch.setattr(runner, "sent_today", lambda: 999)
    assert express.start_send([1], {}, accept_consent=True, pause_s=0) == 0


def test_aggregator_pages_are_never_submitted(workspace):
    from stagent.apply import filler
    t = filler.target("https://www.adzuna.fr/land/ad/123?se=x", None, "adzuna")
    assert t.blocked and "Adzuna" in t.blocked
    oid = ready_offer("form_alerte.html")
    state, msg = runner.submit(oid, client=FakeLLM(), accept_consent=True, wait_s=2)
    assert state == "à finir toi-même" and "CV" in msg  # formulaire d'alerte : aucun clic
    with db.session() as s:
        assert s.get(Offer, oid).status != "Envoyée"


def test_paste_real_apply_link(workspace):
    from stagent import pipeline
    oid = pipeline.add_manual("Stage Data", "Acme", "Paris", "https://www.adzuna.fr/land/ad/1", "x")
    with TestClient(create_app(with_scheduler=False), headers={"Sec-Fetch-Site": "same-origin"}) as c:
        r = c.post(f"/offres/{oid}/lien-candidature", data={"url": "https://jobs.lever.co/acme/abc", "retour": "/express"},
                   follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/express?ok=")
        r = c.post(f"/offres/{oid}/lien-candidature", data={"url": "pas un lien"}, follow_redirects=False)
        assert "err=" in r.headers["location"]
    with db.session() as s:
        assert s.get(Offer, oid).apply_url == "https://jobs.lever.co/acme/abc"
    from stagent.apply import filler
    assert filler.target("https://www.adzuna.fr/land/ad/1", "https://jobs.lever.co/acme/abc", "adzuna").blocked is None


def test_account_site_waits_for_login_then_fills_every_step(workspace):
    """Connexion faite par l'utilisateur, puis l'agent remplit l'étape 1, puis l'étape 2 (sans toucher à l'envoi)."""
    oid = ready_offer("form_compte.html")
    with db.session() as s:
        o = s.get(Offer, oid)
        o.apply_url = o.url + "#utilisateur-envoie"
        s.add(o)
        s.commit()
    run_id = runner.start_fill(oid, visible=False, timeout_s=25, wait=True, client=FakeLLM())
    with db.session() as s:
        run = s.get(ApplicationRun, run_id)
    # En arrière-plan, une page de connexion arrête tout : on ne se connecte jamais à ta place.
    assert run.state == "bloquée"
    # Fenêtre de l'agent (simulée) : il attend que TU te connectes, remplit l'étape 1, puis l'étape 2 ; tu envoies.
    run_id = runner.start_fill(oid, visible=False, wait_login=True, timeout_s=30, wait=True, client=FakeLLM())
    with db.session() as s:
        run = s.get(ApplicationRun, run_id)
        assert run.state == "confirmée", (run.state, run.message)
        assert "Merci pour votre candidature" in run.confirmation
        assert s.get(Offer, oid).status == "Envoyée"


def test_session_summary_lists_sites(workspace):
    from stagent.apply import session
    session.state_file().parent.mkdir(parents=True, exist_ok=True)
    session.state_file().write_text(json.dumps({"cookies": [{"domain": ".acme.wd3.myworkdayjobs.com"}, {"domain": "careers.exemple.fr"},
                                                            {"domain": ".google-analytics.com"}], "origins": []}), encoding="utf-8")
    s = session.summary()
    assert s["exists"] and s["sites"] == ["exemple.fr", "myworkdayjobs.com"]
