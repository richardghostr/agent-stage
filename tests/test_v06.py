"""v0.6 : collecte parallèle, nouvelles plateformes, découverte, ajout par lien, favori, préparation en lot."""

import json
import threading
import time

import httpx
import yaml
from fastapi.testclient import TestClient
from sqlmodel import select

from stagent import batch, config, db, pipeline, sources
from stagent.db import Offer
from stagent.sources import aggregators, ats, link
from stagent.sources.base import Http
from stagent.web.app import create_app

from test_sources_pipeline import DESC, GREENHOUSE, LEVER, mock_http

RECRUITEE = {"offers": [
    {"id": 7, "slug": "stage-data-analyst", "title": "Stage Data Analyst", "careers_url": "https://acme.recruitee.com/o/stage-data-analyst",
     "careers_apply_url": "https://acme.recruitee.com/o/stage-data-analyst/c/new", "city": "Paris", "country": "France",
     "description": DESC, "requirements": "<ul><li>SQL</li></ul>", "employment_type_code": "internship",
     "published_at": "2026-11-30 10:00:00 UTC", "company_name": "Acme"},
    {"id": 8, "slug": "sales", "title": "Sales Manager", "employment_type_code": "fulltime_permanent", "description": "x"},
]}

PERSONIO = """<?xml version="1.0" encoding="UTF-8"?>
<workzag-jobs>
  <position><id>123</id><office>Paris</office><name>Data Engineer Intern (6 mois)</name><employmentType>intern</employmentType>
    <schedule>full-time</schedule><createdAt>2026-11-25T09:00:00+00:00</createdAt>
    <jobDescriptions><jobDescription><name>Missions</name><value><![CDATA[<p>Pipelines Airflow et SQL.</p>]]></value></jobDescription></jobDescriptions>
  </position>
  <position><id>124</id><office>Berlin</office><name>Head of Finance</name><employmentType>permanent</employmentType></position>
</workzag-jobs>"""

JSONLD_PAGE = """<html><head><title>Offre</title>
<script type="application/ld+json">{"@context":"https://schema.org","@graph":[{"@type":"Organization","name":"X"},
{"@type":"JobPosting","title":"Stage Data Scientist (F/H)","datePosted":"2026-12-01","employmentType":"INTERN",
 "hiringOrganization":{"@type":"Organization","name":"Exemple SA"},
 "jobLocation":{"@type":"Place","address":{"@type":"PostalAddress","addressLocality":"Lyon","addressCountry":"FR"}},
 "description":"<p>Tu construiras des modèles de machine learning en Python et SQL pour prévoir la demande. Stage de 6 mois dès avril 2027, niveau Bac+5, au sein d'une équipe de quatre data scientists.</p>"}]}
</script></head><body><main>Texte</main></body></html>"""


def client():
    return TestClient(create_app(with_scheduler=False), headers={"Sec-Fetch-Site": "same-origin"})


def text_http(routes: dict) -> Http:
    def handler(request: httpx.Request) -> httpx.Response:
        for prefix, payload in routes.items():
            if str(request.url).startswith(prefix):
                if isinstance(payload, str):
                    return httpx.Response(200, text=payload, headers={"content-type": "text/html"})
                return httpx.Response(200, json=payload)
        return httpx.Response(404)
    return Http(httpx.Client(transport=httpx.MockTransport(handler)), delay=0, retries=0)


def test_recruitee_and_personio():
    r = ats.recruitee(mock_http({"https://acme.recruitee.com/api/offers/": RECRUITEE}), "acme", None)
    assert [o.title for o in r] == ["Stage Data Analyst"]
    assert r[0].apply_url.endswith("/c/new") and "SQL" in r[0].description and r[0].location == "Paris, France"
    p = ats.personio(text_http({"https://acme.jobs.personio.de/xml": PERSONIO}), "acme", "Acme")
    assert [o.title for o in p] == ["Data Engineer Intern (6 mois)"]
    assert p[0].url == "https://acme.jobs.personio.de/job/123" and "Airflow" in p[0].description
    assert ats.detect("https://acme.recruitee.com/o/stage") == ("recruitee", "acme")
    assert ats.detect("https://acme.jobs.personio.de/job/123") == ("personio", "acme")


def test_slug_candidates():
    assert ats.slug_candidates("Mistral AI")[0] == "mistral.ai"
    assert "back-market" in ats.slug_candidates("Back Market") and "backmarket" in ats.slug_candidates("Back Market")
    assert ats.slug_candidates("Sézane") == ["sezane"]


def test_discover_finds_platform():
    http = mock_http({
        "https://boards-api.greenhouse.io/v1/boards/acme/jobs": GREENHOUSE,
        "https://acme.recruitee.com/api/offers/": RECRUITEE,
    })
    found = ats.discover(http, "Acme")
    plats = {f["plateforme"]: f for f in found}
    assert set(plats) == {"greenhouse", "recruitee"}
    assert plats["greenhouse"]["id"] == "acme" and plats["greenhouse"]["stages"] == 1


def test_per_host_delay_runs_sites_in_parallel():
    http = Http(httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}))), delay=0.3, retries=0)
    t0 = time.monotonic()
    threads = [threading.Thread(target=http.get_json, args=(f"https://site{i}.test/x",)) for i in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert time.monotonic() - t0 < 0.25  # 4 sites différents : pas d'attente
    t0 = time.monotonic()
    for _ in range(3):
        http.get_json("https://same.test/x")
    assert time.monotonic() - t0 >= 0.55  # même site : 0,3 s entre deux requêtes


def test_parallel_collect_reports_progress(workspace):
    cfg = {"pages_carrieres": [{"plateforme": "greenhouse", "id": "acme", "entreprise": "Acme"},
                               {"plateforme": "lever", "id": "acme", "entreprise": "Acme"},
                               {"plateforme": "recruitee", "id": "acme", "entreprise": "Acme"},
                               {"plateforme": "workable", "id": "absent", "entreprise": "Absent"}]}
    config.SOURCES_FILE.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    http = mock_http({"https://boards-api.greenhouse.io/v1/boards/acme/jobs": GREENHOUSE,
                      "https://api.lever.co/v0/postings/acme": LEVER,
                      "https://acme.recruitee.com/api/offers/": RECRUITEE})
    reports = pipeline.collect(http=http)
    assert [r.source for r in reports] == ["greenhouse:acme", "lever:acme", "recruitee:acme", "workable:absent"]
    assert [r.ok for r in reports] == [True, True, True, False]
    assert pipeline.progress["done"] == 4 and not pipeline.progress["running"]
    assert {s["state"] for s in pipeline.progress["sources"]} == {"ok", "erreur"}
    with db.session() as s:
        assert len(s.exec(select(Offer)).all()) >= 2


def test_auto_queries_follow_criteria(workspace):
    crit = config.read_yaml(config.CRITERIA_FILE)
    crit["contrat"] = ["stage", "alternance"]
    crit["intitules_cibles"] = ["data", "data analyst", "machine learning"]
    config.CRITERIA_FILE.write_text(yaml.safe_dump(crit, allow_unicode=True), encoding="utf-8")
    q = aggregators.auto_queries()
    assert q[:2] == ["stage data analyst", "alternance data analyst"]
    assert "stage data" in q


def test_link_jsonld_and_blocked_sites():
    res = link.from_url(text_http({"https://exemple.fr/offre": JSONLD_PAGE}), "https://exemple.fr/offre")
    assert res.offer and res.offer.title == "Stage Data Scientist (F/H)"
    assert res.offer.company == "Exemple SA" and res.offer.location == "Lyon, FR" and res.offer.contract_hint == "INTERN"
    res = link.from_url(text_http({}), "https://www.linkedin.com/jobs/view/123")
    assert res.offer is None and "favori" in res.message
    res = link.from_url(text_http({"https://exemple.fr/page": "<html><head><title>Ma page</title></head><body><main>Annonce</main></body></html>"}),
                        "https://exemple.fr/page")
    assert res.offer is None and res.draft["title"] == "Ma page" and "Annonce" in res.draft["description"]


def test_add_from_link_route(workspace, monkeypatch):
    monkeypatch.setattr(link, "from_url", lambda http, url: link.LinkResult(offer=link.from_posting(link.job_posting(JSONLD_PAGE), url)))
    with client() as c:
        r = c.post("/offres/depuis-lien", data={"url": "https://exemple.fr/offre"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/offres/")
        r = c.get(r.headers["location"])
        assert "Stage Data Scientist" in r.text


def test_bookmarklet_receive_is_cross_site_but_saves_nothing(workspace):
    ld = JSONLD_PAGE.split('json">')[1].split("</script>")[0]
    with TestClient(create_app(with_scheduler=False), headers={"Sec-Fetch-Site": "cross-site"}) as c:
        r = c.post("/offres/recevoir", data={"url": "https://www.linkedin.com/jobs/view/1", "title": "x", "ld": ld, "text": ""})
        assert r.status_code == 200 and "Stage Data Scientist (F/H)" in r.text and "Exemple SA" in r.text
        assert c.post("/offres/nouvelle", data={"title": "pirate"}).status_code == 403  # les autres POST restent protégés
    with db.session() as s:
        assert s.exec(select(Offer)).all() == []


def test_new_offer_page_has_bookmarklet(workspace):
    with client() as c:
        r = c.get("/offres/nouvelle")
        assert "javascript:" in r.text and "/offres/recevoir" in r.text


def test_batch_prepare(workspace, monkeypatch):
    ids = [pipeline.add_manual(f"Stage Data {i}", f"Boite{i}", "Paris", None, "x") for i in range(3)]
    for oid, score in zip(ids, (90, 75, 40)):
        with db.session() as s:
            o = s.get(Offer, oid)
            o.score, o.category, o.status = score, "Très pertinente" if score > 80 else ("Pertinente" if score > 60 else "À examiner"), "À analyser"
            o.score_version = "fixe"
            s.add(o)
            s.commit()
    monkeypatch.setattr(pipeline, "score_all", lambda force=False: 0)
    assert [o.title for o in batch.candidates(5)] == ["Stage Data 0", "Stage Data 1"]
    done = []

    class R:
        flags = []
    monkeypatch.setattr(batch.package, "prepare", lambda oid: done.append(oid) or R())
    assert batch.start(5) == 2
    for _ in range(50):
        if not batch.state["running"]:
            break
        time.sleep(0.05)
    assert batch.state["done"] == 2 and all(r["ok"] for r in batch.state["results"])
    with client() as c:
        st = c.get("/etat").json()
        assert st["lot"]["done"] == 2 and "collecte" in st


def test_sources_search_and_follow(workspace, monkeypatch):
    monkeypatch.setattr(ats, "discover", lambda http, name: [{"plateforme": "greenhouse", "id": "acme", "entreprise": name, "total": 3, "stages": 1}])
    with client() as c:
        r = c.post("/sources/chercher", data={"noms": "Acme"})
        assert r.status_code == 200 and "greenhouse|acme|Acme" in r.text
        r = c.post("/sources/suivre", data={"page": ["greenhouse|acme|Acme"]}, follow_redirects=False)
        assert r.status_code == 303
    cfg = sources.configured()
    assert any(b["plateforme"] == "greenhouse" and b["id"] == "acme" for b in cfg["pages_carrieres"])


def test_dashboard_links_show_same_offers_as_counts(workspace, monkeypatch):
    p = yaml.safe_load(config.PROFILE_FILE.read_text(encoding="utf-8"))
    p["identite"]["email"] = "camille@exemple.test"  # sinon l'accueil renvoie vers l'inscription
    config.PROFILE_FILE.write_text(yaml.safe_dump(p, allow_unicode=True), encoding="utf-8")
    ids = [pipeline.add_manual(f"Stage Data {i}", f"Co{i}", "Paris", None, "x") for i in range(3)]
    monkeypatch.setattr(pipeline, "score_all", lambda force=False: 0)
    with db.session() as s:
        for oid, status, cat in zip(ids, ("En attente de validation", "Prête à envoyer", "Entretien"),
                                    ("Incompatible", "Très pertinente", "Pertinente")):
            o = s.get(Offer, oid)
            o.status, o.category = status, cat
            s.add(o)
        s.commit()
    with client() as c:
        r = c.get("/offres?statut=preparees")
        assert "Stage Data 0" in r.text and "Stage Data 1" in r.text and "Stage Data 2" not in r.text
        r = c.get("/offres?statut=envoyees")
        assert "Stage Data 2" in r.text and "Stage Data 0" not in r.text
        r = c.get("/offres?statut=Entretien")
        assert "Stage Data 2" in r.text
        home = c.get("/").text
        assert "/offres?statut=preparees" in home and "/candidatures" in home


def test_company_list_import(workspace):
    from stagent import companies
    text = """Tech

Acme : careers.acme.fr
Globex : globex.com (rubrique Carrières)
Hugging Face : apply.workable.com/huggingface
Initech : initech.fr
"""
    lever_us = [dict(LEVER[0], categories={"commitment": "Internship", "location": "Austin, TX"})]
    workable = {"name": "Hugging Face", "jobs": [{"title": "ML Intern", "city": "Paris", "country": "France", "shortcode": "X"}]}
    http = mock_http({"https://boards-api.greenhouse.io/v1/boards/acme": GREENHOUSE,
                      "https://api.lever.co/v0/postings/globex": lever_us,
                      "https://apply.workable.com/api/v1/widget/accounts/huggingface": workable})
    assert companies.start(text, auto_follow=True, http=http, wait=True, workers=2) == 4
    st = companies.state
    assert {f["nom"] for f in st["followed"]} == {"Acme", "Hugging Face"}
    assert [r["nom"] for r in st["review"]] == ["Globex"]  # homonyme possible : offres hors de France, à vérifier
    assert [w["nom"] for w in st["watch"]] == ["Initech"]
    cfg = sources.configured()
    refs = {f"{b['plateforme']}:{b['id']}" for b in cfg["pages_carrieres"]}
    assert {"greenhouse:acme", "workable:huggingface"} <= refs and "lever:globex" not in refs
    assert cfg["a_surveiller"] == [{"entreprise": "Initech", "site": "https://initech.fr"}]
    with client() as c:
        page = c.get("/sources").text
        assert "À surveiller" in page and "Initech" in page and "Globex" in page


def test_settings_keys_board_and_setup(workspace, monkeypatch):
    from stagent.sources import aggregators as agg
    p = yaml.safe_load(config.PROFILE_FILE.read_text(encoding="utf-8"))
    p["identite"]["email"] = "camille@exemple.test"
    config.PROFILE_FILE.write_text(yaml.safe_dump(p, allow_unicode=True), encoding="utf-8")
    monkeypatch.setattr(agg, "adzuna", lambda http, s: [])
    with client() as c:
        home = c.get("/").text
        assert "Premiers pas" in home and "Lancer ma recherche" in home and "Connecter Adzuna" in home
        page = c.get("/reglages").text
        assert "Adzuna" in page and "Obtenir les clés" in page
        r = c.post("/reglages/cles", data={"groupe": "adzuna", "ADZUNA_APP_ID": "abc123", "ADZUNA_APP_KEY": "secretkey99"}, follow_redirects=False)
        assert r.status_code == 303 and "ok=" in r.headers["location"], r.headers["location"]
        env = (config.ROOT / ".env").read_text(encoding="utf-8")
        assert "ADZUNA_APP_ID=abc123" in env and "ADZUNA_APP_KEY=secretkey99" in env
        assert sources.configured()["adzuna"]["active"] is True
        assert "secretkey99" not in c.get("/reglages").text  # jamais réaffichée en entier
        r = c.post("/reglages/envoi", data={"max": "35", "pause": "30", "ia": "1"}, follow_redirects=False)
        assert config.read_yaml(config.APP_FILE)["candidature"]["max_envois_par_jour"] == 35
        oid = pipeline.add_manual("Stage Data", "Acme", "Paris", None, "x")
        r = c.post("/candidatures/deplacer", data={"oid": oid, "colonne": "envoyees"}, follow_redirects=False)
        assert r.status_code == 303
        with db.session() as s:
            assert s.get(Offer, oid).status == "Envoyée"
        r = c.post("/candidatures/deplacer", data={"oid": oid, "colonne": "pretes"}, follow_redirects=False)
        assert "info=" in r.headers["location"]  # colonne remplie par l'agent seulement
        board = c.get("/candidatures").text
        assert "Stage Data" in board and "Entretiens" in board


def test_resolve_adzuna_link_to_employer():
    def handler(req):
        u = str(req.url)
        if u.startswith("https://www.adzuna.fr/land/ad/1"):
            return httpx.Response(302, headers={"Location": "https://jobs.lever.co/acme/abc"})
        if u.startswith("https://www.adzuna.fr/details/2"):
            return httpx.Response(200, text='<html><body><a href="/land/ad/1?v=2">Postuler</a></body></html>')
        if u.startswith("https://jobs.lever.co/acme/abc"):
            return httpx.Response(200, text="<html>offre</html>")
        return httpx.Response(404)
    http = Http(httpx.Client(transport=httpx.MockTransport(handler)), delay=0, retries=0)
    assert link.resolve_apply(http, "https://www.adzuna.fr/land/ad/1?se=x") == "https://jobs.lever.co/acme/abc"
    assert link.resolve_apply(http, "https://www.adzuna.fr/details/2") == "https://jobs.lever.co/acme/abc"
    assert link.resolve_apply(http, "https://www.adzuna.fr/details/404") is None


def test_criteria_page_saves_contract_zone_and_keeps_alternance(workspace):
    with client() as c:
        r = c.post("/criteres", data={"crit.contrat": "les deux", "crit.domaine": "autre", "crit.duree_min": "4", "crit.duree_max": "12",
                                      "crit.debut_min": "2027-03-01", "crit.debut_max": "2027-09-30", "crit.zone": "autre",
                                      "crit.zone_nom": "Toulouse", "crit.zone_lieux": "Toulouse, Blagnac", "crit.zone_codes": "31",
                                      "crit.intitules": "data analyst", "termes_exclus_titre": "alternance\nCDI",
                                      "entreprises_prioritaires": "Airbus", "entreprises_exclues": "",
                                      "frequence_heures": "4", "heure_debut": "8", "heure_fin": "20", "resume_quotidien": "08:30"},
                   follow_redirects=False)
        assert r.status_code == 303 and "ok=" in r.headers["location"], r.headers["location"]
        r = c.post("/criteres", data={"crit.duree_min": "8", "crit.duree_max": "4", "crit.zone": "idf"}, follow_redirects=False)
        assert "err=" in r.headers["location"]
    crit = config.read_yaml(config.CRITERIA_FILE)
    assert crit["contrat"] == ["stage", "alternance"]
    assert crit["zones"][0]["nom"] == "Toulouse" and crit["zones"][0]["codes_postaux"] == ["31"]
    assert crit["termes_exclus_titre"] == ["CDI"]  # « alternance » retiré : on la cherche
    assert crit["preferences"]["entreprises_prioritaires"] == ["Airbus"]


def test_quick_triage_completeness_and_offer_navigation(workspace, monkeypatch):
    from stagent import profile as prof, profile_form as pf
    ids = [pipeline.add_manual(f"Stage Data {i}", f"Co{i}", "Paris", None, "x") for i in range(3)]
    monkeypatch.setattr(pipeline, "score_all", lambda force=False: 0)
    with db.session() as s:
        for oid, sc in zip(ids, (90, 80, 70)):
            o = s.get(Offer, oid)
            o.score, o.category, o.status = sc, "Très pertinente", "À analyser"
            s.add(o)
        s.commit()
    with client() as c:
        r = c.post(f"/offres/{ids[1]}/tri", data={"action": "garder"}, headers={"Accept": "application/json"})
        assert r.json()["status"] == "Sélectionnée"
        r = c.post(f"/offres/{ids[2]}/tri", data={"action": "ecarter"}, headers={"Accept": "application/json"})
        assert r.json()["status"] == "Écartée"
        assert "Stage Data 2" not in c.get("/offres").text  # écartée : masquée
        assert "Stage Data 2" in c.get("/offres?statut=ecartees").text
        assert "Stage Data 1" in c.get("/offres?statut=gardees").text
        r = c.post(f"/offres/{ids[2]}/tri", data={"action": "annuler"}, headers={"Accept": "application/json"})
        assert r.json()["status"] == "À analyser"  # retour au statut précédent
        page = c.get(f"/offres/{ids[0]}").text
        assert "Offre suivante : Stage Data 1" in page
    pct, tips = pf.completeness(prof.load())
    assert 0 < pct <= 100 and all(len(t) == 3 for t in tips)
    pct_empty, tips_empty = pf.completeness(pf.blank_profile())
    assert pct_empty < pct and any("téléphone" in t[0].lower() for t in tips_empty)
