"""Agrégateurs avec API officielle : Adzuna et France Travail.

- Adzuna : clé gratuite sur https://developer.adzuna.com (ADZUNA_APP_ID, ADZUNA_APP_KEY).
  La description renvoyée est un extrait (environ 500 caractères) ; le lien mène à l'annonce complète.
- France Travail : application à créer sur https://francetravail.io, API « Offres d'emploi v2 »
  (FT_CLIENT_ID, FT_CLIENT_SECRET). Peu de stages y sont publiés : source d'appoint.
"""

from __future__ import annotations

import time

from .. import config
from .base import Http, RawOffer, SourceError, parse_date

IDF_DEPARTMENTS = ["75", "77", "78", "91", "92", "93", "94", "95"]


def auto_queries(limit: int = 8) -> list[str]:
    """Requêtes déduites de tes critères : « stage data analyst », « alternance data analyst »…"""
    crit = config.read_yaml(config.CRITERIA_FILE)
    contrat = crit.get("contrat") or "stage"
    kinds = contrat if isinstance(contrat, list) else [contrat]
    cibles = [t.strip() for t in crit.get("intitules_cibles") or [] if len(t.strip()) >= 4]
    titles = sorted(dict.fromkeys(cibles), key=lambda t: " " not in t)[:limit]  # les intitulés précis d'abord
    if not titles:
        titles = ["data", "développeur"]
    out = [f"{k} {t}" for t in titles for k in kinds]
    return list(dict.fromkeys(out))[: limit * len(kinds)]


def _queries(settings: dict, key: str) -> list[str]:
    q = settings.get(key)
    if not q or q == "auto" or q == ["auto"]:
        return auto_queries()
    return list(q)


def adzuna(http: Http, settings: dict) -> list[RawOffer]:
    app_id, app_key = config.secret("ADZUNA_APP_ID"), config.secret("ADZUNA_APP_KEY")
    if not (app_id and app_key):
        raise SourceError("clés Adzuna absentes : renseigne ADZUNA_APP_ID et ADZUNA_APP_KEY dans .env")
    out: dict[str, RawOffer] = {}
    for query in _queries(settings, "requetes"):
        for page in range(1, int(settings.get("pages", 2)) + 1):
            data = http.get_json(
                f"https://api.adzuna.com/v1/api/jobs/fr/search/{page}",
                params={
                    "app_id": app_id, "app_key": app_key, "results_per_page": 50,
                    "what": query, "where": settings.get("ou", "Ile-de-France"),
                    "max_days_old": settings.get("jours_max", 30), "content-type": "application/json",
                },
            )
            results = data.get("results", [])
            for j in results:
                jid = str(j.get("id"))
                if jid in out:
                    continue
                out[jid] = RawOffer(
                    source="adzuna", source_ref="adzuna", source_id=jid,
                    url=j.get("redirect_url", ""),
                    title=(j.get("title") or "").replace("<strong>", "").replace("</strong>", ""),
                    company=(j.get("company") or {}).get("display_name"),
                    location=(j.get("location") or {}).get("display_name"),
                    description=(j.get("description") or "").replace("<strong>", "").replace("</strong>", ""),
                    published_at=parse_date(j.get("created")),
                    contract_hint=" ".join(x for x in (j.get("contract_type"), j.get("contract_time")) if x) or None,
                    extra={"extrait": True},
                )
            if len(results) < 50:
                break
    return list(out.values())


_FT_TOKEN: dict[str, float | str] = {}


def _ft_token(http: Http) -> str:
    if _FT_TOKEN.get("exp", 0) > time.time() + 30:
        return str(_FT_TOKEN["token"])
    cid, secret = config.secret("FT_CLIENT_ID"), config.secret("FT_CLIENT_SECRET")
    if not (cid and secret):
        raise SourceError("identifiants France Travail absents : renseigne FT_CLIENT_ID et FT_CLIENT_SECRET dans .env")
    url = "https://entreprise.francetravail.fr/connexion/oauth2/access_token"
    data = None
    # Certaines applications n'ont que le scope « api_offresdemploiv2 » : on réessaie sans « o2dsoffre ».
    for scope in ("api_offresdemploiv2 o2dsoffre", "api_offresdemploiv2", f"api_offresdemploiv2 o2dsoffre application_{cid}"):
        r = http.client.post(url, params={"realm": "/partenaire"},
                             data={"grant_type": "client_credentials", "client_id": cid, "client_secret": secret, "scope": scope})
        if r.status_code == 200:
            data = r.json()
            break
        try:
            err = r.json()
        except ValueError:
            err = {}
        code = err.get("error", f"erreur {r.status_code}")
        if code == "invalid_scope":
            continue
        if code == "invalid_client":
            raise SourceError("France Travail refuse les identifiants (invalid_client) : vérifie FT_CLIENT_ID et FT_CLIENT_SECRET "
                              "dans .env (sans espace ni guillemet) et que ton application est bien active sur francetravail.io")
        raise SourceError(f"France Travail refuse la connexion ({code}{' : ' + err['error_description'] if err.get('error_description') else ''})")
    if data is None:
        raise SourceError("France Travail refuse l'accès aux offres (invalid_scope) : l'application dont viennent FT_CLIENT_ID "
                          "et FT_CLIENT_SECRET n'est pas (encore) abonnée à l'API « Offres d'emploi ». Sur francetravail.io > "
                          "Mon espace > tes applications : vérifie que c'est la même application que dans .env, qu'elle est "
                          "abonnée à « Offres d'emploi » et que l'abonnement est validé (il peut prendre un moment)")
    _FT_TOKEN.update(token=data["access_token"], exp=time.time() + int(data.get("expires_in", 1400)))
    return str(_FT_TOKEN["token"])


def france_travail(http: Http, settings: dict) -> list[RawOffer]:
    token = _ft_token(http)
    out: dict[str, RawOffer] = {}
    deps = [str(d) for d in settings.get("departements") or IDF_DEPARTMENTS]
    groups = [",".join(deps[i:i + 5]) for i in range(0, len(deps), 5)]  # l'API accepte 5 départements par requête
    for kw in _queries(settings, "mots_cles"):
        for dep in groups:
            r = http.client.get(
                "https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search",
                params={"motsCles": kw, "departement": dep, "range": "0-149", "publieeDepuis": settings.get("jours_max", 31)},
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
            if r.status_code == 204:
                continue
            if r.status_code >= 400:
                raise SourceError(f"France Travail : erreur {r.status_code}")
            for j in r.json().get("resultats", []):
                jid = str(j.get("id"))
                lieu = (j.get("lieuTravail") or {}).get("libelle")
                out[jid] = RawOffer(
                    source="france-travail", source_ref="france-travail", source_id=jid,
                    url=(j.get("origineOffre") or {}).get("urlOrigine") or f"https://candidat.francetravail.fr/offres/recherche/detail/{jid}",
                    title=j.get("intitule", ""),
                    company=(j.get("entreprise") or {}).get("nom"),
                    location=lieu,
                    description=j.get("description") or "",
                    published_at=parse_date(j.get("dateCreation")),
                    contract_hint=j.get("typeContratLibelle") or j.get("typeContrat"),
                )
            time.sleep(http.delay)
    return list(out.values())
