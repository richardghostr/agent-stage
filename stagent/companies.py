"""Import d'une liste d'entreprises : l'agent cherche leur page carrière et suit celles qu'il sait lire.

Pour chaque entreprise : l'adresse donnée est utilisée si c'est déjà une page d'ATS connue ; sinon l'agent essaie
les 7 plateformes avec des identifiants tirés du nom et du site. Une page n'est suivie d'office que si elle est
fiable (nom affiché identique, ou offres situées en France). Les autres entreprises sont gardées « à surveiller »
avec le lien de leur site carrière : leurs offres arrivent par Adzuna, France Travail, tes alertes ou le favori.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import config, db, sources
from .sources import ats
from .sources.base import Http

state: dict = {"running": False, "total": 0, "done": 0, "current": "", "followed": [], "review": [], "watch": []}
_lock = threading.Lock()


def start(text: str, auto_follow: bool = True, http: Http | None = None, wait: bool = False, workers: int = 6) -> int:
    companies = ats.parse_company_list(text)[:200]
    if not companies or not _lock.acquire(blocking=False):
        return 0
    state.update(running=True, total=len(companies), done=0, current="", followed=[], review=[], watch=[])
    http = http or Http(delay=0.35, retries=0)

    def job():
        try:
            cfg = sources.configured()
            known = {f"{b['plateforme']}:{b['id']}" for b in cfg.get("pages_carrieres") or []}
            results = []
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="entreprise") as pool:
                futs = {pool.submit(ats.discover, http, name, None, url): (name, url) for name, url in companies}
                for fut in as_completed(futs):
                    name, url = futs[fut]
                    try:
                        found = fut.result()
                    except Exception:  # noqa: BLE001 - une entreprise en échec n'arrête pas l'import
                        found = []
                    results.append((name, url, found))
                    state["done"] += 1
                    state["current"] = name
            order = {n: i for i, (n, _) in enumerate(companies)}
            results.sort(key=lambda r: order.get(r[0], 0))
            cfg = sources.configured()  # relu : la page a pu être modifiée pendant la recherche
            boards = cfg.setdefault("pages_carrieres", [])
            watch = cfg.setdefault("a_surveiller", [])
            watched = {w.get("entreprise", "").lower() for w in watch}
            for name, url, found in results:
                sure = [f for f in found if f.get("direct") or ats.trustworthy(f, name)]
                if sure and auto_follow:
                    best = sure[0]
                    key = f"{best['plateforme']}:{best['id']}"
                    if key not in known:
                        boards.append({"plateforme": best["plateforme"], "id": best["id"], "entreprise": name})
                        known.add(key)
                    state["followed"].append({"nom": name, **best})
                elif found:
                    state["review"].append({"nom": name, "pages": found})
                else:
                    state["watch"].append({"nom": name, "site": url})
                    if name.lower() not in watched:
                        watch.append({"entreprise": name, "site": url})
                        watched.add(name.lower())
            config.write_yaml(config.SOURCES_FILE, cfg, config.header_of(config.SOURCES_FILE))
            with db.session() as s:
                db.log(s, "import d'entreprises", f"{len(state['followed'])} suivie(s), {len(state['review'])} à vérifier, "
                                                   f"{len(state['watch'])} à surveiller")
                s.commit()
        finally:
            state.update(running=False, current="")
            _lock.release()

    t = threading.Thread(target=job, daemon=True, name="import-entreprises")
    t.start()
    if wait:
        t.join()
    return len(companies)
