import io
import re

import docx
import yaml
from fastapi.testclient import TestClient

from stagent import config, importer, profile as prof, profile_form as pf
from stagent.web.app import create_app

CV_TEXT = """Alex Durand
alex.durand@example.org | 06 12 34 56 78 | Nantes
github.com/alexdurand

FORMATION
Master Informatique, Université de Nantes  2025 - 2027
Licence Informatique, Université de Nantes  2022 - 2025

EXPÉRIENCES
Développeur web (stage), Atelier Numérique  Juin 2025 - Août 2025
- Refonte du site vitrine en Django
- Mise en place de tests automatisés

PROJETS
Application de covoiturage
- API REST en FastAPI et base PostgreSQL

COMPÉTENCES
Langages : Python, JavaScript, SQL
Outils : Git, Docker

LANGUES
Anglais : B2
"""

LETTER = """Madame, Monsieur,

Je souhaite rejoindre [Entreprise] pour le poste de [Poste].

Mon expérience en Django me permet de contribuer rapidement.

Je vous prie d'agréer, Madame, Monsieur, mes salutations distinguées.
Alex Durand"""


def client():
    return TestClient(create_app(with_scheduler=False), headers={"Sec-Fetch-Site": "same-origin"})


def _docx_bytes(text):
    d = docx.Document()
    for line in text.splitlines():
        d.add_paragraph(line)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def test_extract_and_parse_cv():
    text = importer.extract_text("cv.docx", _docx_bytes(CV_TEXT))
    parsed = importer.parse_cv(text)
    assert parsed["identite"]["email"] == "alex.durand@example.org"
    assert parsed["identite"]["prenom"] == "Alex"
    assert len(parsed["formation"]) >= 1
    assert parsed["experiences"] and "Django" in " ".join(parsed["experiences"][0].get("puces_cv") or [])
    assert "Python" in " ".join(sum(parsed["competences_cv"].values(), []) if isinstance(parsed["competences_cv"], dict) else parsed["competences_cv"])


def test_letter_cleanup():
    body = importer.parse_letter(LETTER)
    assert not body.startswith("Madame")
    assert "[Entreprise]" in body
    assert "salutations" not in body


def _form_data(html):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    form = soup.find("form", attrs={"action": "/profil/formulaire"})
    data = {}
    for el in form.find_all(["input", "textarea", "select"]):
        name = el.get("name")
        if not name or (el.find_parent("template") is not None):
            continue
        if el.name == "textarea":
            data[name] = el.text
        elif el.name == "select":
            opt = el.find("option", selected=True) or el.find("option")
            data[name] = opt.get("value", opt.text) if opt else ""
        elif el.get("type") in ("checkbox", "radio"):
            if el.has_attr("checked"):
                data[name] = el.get("value", "on")
        elif el.get("type") not in ("submit", "button", "file"):
            data[name] = el.get("value", "")
    return data


def test_form_round_trip_keeps_advanced_fields(workspace):
    data = prof.load()
    data["identite"]["email"] = "camille@exemple.test"
    data["projets"][0]["champ_avance"] = {"note": "conservé"}
    config.write_yaml(config.PROFILE_FILE, data)
    before = prof.load()
    with client() as c:
        r = c.get("/profil")
        assert r.status_code == 200
        form = _form_data(r.text)
        r = c.post("/profil/formulaire", data=form, follow_redirects=False)
        assert r.status_code == 303, r.text[:3000]
    after = prof.load()
    assert after["identite"] == before["identite"]
    assert after["projets"][0]["champ_avance"] == {"note": "conservé"}
    assert [p["titre"] for p in after["projets"]] == [p["titre"] for p in before["projets"]]
    assert [p.get("technologies") for p in after["projets"]] == [p.get("technologies") for p in before["projets"]]
    assert after["competences_cv"] == before["competences_cv"]
    assert after["formation"][0]["diplome"] == before["formation"][0]["diplome"]
    assert [e.get("puces_cv") for e in after["experiences"]] == [e.get("puces_cv") or e.get("realisations") for e in before["experiences"]]


def test_example_profile_redirects_to_welcome(workspace):
    with client() as c:
        r = c.get("/", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/bienvenue"
        r = c.get("/bienvenue")
        assert r.status_code == 200 and "Importer" in r.text


def test_welcome_import_then_save(workspace):
    with client() as c:
        r = c.post("/bienvenue/importer", files={
            "cv": ("cv.docx", _docx_bytes(CV_TEXT), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
            "lettre": ("lettre.txt", LETTER.encode(), "text/plain"),
        })
        assert r.status_code == 200
        assert "alex.durand@example.org" in r.text
        assert "CV lu" in r.text
        form = dict(re.findall(r'name="([^"]+)"[^>]*value="([^"]*)"', r.text))
        form.update({"mode": "onboarding", "identite.prenom": "Alex", "identite.nom": "Durand",
                     "identite.email": "alex.durand@example.org", "lettre_base": importer.parse_letter(LETTER),
                     "crit.contrat": "stage", "crit.zone": "idf", "crit.domaine": "dev"})
        r = c.post("/profil/formulaire", data=form, follow_redirects=False)
        assert r.status_code == 303, r.text[:2000]
        saved = yaml.safe_load(config.PROFILE_FILE.read_text(encoding="utf-8"))
        assert saved["identite"]["nom"] == "Durand"
        assert "[Entreprise]" in saved["lettre_base"]
        assert not pf.is_example_or_empty(prof.load())
        r = c.get("/", follow_redirects=False)
        assert r.status_code == 200
        r = c.get("/profil")
        assert r.status_code == 200 and "Durand" in r.text


def test_form_save_requires_identity(workspace):
    with client() as c:
        r = c.post("/profil/formulaire", data={"mode": "onboarding", "identite.prenom": ""})
        assert r.status_code == 200
        assert "obligatoires" in r.text


def test_base_letter_used_without_ai(workspace):
    from stagent.docgen import letter
    data = prof.load()
    data["lettre_base"] = "Je souhaite rejoindre [Entreprise] comme [Poste].\n\nDeuxième paragraphe."
    res = letter.template(data, {"title": "Stage Data Analyst", "company": "Acme"}, [], "6 mois")
    assert res.generator == "lettre de base"
    assert res.paragraphs[0] == "Je souhaite rejoindre Acme comme Data Analyst."


def test_minimal_profile_can_be_saved(workspace):
    with client() as c:
        r = c.post("/profil/formulaire", data={"mode": "onboarding", "identite.prenom": "Sam", "identite.nom": "Lee",
                                               "identite.email": "sam@exemple.test", "crit.zone": "idf", "crit.domaine": "data"},
                   follow_redirects=False)
        assert r.status_code == 303, r.text[:2000]
        assert c.get("/").status_code == 200
        assert c.get("/profil").status_code == 200
        assert c.get("/offres").status_code == 200


def test_profile_documents_import_saves_directly(workspace):
    data = prof.load()
    data["identite"]["email"] = "camille@exemple.test"
    config.write_yaml(config.PROFILE_FILE, data)
    with client() as c:
        r = c.get("/profil")
        assert "Mes documents" in r.text and "Importer mon CV" in r.text
        r = c.post("/profil/importer", files={"lettre": ("lettre.txt", LETTER.encode(), "text/plain")})
        assert r.status_code == 200 and "Profil mis à jour" in r.text
        assert "[Entreprise]" in prof.load()["lettre_base"]
        r = c.post("/profil/importer", data={"mode": "remplacer", "utiliser_original": "on"},
                   files={"cv": ("cv.docx", _docx_bytes(CV_TEXT), "application/octet-stream")})
        assert r.status_code == 200 and "Profil mis à jour" in r.text
    after = prof.load()
    assert after["identite"]["prenom"] == "Camille"          # rempli : on ne l'écrase pas
    assert any("Django" in " ".join(e.get("puces_cv") or []) for e in after["experiences"])  # listes remplacées
    assert list((config.DATA_DIR / "sauvegardes").glob("profil-*.yaml"))
