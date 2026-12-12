"""Interface : chaque page répond, les formulaires modifient bien les données, les requêtes externes sont refusées."""

from fastapi.testclient import TestClient
from sqlmodel import select

from stagent import config, db, pipeline
from stagent.db import Offer
from stagent.web.app import create_app

DESC = ("Missions : entraîner des modèles de machine learning en Python avec pandas et scikit-learn, "
        "industrialiser avec Docker. Stage de 6 mois à partir d'avril 2027, Bac+4/5, à Paris. ") * 2


def client():
    return TestClient(create_app(with_scheduler=False))


def test_pages_render(workspace):
    oid = pipeline.add_manual("Stage Data Scientist <script>alert(1)</script>", "Acme", "Paris", "https://x/1", DESC)
    with client() as c:
        for url in ["/", "/offres", "/offres?tout=1", f"/offres/{oid}", "/offres/nouvelle", "/profil", "/criteres", "/sources", "/journal"]:
            r = c.get(url)
            assert r.status_code == 200, url
        page = c.get(f"/offres/{oid}").text
        assert "<script>alert(1)</script>" not in page  # contenu d'annonce échappé
        assert "Pourquoi " in page and "Missions" in page and "Préparer ma candidature" in page


def test_status_change_and_double_application_blocked(workspace):
    oid = pipeline.add_manual("Stage Data Scientist", "Acme", "Paris", "https://x/2", DESC)
    with client() as c:
        r = c.post(f"/offres/{oid}/statut", data={"status": "Envoyée", "note": "via le site"}, follow_redirects=False)
        assert r.status_code == 303
        r = c.post(f"/offres/{oid}/statut", data={"status": "Envoyée"}, follow_redirects=False)
        assert "d%C3%A9j%C3%A0" in r.headers["location"] or "déjà" in r.headers["location"]
    with db.session() as s:
        assert s.get(Offer, oid).status == "Envoyée"


def test_external_origin_is_rejected(workspace):
    with client() as c:
        r = c.post("/collecter", headers={"Origin": "https://evil.example"})
        assert r.status_code == 403
        r = c.post("/sources/basculer", data={"ref": "adzuna"}, headers={"Origin": "null", "Sec-Fetch-Site": "cross-site"})
        assert r.status_code == 403


def test_browser_form_post_is_accepted(workspace):
    """Chrome envoie « Origin: null » quand la page interdit le référent : la requête doit passer."""
    with client() as c:
        r = c.post("/sources/basculer", data={"ref": "adzuna"}, follow_redirects=False,
                   headers={"Origin": "null", "Sec-Fetch-Site": "same-origin"})
        assert r.status_code == 303
        r = c.post("/sources/basculer", data={"ref": "adzuna"}, follow_redirects=False,
                   headers={"Origin": "http://127.0.0.1:8765"})
        assert r.status_code == 303
    assert config.read_yaml(config.SOURCES_FILE)["adzuna"]["active"] is False  # activé puis désactivé


def test_add_career_page_and_profile_validation(workspace):
    with client() as c:
        c.post("/sources/ajouter", data={"url": "https://jobs.ashbyhq.com/photoroom", "company": "Photoroom"})
        assert any(b["id"] == "photoroom" for b in config.read_yaml(config.SOURCES_FILE)["pages_carrieres"])
        r = c.post("/sources/ajouter", data={"url": "https://exemple.com/jobs"}, follow_redirects=False)
        assert "err=" in r.headers["location"]
        before = config.PROFILE_FILE.read_text(encoding="utf-8")
        r = c.post("/profil", data={"text": "identite: {}\n"}, follow_redirects=False)
        assert "err=" in r.headers["location"]
        assert config.PROFILE_FILE.read_text(encoding="utf-8") == before  # profil invalide non enregistré


def test_description_paste_rescores(workspace):
    oid = pipeline.add_manual("Data Scientist Intern", "Acme", "Paris", "https://x/3", "")
    with db.session() as s:
        assert s.get(Offer, oid).category in ("À examiner", "Peu pertinente")
    with client() as c:
        c.post(f"/offres/{oid}/description", data={"description": DESC})
    with db.session() as s:
        assert s.get(Offer, oid).category == "Très pertinente"


def test_purge(workspace):
    pipeline.add_manual("Stage Data", "Acme", "Paris", "https://x/4", DESC)
    with client() as c:
        c.post("/donnees/supprimer", data={"confirm": "non"})
        with db.session() as s:
            assert s.exec(select(Offer)).first() is not None
        c.post("/donnees/supprimer", data={"confirm": "SUPPRIMER"})
    with db.session() as s:
        assert s.exec(select(Offer)).first() is None
    assert config.PROFILE_FILE.exists()


def test_prepare_from_interface_and_download(workspace, monkeypatch):
    from stagent import llm
    from stagent.db import Document
    monkeypatch.setattr(llm.Ollama, "status", lambda self: (False, "Ollama ne répond pas"))
    oid = pipeline.add_manual("Stage Data Scientist", "Acme", "Paris", "https://x/9", DESC)
    with client() as c:
        page = c.get(f"/offres/{oid}").text
        assert "Préparer ma candidature" in page and "Sans IA locale" in page
        r = c.post(f"/offres/{oid}/preparer", follow_redirects=False)
        assert r.status_code == 303
        page = c.get(f"/offres/{oid}").text
        assert "Lettre de motivation" in page and "Ouvrir le PDF" in page
        with db.session() as s:
            cv_doc = s.exec(select(Document).where(Document.offer_id == oid, Document.kind == "cv")).one()
        r = c.get(f"/documents/{cv_doc.id}/pdf")
        assert r.status_code == 200 and r.content[:4] == b"%PDF"
        assert c.get(f"/documents/{cv_doc.id}/tex").text.startswith("% CV")
        assert c.get("/documents/9999/pdf").status_code == 404
        r = c.post(f"/offres/{oid}/valider", follow_redirects=False)
    with db.session() as s:
        assert s.get(Offer, oid).status == "Prête à envoyer"


def test_sending_section(workspace, monkeypatch):
    from pathlib import Path
    from stagent import llm
    monkeypatch.setattr(llm.Ollama, "status", lambda self: (False, "hors ligne"))
    url = (Path(__file__).parent / "fixtures" / "form_lever.html").resolve().as_uri()
    oid = pipeline.add_manual("Stage Data Scientist", "Acme", "Paris", url, DESC + " Écrire à jobs@acme-exemple.fr.")
    with client() as c:
        c.post(f"/offres/{oid}/preparer")
        assert 'id="envoi"' not in c.get(f"/offres/{oid}").text  # pas d'envoi avant validation
        c.post(f"/offres/{oid}/valider")
        page = c.get(f"/offres/{oid}").text
        assert "Ouvrir pré-rempli" in page and "Candidater à la main" in page and "Envoie ta candidature" in page
        r = c.post(f"/offres/{oid}/formulaire/analyser", follow_redirects=False)
        assert "analys" in r.headers["location"]
        page = c.get(f"/offres/{oid}").text
        assert "Il manque" in page and "What is your favourite dataset?" in page
        idx = page.count('name="q')
        assert idx >= 2
        c.post(f"/offres/{oid}/reponses", data={"q0": "What is your favourite dataset?", "a0": "BAAC"})
        c.post(f"/offres/{oid}/formulaire/analyser")
        page = c.get(f"/offres/{oid}").text
        assert "réponse déjà donnée" in page
        assert c.get(f"/offres/{oid}/formulaire/etat").json()["state"] == "analysée"
