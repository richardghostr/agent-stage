from datetime import date

import pytest

from stagent import config, profile, scoring
from stagent import extract as ex
from stagent.skills import find_skills


def ctx():
    p = profile.load(config.PROFILE_FILE)
    return config.read_yaml(config.CRITERIA_FILE), profile.evidence(p), profile.study_year(p)


def evaluate(title, description="", location="Paris", hint=None, remote=None, company="Acme", published=date(2026, 12, 1)):
    crit, ev, year = ctx()
    return scoring.evaluate(title=title, description=description, location_raw=location, contract_hint=hint,
                            remote_hint=remote, company=company, published=published, criteria=crit, ev=ev,
                            study_year=year, today=date(2026, 12, 2))


GOOD = """Au sein de l'équipe Data, tu participeras à la conception de modèles de machine learning
pour prévoir la demande. Missions : nettoyage et préparation des données avec Python, pandas et SQL,
entraînement de modèles scikit-learn et XGBoost, mise en production via une API FastAPI et Docker.
Profil : étudiant en école d'ingénieur, Bac+4/5, stage de 6 mois à partir d'avril 2027. Anglais apprécié.
Nous offrons un environnement stimulant, des projets variés et une équipe bienveillante pour progresser."""


@pytest.mark.parametrize("text,expected", [
    ("Stage de 6 mois à partir d'avril 2027", (6, 6)),
    ("Durée : 4 à 6 mois", (4, 6)),
    ("6-month internship starting in April 2027", (6, 6)),
    ("Internship duration: 5 months", (5, 5)),
    ("Vous avez 3 mois d'expérience ? Stage de 6 mois.", (6, 6)),
])
def test_duration(text, expected):
    assert ex.duration(text).value == expected


@pytest.mark.parametrize("title,text,expected", [
    ("Stage Data", "Début : avril 2027", "2027-04"),
    ("Stage Data", "Starting in March 2027 for 6 months", "2027-03"),
    ("Stage Data", "Stage à pourvoir dès que possible", "asap"),
    ("Stage 2027 - Data Scientist", "Rejoins-nous !", "2027"),
    ("Stage Data", "Date de début : 01/05/2027", "2027-05"),
])
def test_start(title, text, expected):
    assert ex.start(title, text).value == expected


def test_contract_title_wins_over_description():
    c = ex.contract("Stage Data Analyst", None, "Possibilité d'embauche en CDI à l'issue du stage.")
    assert c.value == "stage"
    assert ex.contract("Alternance - Data Engineer", None, "").value == "alternance"
    assert ex.contract("Stage ou alternance - Data", None, "").value == "stage"


def test_location():
    assert ex.location("Paris, Île-de-France, France", "").value == "zone"
    assert ex.location("92400 Courbevoie", "").value == "zone"
    assert ex.location("Lyon", "").value == "hors-zone"
    assert ex.location(None, "").value == "inconnu"
    lyon = [{"nom": "Métropole de Lyon", "lieux": ["Lyon", "Villeurbanne"], "codes_postaux": ["69"]}]
    assert ex.location("69100 Villeurbanne", "", lyon).value == "zone"
    assert ex.location("Lyon 3e", "", ["Lyon"]).value == "zone"
    assert ex.location("Paris", "", lyon).value == "hors-zone"


def test_skills_detection_avoids_false_positives():
    names = {s.name for s in find_skills("Expérience en diffusion de contenus et express shipping ; R et Python ; scikit-learn")}
    assert "IA générative" not in names and "Node.js" not in names
    assert {"Python", "scikit-learn", "R"} <= names


def test_profile_evidence_comes_from_projects(workspace):
    ev = profile.evidence(profile.load(config.PROFILE_FILE))
    assert ev["Python"].weight == 1.0  # stage d'exemple + projets
    assert ev["SQL"].pro  # cité dans le stage d'exemple
    assert "Spark" not in ev  # jamais utilisé : absent du profil
    assert ev["XGBoost"].projects


def test_good_offer_is_very_relevant(workspace):
    r, e = evaluate("Stage Data Scientist - Machine Learning (H/F)", GOOD)
    assert not r.eliminatory, r.eliminatory
    assert r.category == "Très pertinente", r.summary
    assert r.score >= 75
    assert {m["competence"] for m in r.matched} >= {"Python", "pandas", "XGBoost", "FastAPI", "Docker"}


def test_eliminatory_beats_score(workspace):
    r, _ = evaluate("Alternance Data Scientist", GOOD)
    assert r.category == "Incompatible"
    assert any("alternance" in x.lower() for x in r.eliminatory)
    r, _ = evaluate("Stage Data Scientist", GOOD.replace("6 mois", "2 mois"))
    assert r.category == "Incompatible" and any("courte" in x for x in r.eliminatory)
    r, _ = evaluate("Stage Data Scientist", GOOD, location="Lyon, France")
    assert r.category == "Incompatible"
    r, _ = evaluate("Stage Data Scientist", GOOD.replace("avril 2027", "janvier 2027"))
    assert r.category == "Incompatible" and any("avant" in x for x in r.eliminatory)
    r, _ = evaluate("Stage Data Scientist", GOOD + " Allemand courant obligatoire.")
    assert r.category == "Incompatible"


def test_off_target_offer_scores_low(workspace):
    desc = ("Rejoins l'équipe commerciale pour prospecter de nouveaux clients, organiser des événements, "
            "suivre le pipeline commercial dans Excel et le CRM. Stage de 6 mois à partir d'avril 2027 à Paris. ") * 2
    r, _ = evaluate("Stage Business Developer", desc)
    assert r.category in ("Peu pertinente", "À examiner")
    assert r.score < 60


def test_end_of_studies_is_flagged(workspace):
    r, _ = evaluate("Stage de fin d'études - Data Scientist", GOOD.replace("Bac+4/5", "en dernière année"))
    assert any("fin d'études" in w for w in r.warnings)


def test_title_only_offer_is_capped(workspace):
    r, _ = evaluate("Data Scientist Intern", "")
    assert r.category in ("À examiner", "Peu pertinente")
    assert any("Description absente" in w for w in r.warnings)


def test_every_criterion_is_explained(workspace):
    r, _ = evaluate("Stage Data Scientist", GOOD)
    assert [c.key for c in r.criteria] == ["missions", "technique", "niveau", "duree", "debut", "lieu"]
    assert all(c.reason for c in r.criteria)
    assert sum(c.max for c in r.criteria) == 100


def test_level_depends_on_study_year():
    e = ex.extract("Stage de fin d'études Data", "Stage de fin d'études, Bac+5.", "Paris", None)
    full, _ = scoring.score_level(e, 5)
    low, warn = scoring.score_level(e, 4)
    assert full.points == full.max and low.points < low.max and warn


def test_alternance_can_be_targeted(workspace):
    crit, ev, year = ctx()
    crit.update(contrat=["alternance"], termes_exclus_titre=[], duree_max_mois=24)
    desc = GOOD.replace("stage de 6 mois", "alternance de 12 mois")
    r, _ = scoring.evaluate(title="Alternance Data Scientist", description=desc, location_raw="Paris", contract_hint=None,
                            remote_hint=None, company="Acme", published=date(2026, 12, 1), criteria=crit, ev=ev,
                            study_year=year, today=date(2026, 12, 2))
    assert not any("Contrat" in x for x in r.eliminatory), r.eliminatory
    r2, _ = scoring.evaluate(title="Stage Data Scientist", description=GOOD, location_raw="Paris", contract_hint=None,
                             remote_hint=None, company="Acme", published=date(2026, 12, 1), criteria=crit, ev=ev,
                             study_year=year, today=date(2026, 12, 2))
    assert any("Contrat stage" in x for x in r2.eliminatory)
