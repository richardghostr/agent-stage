"""Commandes : python -m stagent <commande>."""

from __future__ import annotations

import argparse
import logging
import shutil
import sys
from logging.handlers import RotatingFileHandler

from . import config, db


def setup_logging() -> None:
    config.ensure_dirs()
    handler = RotatingFileHandler(config.LOG_PATH, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s : %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    console = logging.StreamHandler()
    console.setLevel(logging.WARNING)
    root.addHandler(console)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # n'écrit pas les URL (et leurs clés) dans le journal


def purge_data(keep_config: bool = True) -> None:
    """Supprime offres, historique, journal et sauvegardes. Garde le profil et les critères si demandé."""
    from sqlalchemy import text

    with db.session() as s:
        for table in ("statusevent", "offer", "sourcerun", "actionlog"):
            s.exec(text(f"DELETE FROM {table}"))
        s.commit()
        s.exec(text("VACUUM"))
    if config.LOG_PATH.exists():
        config.LOG_PATH.write_text("", encoding="utf-8")
    shutil.rmtree(config.BACKUP_DIR, ignore_errors=True)
    if not keep_config:
        for p in (config.PROFILE_FILE, config.CRITERIA_FILE, config.SOURCES_FILE, config.APP_FILE):
            p.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m stagent", description="Agent de recherche de stage")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="crée la base et vérifie la configuration")
    srv = sub.add_parser("serve", help="lance l'interface et les tâches planifiées")
    srv.add_argument("--sans-planification", action="store_true")
    col = sub.add_parser("collecter", help="lance une recherche maintenant")
    col.add_argument("--source", help="ex. lever:mistral, adzuna, email")
    sub.add_parser("noter", help="recalcule tous les scores")
    sub.add_parser("tester-sources", help="vérifie chaque source sans rien enregistrer")
    al = sub.add_parser("alertes", help="affiche ce qui est lu dans tes e-mails d'alerte, sans rien enregistrer")
    al.add_argument("--jours", type=int, default=7)
    sub.add_parser("resume", help="envoie maintenant l'e-mail des offres pertinentes")
    pg = sub.add_parser("purger", help="supprime toutes les données collectées")
    pg.add_argument("--tout", action="store_true", help="supprime aussi profil, critères et sources")
    args = parser.parse_args(argv)
    setup_logging()

    if args.cmd == "init":
        from . import profile
        created = config.install_defaults()
        for name in created:
            print(f"Créé : config/{name} (à partir de config/exemples/{name})")
        raw = config.read_yaml(config.PROFILE_FILE)
        migrated, changed = profile.migrate(raw)
        if changed:
            config.write_yaml(config.PROFILE_FILE, migrated, config.header_of(config.PROFILE_FILE))
            print("Profil mis au nouveau format (ancienne version gardée dans data/sauvegardes/).")
        db.engine()
        try:
            p = profile.load()
        except profile.ProfileError as exc:
            print(f"ERREUR dans config/profil.yaml : {exc}")
            print("Corrige le fichier (guide : docs/PROFIL.md), puis relance.")
            return 1
        ev = profile.evidence(p)
        print(f"Base : {config.DB_PATH}")
        print(f"Profil : {len(p['projets'])} projets, {len(ev)} compétences prouvées.")
        missing = profile.missing_answers(p)
        if missing:
            print("Réponses de formulaire à compléter dans le profil : " + ", ".join(missing))
        if (p.get("identite") or {}).get("email") == "camille.martin@example.com":
            print("\n>>> Ton profil est encore l'exemple fictif (Camille Martin) : remplace-le par tes informations")
            print(">>> dans config/profil.yaml ou depuis la page « Profil » de l'application. Guide : docs/PROFIL.md")
        return 0

    if args.cmd == "serve":
        import uvicorn

        from .web.app import create_app
        srv_cfg = config.app_settings()["serveur"]
        host = srv_cfg["hote"]
        if host not in ("127.0.0.1", "localhost"):
            print("Par sécurité, l'interface n'écoute que sur 127.0.0.1.")
            host = "127.0.0.1"
        print(f"Interface : http://{host}:{srv_cfg['port']}")
        uvicorn.run(create_app(with_scheduler=not args.sans_planification), host=host, port=int(srv_cfg["port"]), log_level="warning")
        return 0

    if args.cmd == "collecter":
        from . import pipeline
        for r in pipeline.collect(args.source):
            mark = "ok    " if r.ok else "ERREUR"
            print(f"{mark} {r.source:28} {r.message or ''}  (lues {r.fetched}, nouvelles {r.new})")
        return 0

    if args.cmd == "noter":
        from . import pipeline
        print(f"{pipeline.score_all(force=True)} offre(s) notée(s).")
        return 0

    if args.cmd == "tester-sources":
        from . import sources
        from .sources.base import Http, SourceError
        http = Http()
        settings = sources.configured()
        for key in ("adzuna", "france_travail", "alertes_email"):
            settings.setdefault(key, {})["active"] = True
        failed = 0
        for job in sources.jobs(settings):
            try:
                n = len(job.run(http))
                print(f"ok      {job.ref:28} {n} offre(s) de stage")
            except SourceError as exc:
                failed += 1
                print(f"ERREUR  {job.ref:28} {exc}")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"ERREUR  {job.ref:28} {type(exc).__name__}: {exc}")
        return 1 if failed else 0

    if args.cmd == "alertes":
        from .sources import email_alerts
        from .sources.base import SourceError
        try:
            offers = email_alerts.fetch({**(config.read_yaml(config.SOURCES_FILE).get("alertes_email") or {}), "jours": args.jours})
        except SourceError as exc:
            print(f"ERREUR : {exc}")
            return 1
        for o in offers:
            print(f"[{o.extra.get('plateforme')}] {o.title} | {o.company or '?'} | {o.location or '?'}\n    {o.url}")
        print(f"{len(offers)} offre(s) lue(s) dans tes alertes des {args.jours} derniers jours.")
        return 0

    if args.cmd == "resume":
        from . import notify
        try:
            n = notify.digest(only_new=False)
        except notify.NotifyError as exc:
            print(f"ERREUR : {exc}")
            return 1
        print(f"E-mail envoyé ({n} offre(s))." if n else "Rien à envoyer.")
        return 0

    if args.cmd == "purger":
        answer = input("Supprimer toutes les données collectées ? Tape SUPPRIMER : ")
        if answer.strip() != "SUPPRIMER":
            print("Annulé.")
            return 1
        purge_data(keep_config=not args.tout)
        print("Données supprimées.")
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
