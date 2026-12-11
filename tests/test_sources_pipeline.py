"""Sources et pipeline, sur des réponses d'exemple au format des API publiques (aucun appel réseau)."""

import json
from email.message import EmailMessage

import httpx
import pytest
from sqlmodel import select

from stagent import config, db, notify, pipeline, sources
from stagent.db import Offer, StatusEvent
from stagent.sources import ats, email_alerts
from stagent.sources.base import Http, SourceError

DESC = ("<p>Au sein de l'équipe Data, tu entraîneras des modèles de machine learning avec Python, pandas, "
        "scikit-learn et SQL. Stage de 6 mois à partir d'avril 2027, Bac+4/5. Déploiement avec Docker et FastAPI. "
        "Tu travailleras avec les équipes produit pour mesurer l'impact des modèles.</p>")

GREENHOUSE = {"jobs": [
    {"id": 101, "title": "Stage - Data Scientist (H/F)", "absolute_url": "https://job-boards.greenhouse.io/acme/jobs/101",
     "location": {"name": "Paris, France"}, "content": DESC.replace("<", "&lt;").replace(">", "&gt;"),
     "updated_at": "2026-11-28T10:00:00-05:00", "metadata": []},
    {"id": 102, "title": "Senior Backend Engineer", "absolute_url": "https://job-boards.greenhouse.io/acme/jobs/102",
     "location": {"name": "Paris"}, "content": "&lt;p&gt;CDI&lt;/p&gt;", "updated_at": "2026-11-28T10:00:00Z"},
], "meta": {"total": 2}}

LEVER = [
    {"id": "abc-1", "text": "Data Scientist - Paris (Internship)", "hostedUrl": "https://jobs.lever.co/acme/abc-1",
     "applyUrl": "https://jobs.lever.co/acme/abc-1/apply", "createdAt": 1764300000000,
     "categories": {"commitment": "Internship", "location": "Paris", "team": "Science"},
     "descriptionPlain": "Rejoins l'équipe Science.", "lists": [{"text": "Missions", "content": DESC}],
     "additionalPlain": "", "workplaceType": "hybrid"},
    {"id": "abc-2", "text": "Account Executive", "hostedUrl": "https://jobs.lever.co/acme/abc-2", "createdAt": 1764300000000,
     "categories": {"commitment": "Full-time", "location": "Paris"}, "descriptionPlain": "Sales"},
]


def mock_http(routes: dict) -> Http:
    def handler(request: httpx.Request) -> httpx.Response:
        for prefix, payload in routes.items():
            if str(request.url).startswith(prefix):
                if isinstance(payload, int):
                    return httpx.Response(payload)
                return httpx.Response(200, json=payload)
        return httpx.Response(404)
    return Http(httpx.Client(transport=httpx.MockTransport(handler)), delay=0, retries=0)


def test_greenhouse_keeps_only_internships():
    offers = ats.greenhouse(mock_http({"https://boards-api.greenhouse.io/v1/boards/acme/jobs": GREENHOUSE}), "acme", "Acme")
    assert [o.title for o in offers] == ["Stage - Data Scientist (H/F)"]
    assert "machine learning" in offers[0].description and "<p>" not in offers[0].description


def test_lever_parses_lists_and_commitment():
    offers = ats.lever(mock_http({"https://api.lever.co/v0/postings/acme": LEVER}), "acme", "Acme")
    assert len(offers) == 1
    o = offers[0]
    assert o.contract_hint == "Internship" and o.apply_url.endswith("/apply")
    assert "scikit-learn" in o.description and o.published_at.year == 2025


def test_unknown_board_gives_clear_error():
    with pytest.raises(SourceError, match="introuvable"):
        ats.lever(mock_http({}), "nexistepas", None)


def test_lever_eu_instance():
    offers = ats.lever(mock_http({"https://api.eu.lever.co/v0/postings/acme": LEVER}), "acme", "Acme")
    assert len(offers) == 1


def test_error_message_is_kept(workspace, monkeypatch):
    from stagent.db import SourceRun
    def boom(h):
        raise SourceError("page introuvable")
    monkeypatch.setattr(sources, "jobs", lambda settings=None: [_job("lever:x", boom)])
    pipeline.collect(http=mock_http({}))
    with db.session() as s:
        run = s.exec(select(SourceRun)).one()
        assert not run.ok and run.message == "page introuvable"


@pytest.mark.parametrize("url,expected", [
    ("https://jobs.lever.co/mistral/0fc309fe-0847-4d04-95e6-906086fe45d0", ("lever", "mistral")),
    ("https://job-boards.greenhouse.io/artefactjobs/jobs/6486543002", ("greenhouse", "artefactjobs")),
    ("https://boards.greenhouse.io/mirakl", ("greenhouse", "mirakl")),
    ("https://jobs.ashbyhq.com/photoroom", ("ashby", "photoroom")),
    ("https://apply.workable.com/sezane-3/jobs/view/E10EB579F1", ("workable", "sezane-3")),
    ("https://jobs.smartrecruiters.com/Ubisoft2/744000", ("smartrecruiters", "Ubisoft2")),
    ("https://www.example.com/carrieres", None),
])
def test_detect_career_page(url, expected):
    assert ats.detect(url) == expected


LINKEDIN_HTML = """
<table><tr><td>
  <a href="https://www.linkedin.com/comm/jobs/view/4123456789/?trackingId=abc&amp;refId=x">Data Scientist Intern</a>
  <p>Acme AI</p><p>Paris, Île-de-France, France</p>
</td></tr><tr><td>
  <a href="https://www.linkedin.com/comm/jobs/view/4123456790/?trk=eml">Stage - Data Engineer (H/F)</a>
  <p>DataCorp</p><p>Courbevoie, Île-de-France</p>
</td></tr><tr><td><a href="https://www.linkedin.com/comm/jobs/search?keywords=data">Voir toutes les offres</a></td></tr></table>
"""


def _email(sender: str, html: str) -> bytes:
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = sender, "moi@gmail.com", "Alerte"
    m["Date"] = "Tue, 01 Dec 2026 08:00:00 +0100"
    m.set_content("version texte")
    m.add_alternative(html, subtype="html")
    return m.as_bytes()


def test_linkedin_alert_email():
    offers = email_alerts.parse_message(_email("LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>", LINKEDIN_HTML))
    assert [(o.title, o.company, o.location) for o in offers] == [
        ("Data Scientist Intern", "Acme AI", "Paris, Île-de-France, France"),
        ("Stage - Data Engineer (H/F)", "DataCorp", "Courbevoie, Île-de-France"),
    ]
    assert offers[0].url == "https://www.linkedin.com/jobs/view/4123456789/"


def test_wttj_and_indeed_alert_links():
    wttj = '<div><a href="https://www.welcometothejungle.com/fr/companies/mirakl/jobs/stage-data-scientist_paris?utm=x">Voir l\'offre</a></div>'
    o = email_alerts.parse_message(_email("Welcome to the Jungle <alerts@welcometothejungle.com>", wttj))[0]
    assert (o.title, o.company, o.location) == ("Stage data scientist", "Mirakl", "Paris")
    indeed = '<p><a href="https://fr.indeed.com/rc/clk/dl?jk=0123456789abcdef&amp;from=ja">Stagiaire Data Analyst</a></p><p>Acme</p><p>Paris (75)</p>'
    o = email_alerts.parse_message(_email("Indeed <alert@indeed.com>", indeed))[0]
    assert o.url == "https://fr.indeed.com/viewjob?jk=0123456789abcdef" and o.company == "Acme"


def test_unknown_sender_is_ignored():
    assert email_alerts.parse_message(_email("Promo <news@shop.com>", LINKEDIN_HTML)) == []


def test_imap_fetch_is_read_only(monkeypatch):
    monkeypatch.setenv("GMAIL_ADRESSE", "moi@gmail.com")
    monkeypatch.setenv("GMAIL_MOT_DE_PASSE_APPLICATION", "xxxx")
    calls = []

    class FakeImap:
        def __init__(self, host): calls.append(("host", host))
        def login(self, u, p): calls.append(("login", u))
        def select(self, box, readonly=False): calls.append(("select", readonly))
        def search(self, charset, *crit):
            return ("OK", [b"1"]) if "linkedin.com" in crit else ("OK", [b""])
        def fetch(self, num, what):
            calls.append(("fetch", what))
            return ("OK", [(b"1", _email("jobalerts-noreply@linkedin.com", LINKEDIN_HTML))])
        def logout(self): calls.append(("logout",))

    offers = email_alerts.fetch({"plateformes": ["linkedin"]}, imap_factory=FakeImap)
    assert len(offers) == 2
    assert ("select", True) in calls and ("fetch", "(BODY.PEEK[])") in calls  # ne marque pas les e-mails comme lus


def _job(ref, payload_fn):
    return sources.SourceJob(ref, ref, payload_fn, complete_listing=ref != "email")


def test_pipeline_dedup_expire_and_history(workspace, monkeypatch):
    http = mock_http({"https://boards-api.greenhouse.io/v1/boards/acme/jobs": GREENHOUSE})
    gh = _job("greenhouse:acme", lambda h: ats.greenhouse(h, "acme", "Acme"))
    alert = sources.SourceJob("email", "email", lambda h: [
        email_alerts.RawOffer(source="alerte-linkedin", source_ref="email:linkedin", source_id="1",
                              url="https://www.linkedin.com/jobs/view/1/", title="Data Scientist (Stage) H/F", company="Acme SAS")])
    monkeypatch.setattr(sources, "jobs", lambda settings=None: [gh, alert])

    reports = pipeline.collect(http=http)
    assert [r.new for r in reports] == [1, 0]  # l'alerte LinkedIn est la même offre que celle de Greenhouse
    with db.session() as s:
        offers = s.exec(select(Offer)).all()
        assert len(offers) == 1
        o = offers[0]
        assert json.loads(o.sources) == ["greenhouse:acme", "email:linkedin"]
        assert o.category == "Très pertinente" and o.status == "À analyser"

    # Deuxième passage : l'offre a disparu de la page carrière -> retirée.
    http2 = mock_http({"https://boards-api.greenhouse.io/v1/boards/acme/jobs": {"jobs": []}})
    monkeypatch.setattr(sources, "jobs", lambda settings=None: [gh])
    pipeline.collect(http=http2)
    with db.session() as s:
        o = s.exec(select(Offer)).one()
        assert o.expired and o.status == "Offre expirée"
        history = [e.to_status for e in s.exec(select(StatusEvent).where(StatusEvent.offer_id == o.id))]
        assert history == ["Nouvelle offre", "À analyser", "Offre expirée"]


def test_failing_source_does_not_block_others(workspace, monkeypatch):
    def boom(h):
        raise SourceError("clé absente")
    ok = _job("greenhouse:acme", lambda h: ats.greenhouse(h, "acme", "Acme"))
    monkeypatch.setattr(sources, "jobs", lambda settings=None: [_job("adzuna", boom), ok])
    reports = pipeline.collect(http=mock_http({"https://boards-api.greenhouse.io/v1/boards/acme/jobs": GREENHOUSE}))
    assert [r.ok for r in reports] == [False, True] and reports[0].message == "clé absente"


def test_rescore_when_criteria_change(workspace):
    oid = pipeline.add_manual("Stage Data Scientist", "Acme", "Paris", None, DESC * 2)
    with db.session() as s:
        assert s.get(Offer, oid).category != "Incompatible"
    crit = config.read_yaml(config.CRITERIA_FILE)
    crit["zones"] = ["Lyon"]
    crit["duree_min_mois"] = 7
    config.write_yaml(config.CRITERIA_FILE, crit)
    assert pipeline.score_all() == 1
    with db.session() as s:
        assert s.get(Offer, oid).category == "Incompatible"


def test_digest_sends_once(workspace, monkeypatch):
    pipeline.add_manual("Stage Data Scientist", "Acme", "Paris", "https://x/1", DESC * 2)
    sent = []
    assert notify.digest(send_fn=lambda *a: sent.append(a)) == 1
    assert "1 nouvelle(s)" in sent[0][0]
    assert notify.digest(send_fn=lambda *a: sent.append(a)) == 0
    assert len(sent) == 1


def test_secrets_never_in_error_messages():
    from stagent.sources.base import _short
    assert "secret123" not in _short("https://api.adzuna.com/x?app_id=1&app_key=secret123")


def test_non_json_response_is_explained():
    def handler(request):
        return httpx.Response(200, text="<html>Just a moment...</html>", headers={"content-type": "text/html"})
    http = Http(httpx.Client(transport=httpx.MockTransport(handler)), delay=0, retries=0)
    with pytest.raises(SourceError, match="réponse illisible"):
        ats.lever(http, "acme", "Acme")


def test_france_travail_errors_are_explained(monkeypatch):
    from stagent.sources import aggregators
    monkeypatch.setenv("FT_CLIENT_ID", "id")
    monkeypatch.setenv("FT_CLIENT_SECRET", "secret")
    aggregators._FT_TOKEN.clear()
    calls = []

    def handler(request):
        body = request.content.decode()
        calls.append(body)
        if "o2dsoffre" in body:
            return httpx.Response(400, json={"error": "invalid_scope"})
        return httpx.Response(400, json={"error": "invalid_client"})
    http = Http(httpx.Client(transport=httpx.MockTransport(handler)), delay=0, retries=0)
    with pytest.raises(SourceError, match="invalid_client"):
        aggregators._ft_token(http)
    assert len(calls) == 2  # second essai avec le seul scope api_offresdemploiv2

    def ok(request):
        body = request.content.decode()
        if "o2dsoffre" in body:
            return httpx.Response(400, json={"error": "invalid_scope"})
        return httpx.Response(200, json={"access_token": "t", "expires_in": 1499})
    aggregators._FT_TOKEN.clear()
    assert aggregators._ft_token(Http(httpx.Client(transport=httpx.MockTransport(ok)), delay=0, retries=0)) == "t"
