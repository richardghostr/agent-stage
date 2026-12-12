# Agent de stage

Un assistant **personnel et local** pour chercher un stage (ou une alternance) et préparer ses candidatures.

- Il **collecte** les offres sur plusieurs sources, **en parallèle** : pages carrières des entreprises (7 plateformes), Adzuna, France Travail, et tes alertes e-mail LinkedIn, Welcome to the Jungle, Indeed ou JobTeaser. Il **trouve tout seul** la page carrière d'une entreprise à partir de son nom.
- Un favori **« Envoyer à l'agent »** ajoute en un clic une offre vue sur n'importe quel site (LinkedIn, Indeed…), sans collecte automatique de ces sites.
- Il **note chaque offre sur 100** par rapport à ton profil réel, en expliquant chaque point.
- Il **prépare un dossier sur mesure** : CV adapté, lettre de motivation, e-mail, présentation courte, à l'unité ou **pour tes N meilleures offres d'un coup**. Tout est vérifié pour que rien ne soit inventé.
- Il **rédige les réponses aux questions ouvertes** des formulaires (« Racontez une anecdote », « Why us? ») à partir de tes vraies expériences, avec l'IA locale.
- **Candidature express** : un bouton trouve, prépare et lit les formulaires ; après ta relecture, un second bouton **envoie** les candidatures simples (l'agent clique lui-même) et ouvre pré-remplies celles qui ont un CAPTCHA.
- Il **suit tes candidatures** : statuts, historique, relances, e-mail récapitulatif.

Tout tourne sur ton ordinateur. Tes données, tes clés et ton profil ne quittent pas ta machine. L'IA de rédaction (facultative) tourne aussi en local, via Ollama.

> Interface et documents en français. Les offres en anglais sont gérées : elles sont reconnues et notées ; avec l'IA, la lettre est rédigée en anglais.

---

## Sommaire

1. [Installation](#1-installation)
2. [Créer ton profil](#2-créer-ton-profil-inscription)
3. [Régler tes critères](#3-régler-tes-critères)
4. [Brancher les sources d'offres](#4-brancher-les-sources-doffres)
5. [IA locale pour les lettres (facultatif)](#5-ia-locale-pour-les-lettres-facultatif)
6. [Utilisation au quotidien](#6-utilisation-au-quotidien)
7. [Comment le score est calculé](#7-comment-le-score-est-calculé)
8. [Ce que l'agent fait, et ce qu'il ne fera jamais](#8-ce-que-lagent-fait-et-ce-quil-ne-fera-jamais)
9. [Mettre à jour, sauvegarder, désinstaller](#9-mettre-à-jour-sauvegarder-désinstaller)
10. [Dépannage](#10-dépannage)
11. [Pour les développeurs](#11-pour-les-développeurs)

---

## 1. Installation

**Il te faut :**
- **Python 3.11 ou plus récent** ([python.org](https://www.python.org/downloads/)). Sous Windows, coche « Add Python to PATH » pendant l'installation.
- **Git**, pour récupérer le projet. Tu peux aussi télécharger le ZIP depuis GitHub (bouton « Code » puis « Download ZIP »).
- Environ 1 Go d'espace disque : dépendances et navigateur intégré qui fabrique les PDF.

**Récupérer le projet :**

```bash
git clone https://github.com/<utilisateur>/<depot>.git agent-stage
cd agent-stage
```

**Lancer :**

| Système | Action |
|---|---|
| Windows | double-clic sur `lancer.bat` |
| macOS / Linux | `./lancer.sh` dans un terminal |

Au **premier lancement**, le script :
1. crée un environnement Python dans `.venv/` et installe les dépendances ;
2. installe le navigateur Chromium utilisé pour les PDF et les formulaires ;
3. crée tes fichiers de configuration dans `config/` à partir des exemples de `config/exemples/` ;
4. ouvre l'application sur **http://127.0.0.1:8765**.

Laisse la fenêtre du terminal ouverte : l'application et les recherches planifiées tournent tant qu'elle l'est.

<details>
<summary>Installation manuelle (sans les scripts)</summary>

```bash
python -m venv .venv
# Windows : .venv\Scripts\activate    —    macOS/Linux : source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
python -m stagent init
python -m stagent serve
```
</details>

---

## 2. Créer ton profil (inscription)

C'est **l'étape la plus importante**. Au premier lancement, l'application ouvre une page **Bienvenue** qui te guide en 8 étapes :

1. **Importe ton CV** (PDF, Word ou texte) : l'agent pré-remplit le formulaire avec ce qu'il y trouve. Si l'IA locale (Ollama) est installée, la lecture est plus fine.
2. **Importe ta lettre de motivation de base** (facultatif). Elle sert de modèle : écris `[Entreprise]` et `[Poste]` là où ils doivent changer, et l'agent les remplace pour chaque offre.
3. **Vérifie et complète** chaque étape : toi, ce que tu cherches (contrat, durée, dates, zone, domaine), formation, expériences, projets, compétences, CV et lettre, questions fréquentes des formulaires.
4. Clique sur **Terminer et découvrir mes offres**.

Ensuite, tout se modifie depuis l'onglet **Profil** : mêmes rubriques, sur une seule page, avec un bouton pour réimporter un CV ou une lettre. Une copie de l'ancienne version est gardée dans `data/sauvegardes/` à chaque enregistrement.

Le profil est la **seule source de vérité** de l'agent : le CV, la lettre et les formulaires ne contiendront rien qui n'y figure pas. Écris donc tes vrais chiffres et tes vraies réalisations, et laisse vide ce que tu ne sais pas : l'agent te le demandera au lieu de l'inventer. L'import d'un CV est approximatif par nature : relis tout avant d'enregistrer.

**Option « Joindre mon CV importé tel quel »** (étape *CV et lettre*) : si tu préfères envoyer ton propre CV PDF plutôt que celui que l'agent adapte à chaque offre.

Tu préfères éditer le fichier ? Il est dans `config/profil.yaml`, et l'onglet Profil a aussi un **Mode avancé** pour le modifier en texte. 👉 Guide du format : [docs/PROFIL.md](docs/PROFIL.md)

---

## 3. Régler tes critères

Dans `config/criteres.yaml` ou la page **Critères** :
- **durée** minimale et maximale (en mois) ;
- **fenêtre de début** (au plus tôt, au plus tard) ;
- **zones** acceptées :
  - `Île-de-France` est reconnue avec toutes ses villes et ses codes postaux ;
  - pour une autre région, liste ses villes et les débuts de ses codes postaux (voir l'exemple dans le fichier) ;
- **ton domaine** :
  - par défaut, la data et l'IA ;
  - pour du développement ou un autre domaine, change `familles_cibles`, `langages_cibles`, `mots_domaine` et `intitules_cibles` (exemples dans le fichier) ;
- **termes éliminatoires**, entreprises prioritaires ou exclues.

Chaque modification renote automatiquement toutes les offres.

---

## 4. Brancher les sources d'offres

### 4.1 Pages carrières (sans compte, recommandé)

Beaucoup d'entreprises publient leurs offres sur Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Recruitee ou Personio, qui ont des API ou des flux publics.

- **Le plus simple** : page **Sources** > **Suivre des entreprises**. Tape des noms (« Doctolib, Qonto, Back Market »), l'agent essaie les 7 plateformes et te montre celles qui répondent, avec le nombre d'offres et de stages. Coche, puis **Suivre la sélection**. Des idées d'entreprises sont proposées en un clic.
- **Une longue liste** (« Importer une longue liste d'entreprises ») : colle-la telle quelle, une entreprise par ligne avec ou sans son site (« Sanofi : sanofi.com/fr/carrieres »). L'agent vérifie chaque entreprise sur les 7 plateformes (quelques minutes) et suit directement les pages fiables (nom identique ou offres en France). Les pages incertaines te sont proposées ; les entreprises sans page lisible (Workday, sites maison) vont dans « À surveiller », avec le lien de leur site.
- Ou colle l'adresse de la page carrière (lien « Ajouter avec l'adresse »).

L'agent ne garde que les offres de stage ou d'alternance, avec leur description complète, et repère celles qui sont retirées. Toutes les sources sont interrogées **en même temps**, avec une pause polie entre deux requêtes vers un même site.

### 4.1 bis Une offre vue ailleurs : lien ou favori

Page **Offres** > **Ajouter une offre** :
- **Colle le lien** d'une annonce : l'agent lit l'offre (API de la plateforme ou fiche structurée schema.org de la page), la note et l'ajoute.
- **Favori « Envoyer à l'agent »** : fais glisser le bouton dans ta barre de favoris. Sur LinkedIn, Indeed ou tout autre site, ouvre l'offre et clique sur le favori : la page que *tu* regardes arrive pré-remplie dans l'agent, tu vérifies et tu ajoutes. Ces sites interdisant la collecte automatique, l'agent ne les télécharge jamais lui-même.

### 4.2 Clés et mots de passe

Le plus simple : **Réglages > Connexions**. Colle tes clés Adzuna, France Travail ou Gmail, clique sur **Connecter** : elles sont enregistrées dans `.env`, la source est activée et testée. Le détail ci-dessous sert si tu préfères éditer le fichier.

Les sources suivantes demandent une clé. Crée ton fichier `.env` à partir du modèle :

```bash
# Windows (dans le dossier du projet)
copy .env.example .env
notepad .env
# macOS / Linux
cp .env.example .env && nano .env
```

> Sous Windows, ne crée pas le fichier avec « Nouveau document texte » : il s'appellerait `.env.txt` et ne serait pas lu.

| Variable | Sert à | Où l'obtenir |
|---|---|---|
| `GMAIL_ADRESSE`, `GMAIL_MOT_DE_PASSE_APPLICATION` | lire tes alertes e-mail, t'envoyer les notifications, créer des brouillons de candidature | Active la validation en deux étapes de ton compte Google, puis crée un **mot de passe d'application** sur https://myaccount.google.com/apppasswords (16 lettres, à coller sans espaces). **Jamais ton vrai mot de passe.** |
| `NOTIF_DESTINATAIRE` | adresse qui reçoit les notifications (facultatif) | par défaut, ton Gmail |
| `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | agrégateur d'offres | compte gratuit sur https://developer.adzuna.com |
| `FT_CLIENT_ID`, `FT_CLIENT_SECRET` | offres de France Travail | sur https://francetravail.io, crée une application et abonne-la à l'API « Offres d'emploi v2 ». La clé secrète ne s'affiche qu'à la création. |

Relance l'application après avoir modifié `.env` : il n'est lu qu'au démarrage. Ensuite, dans **Sources**, clique sur **Tester** puis sur **Activer** pour chaque source.

### 4.3 Alertes e-mail (LinkedIn, Welcome to the Jungle, Indeed, JobTeaser)

Ces sites interdisent le scraping. L'agent lit donc les **alertes qu'ils t'envoient par e-mail**, en lecture seule. Crée des alertes sur chaque site (par exemple « stage data analyst » dans ta ville) avec envoi vers ton Gmail, puis active « Alertes e-mail » dans **Sources**.

La commande `python -m stagent alertes --jours 7` montre ce qui est lu dans tes e-mails, sans rien enregistrer.

Une offre venue d'une alerte n'a souvent que son titre. Colle sa description dans la fiche de l'offre pour obtenir une note complète.

---

## 5. IA locale pour les lettres (facultatif)

Sans IA, l'agent assemble la lettre à partir d'un modèle et de tes faits : c'est sobre, mais exact. Avec l'IA, la lettre est rédigée pour chaque offre, toujours à partir de tes seuls faits, et vérifiée ensuite.

1. Installe [Ollama](https://ollama.com/download) et lance-le.
2. Dans un terminal, tape `ollama pull qwen3:8b` (environ 5 Go). Ce modèle convient à un PC avec une carte graphique de 6 Go ou plus, ou 16 Go de mémoire. Sur un PC plus modeste, utilise `qwen3:4b` et indique-le dans `config/application.yaml`, rubrique `ia`.
3. La page **Sources** affiche « IA locale : prête ».

Rien n'est envoyé sur Internet : le modèle tourne sur ta machine.

---

## 6. Utilisation au quotidien

L'interface tient en cinq onglets : **Accueil**, **Offres**, **Candidatures**, **Profil**, **Réglages**.

- **Accueil** : la prochaine chose à faire (une seule), le bouton **Lancer ma recherche** (chercher, préparer les meilleures offres, lire leurs formulaires), et la liste **Premiers pas** tant que l'outil n'est pas prêt (Adzuna, entreprises suivies, première recherche…).
- **Candidatures** : un tableau en colonnes (à préparer, à relire, prêtes, envoyées, entretiens, refus). Fais glisser une carte pour la changer d'étape ; une candidature faite à la main se dépose dans « Envoyées ».
- **Réglages** : ce que tu cherches, où chercher, connexions (clés), espaces candidats, IA locale, rythme d'envoi.

1. **Tableau de bord** : le parcours de tes candidatures (détectées, pertinentes, préparées, envoyées, entretiens), les offres à regarder en premier, les relances. Les recherches tournent toutes les 4 heures (réglable dans **Critères**). Tu peux aussi cliquer sur **Lancer une recherche** (ou touche <kbd>R</kbd>) : la progression de chaque source s'affiche en direct.
2. **Préparer mes candidatures** (tableau de bord) : choisis combien, l'agent prépare en arrière-plan le dossier des meilleures offres qui n'en ont pas. Tu relis et valides chacun ensuite. Rien n'est envoyé.
3. **Liste des offres** : filtre instantané en tapant, pastilles de pertinence, <kbd>J</kbd>/<kbd>K</kbd> pour parcourir, <kbd>Entrée</kbd> pour ouvrir, <kbd>?</kbd> pour tous les raccourcis.
4. **Fiche d'une offre** :
   - le **détail de la note**, critère par critère, avec les technologies demandées présentes ou absentes de ton profil ;
   - le **suivi** : 12 statuts, historique, notes personnelles.
5. **Préparer la candidature** :
   - CV adapté (PDF, plus une version `.tex` pour Overleaf), lettre en PDF, e-mail et présentation courte ;
   - les **erreurs** (chiffre ou technologie absents de ton profil) bloquent la validation ;
   - les **points d'attention** sont à relire ;
   - corrige directement dans la page, puis clique sur **J'ai relu : valider le dossier**.
6. **Envoi** :
   - **Analyser le formulaire** liste chaque champ et ce que l'agent y mettrait ;
   - **Ouvrir et pré-remplir** ouvre une vraie fenêtre, remplit, joint les fichiers et encadre le bouton d'envoi. **Tu vérifies et tu cliques.** L'offre passe à « Envoyée » quand la plateforme confirme ;
   - pour LinkedIn, Indeed, Welcome to the Jungle, JobTeaser, Workday ou Taleo, une **fiche manuelle** donne les valeurs à copier ;
   - pour une candidature par e-mail, l'agent crée un **brouillon Gmail** avec les pièces jointes.

**Candidature express** (accueil) :
1. **Trouver et préparer** : recherche (facultative), choix des meilleures offres au-dessus du score mini, CV et lettre pour chacune, lecture du formulaire, réponses rédigées pour les questions ouvertes. Les dossiers sans erreur sont validés d'office ; un dossier avec une erreur (chiffre ou outil absent de ton profil) attend ta correction.
2. **Revoir et envoyer** : chaque candidature avec son CV, sa lettre et les réponses rédigées, modifiables. Coche, puis **Envoyer les candidatures cochées**.
   - formulaire simple (ni CAPTCHA, ni compte, tout rempli) : l'agent remplit et clique sur « Envoyer », puis attend la confirmation de la plateforme. Une capture de la page est gardée dans `data/captures/` ;
   - formulaire avec CAPTCHA : une fenêtre s'ouvre pré-remplie, tu cliques ;
   - reste (compte à créer, question personnelle sans réponse) : listé dans « À finir toi-même ».
3. Réglages dans `config/application.yaml`, rubrique `candidature` : `pause_entre_envois_secondes` (45), `max_envois_par_jour` (20), `reponses_ia` (oui).

Les réponses rédigées n'utilisent que ton profil et ta lettre ; elles passent le même contrôle anti-invention que la lettre. Sans IA, les questions ouvertes reçoivent une réponse tirée de ton projet le plus proche de l'offre ou de ta lettre ; les champs courts sans réponse te sont laissés.

**Sites à compte candidat** (Workday, Taleo, SuccessFactors, iCIMS, espaces candidats d'entreprises) :
- page **Sources** > **Mes espaces candidats** > **Ouvrir le navigateur de l'agent** : connecte-toi une fois à chaque site, puis ferme la fenêtre. Les connexions sont gardées dans `data/` ;
- ensuite, « Ouvrir et pré-remplir » (ou la candidature express) arrive déjà connecté, remplit l'étape affichée, puis **chaque étape suivante** quand tu cliques sur « Suivant ». Tu relis et tu envoies ;
- si une page de connexion apparaît, connecte-toi dans la fenêtre : l'agent attend et reprend tout seul ;
- ces sites ne sont jamais envoyés automatiquement (parcours propres à ton compte) ;
- le navigateur de l'agent est séparé de ton Chrome : il n'a pas accès à ton compte Google principal. « Se connecter avec Google » peut y être refusé par Google ; utilise alors l'e-mail et le mot de passe du site.

**Sur téléphone ou en application** : l'interface s'adapte au mobile (barre d'onglets en bas). Dans Chrome ou Edge, menu > **Installer l'application** ouvre l'agent dans sa propre fenêtre, comme un logiciel.

**Commandes utiles** (dans le dossier, environnement activé) :

| Commande | Effet |
|---|---|
| `python -m stagent collecter` | recherche maintenant (`--source lever:entreprise` pour une seule) |
| `python -m stagent tester-sources` | vérifie toutes les sources sans rien enregistrer |
| `python -m stagent alertes --jours 7` | affiche ce qui est lu dans tes alertes e-mail |
| `python -m stagent noter` | recalcule toutes les notes |
| `python -m stagent resume` | envoie maintenant l'e-mail des offres pertinentes |
| `python -m stagent purger` | supprime toutes les offres et l'historique (garde profil et critères) |

---

## 7. Comment le score est calculé

| Critère | Points | Règle |
|---|---|---|
| Missions | 30 | Un intitulé ciblé dans le titre compte pour 60 % ; la part de technologies de ton domaine dans l'annonce, pour 40 %. |
| Technique | 30 | Part des technologies demandées présentes dans ton profil, pondérée par la preuve : stage ou au moins 3 projets = 1 ; 1 à 2 projets = 0,8 ; listée sur le CV seulement = 0,6 ; cours ou certification = 0,4. |
| Niveau | 10 | Niveau demandé comparé à ton année d'études (`annee_etudes_post_bac`). |
| Durée | 10 | Dans ta fourchette, sinon éliminatoire. |
| Début | 10 | Dans ta fenêtre, sinon éliminatoire. |
| Lieu | 10 | Dans tes zones, ou télétravail complet si tu l'acceptes, sinon éliminatoire. |

**Critères éliminatoires** : mauvais type de contrat, terme exclu dans le titre, entreprise exclue, langue étrangère exigée, durée, date ou lieu incompatibles. Une offre éliminée est « Incompatible », quelle que soit sa note.

**Catégories** :

| Score | Catégorie |
|---|---|
| 75 et plus | Très pertinente |
| 60 à 74 | Pertinente |
| 45 à 59 | À examiner |
| Moins de 45 | Peu pertinente |

Deux garde-fous :
- Une offre sans description reste au plus « À examiner ».
- Des missions hors de ton domaine plafonnent la note à 44.

Une information absente de l'annonce compte pour moitié et apparaît comme « non précisée ».

---

## 8. Ce que l'agent fait, et ce qu'il ne fera jamais

**Il ne fera jamais :**
- inventer une compétence, un chiffre ou une expérience ;
- présenter un projet comme une expérience en entreprise ;
- envoyer une candidature sans ton clic sur « Envoyer les candidatures cochées » (page Revoir et envoyer), ni marquer « Envoyée » sans confirmation affichée par la plateforme ;
- cocher une case de consentement sans ton accord, donné dans cette même page ;
- répondre aux questions de diversité (il choisit « je préfère ne pas répondre » quand elle est obligatoire) ;
- deviner une gratification ou une autorisation de travail : ces réponses viennent de ton profil ;
- toucher à un CAPTCHA (ces formulaires s'ouvrent pré-remplis, tu cliques) ;
- envoyer en rafale : une candidature à la fois, une pause entre deux, un plafond par jour ;
- se connecter à ta place, ni lire tes mots de passe (tu te connectes toi-même dans sa fenêtre) ;
- visiter LinkedIn, Indeed, Welcome to the Jungle ou JobTeaser : seules tes alertes e-mail sont lues ;
- envoyer tes données ailleurs que sur ton ordinateur. Les seules connexions sortantes sont les sources que tu actives, Gmail et les formulaires que tu ouvres.

**Sécurité :**
- L'interface n'écoute que sur `127.0.0.1`, et les requêtes venues d'un autre site sont refusées.
- Les clés et mots de passe restent dans `.env`, exclu de Git, et n'apparaissent jamais dans la base ni dans les journaux.
- Le texte des annonces est traité comme une donnée. Il est affiché échappé, et l'IA reçoit l'annonce comme une donnée à ne pas suivre.
- Les offres, l'historique et les documents sont dans `data/`. À chaque modification du profil ou des critères, une copie de l'ancienne version est gardée dans `data/sauvegardes/`.
- La page **Journal** permet d'exporter (JSON) ou de supprimer toutes tes données.

---

## 9. Mettre à jour, sauvegarder, désinstaller

- **Mettre à jour** : `git pull`, puis relance `lancer.bat` ou `lancer.sh`.
  - Tes fichiers `config/*.yaml`, `.env` et `data/` ne sont jamais suivis par Git : une mise à jour ne les touche pas.
  - Si le format du profil évolue, `init` le met à niveau automatiquement et garde l'ancienne version.
- **Sauvegarder** : copie `config/`, `.env` et `data/`.
- **Désinstaller** : supprime le dossier. Rien n'est installé ailleurs, à part Ollama si tu l'as ajouté.

---

## 10. Dépannage

| Problème | Solution |
|---|---|
| `python` introuvable (Windows) | Réinstalle Python en cochant « Add Python to PATH », ou utilise `py -3`. |
| « Profil introuvable » ou « ERREUR dans config/profil.yaml » | Le message donne la ligne en cause. Souvent, une ligne contenant « : » doit être mise entre apostrophes. Voir [docs/PROFIL.md](docs/PROFIL.md). |
| Une source est « introuvable » | L'entreprise a changé de plateforme. Ouvre une de ses offres et colle l'adresse dans **Sources → Ajouter**. |
| « Requête refusée » | Ouvre l'application par http://127.0.0.1:8765, pas par une autre adresse. |
| Gmail refuse la connexion | Utilise un mot de passe d'application (16 lettres, sans espaces), pas ton mot de passe habituel. |
| France Travail : erreur `invalid_client` | Renouvelle les identifiants sur francetravail.io et recopie-les entièrement dans `.env`. |
| « IA locale indisponible » | Lance Ollama et vérifie que le modèle est installé (`ollama list`). |
| Le CV dépasse une page | Raccourcis les puces dans ton profil. L'agent ne réduit jamais la taille du texte. |
| Formulaire : aucun champ trouvé | Le formulaire s'ouvre après un bouton « Postuler » : clique dessus dans la fenêtre, puis relance. |

---

## 11. Pour les développeurs

```
stagent/
  skills.py        référentiel de compétences (FR/EN) et détection dans un texte
  profile.py       profil : chargement, migration de format, preuves de compétences
  extract.py       contrat, durée, début, niveau, lieu (avec l'extrait justificatif)
  scoring.py       note sur 100, éliminatoires, catégories, explications
  sources/         ats.py (7 ATS + découverte par nom), aggregators.py, email_alerts.py, link.py (lien, JSON-LD)
  pipeline.py      collecte parallèle (réseau en threads, base en série), dédoublonnage, expiration, notation
  batch.py         préparation en lot en arrière-plan
  docgen/          CV (HTML vers PDF via un Chromium partagé, et LaTeX), lettre, vérification anti-invention
  apply/           analyse et pré-remplissage des formulaires (Playwright), brouillon Gmail
  llm.py           client Ollama (sortie JSON imposée)
  notify.py, scheduler.py, web/ (FastAPI + Jinja), cli.py
config/exemples/   configuration de départ (profil fictif)
tests/             tests automatiques, sans appel réseau (formulaires d'exemple dans tests/fixtures)
```

- Tests : `python -m pytest`. Ils tournent aussi sur GitHub Actions à chaque push.
- Stack : Python 3.11+, FastAPI, SQLite (SQLModel, WAL), APScheduler, httpx, Playwright, Jinja2.
- Performances : sources interrogées en parallèle (8 à la fois) avec une limite de débit **par site** ; un seul Chromium gardé ouvert pour tous les PDF ; notation incrémentale (seules les offres nouvelles ou modifiées sont renotées).
- Interface : sans framework, CSP stricte (`script-src 'self'`, aucun style en ligne), progression via `/etat`. Polices Bricolage Grotesque et Instrument Sans (OFL) servies en local.
- Contributions bienvenues : ouvre une *issue* ou une *pull request*.

## Licence

Code sous licence MIT (voir `LICENSE`). Les polices ont leurs propres licences : `stagent/docgen/fonts/README.md` (CV) et `stagent/web/static/fonts/` (interface, SIL OFL 1.1).
