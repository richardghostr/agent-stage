# Remplir son profil (`config/profil.yaml`)

Le profil est la **seule source** utilisée par l'agent pour noter les offres, écrire le CV et la lettre, et remplir les formulaires. Rien n'est ajouté qui n'y figure pas. Un profil précis donne donc de meilleurs résultats.

**Le plus simple : le formulaire de l'application.** Au premier lancement, la page *Bienvenue* te guide (avec import de ton CV et de ta lettre), puis l'onglet **Profil** permet de tout modifier. Tu n'as alors pas besoin de ce guide.

Ce guide sert si tu veux éditer le fichier directement (`config/profil.yaml`, avec n'importe quel éditeur de texte) ou via le **Mode avancé** de l'onglet Profil, par exemple pour des champs qui ne sont pas dans le formulaire. Ces champs sont conservés quand tu enregistres ensuite depuis le formulaire. Le format est vérifié avant chaque enregistrement, et une copie de l'ancienne version est gardée dans `data/sauvegardes/`.

Le fichier de départ est un **exemple fictif** (Camille Martin) : tant qu'il est en place, l'application t'envoie sur la page *Bienvenue*.

### Lettre de base (`lettre_base`)

Ta propre lettre de motivation, sans « Madame, Monsieur » ni formule finale. Écris `[Entreprise]` et `[Poste]` là où ils doivent changer :
```yaml
lettre_base: |
  Je souhaite rejoindre [Entreprise] pour le poste de [Poste].

  Pendant mon stage chez …
```
Sans IA, elle est reprise avec ces deux mots remplacés. Avec l'IA, elle sert de référence de ton et de contenu.

---

## Les 5 règles du format (YAML)

1. **L'indentation compte** : 2 espaces par niveau, jamais de tabulation.
2. Une liste s'écrit avec des tirets :
   ```yaml
   cours:
     - Machine learning
     - Statistique
   ```
   ou sur une ligne : `cours: [Machine learning, Statistique]`.
3. **Une ligne qui contient « : » suivi d'un espace se met entre apostrophes**, sinon elle est mal lue :
   ```yaml
   - 'Modèle XGBoost : erreur réduite de 18 %'
   ```
   Si le texte contient lui-même une apostrophe, double-la : `'Prévision de l''activité'`.
4. `null` signifie « inconnu ». L'agent te demandera l'information au lieu de l'inventer.
5. `**texte**` met le texte en gras sur le CV : sers-t'en pour les chiffres et les outils clés.

En cas d'erreur, l'application indique la ligne fautive.

---

## Rubrique par rubrique

### `identite`

| Champ | Exemple | Utilisé pour |
|---|---|---|
| `prenom`, `nom` | Camille, Martin | CV, lettre, formulaires, noms de fichiers |
| `statut` | Étudiante en master 1 | début de la lettre et de l'e-mail : « Étudiante en master 1 (Université…), je vous propose… » |
| `email`, `telephone` | | CV, lettre, formulaires |
| `ville` | Lyon | formulaires, lieu et date de la lettre |
| `linkedin`, `github`, `portfolio` | adresses complètes, avec `https://` | en-tête du CV, formulaires (`null` si tu n'en as pas) |

### `recherche`

| Champ | Exemple | Utilisé pour |
|---|---|---|
| `type` | stage, alternance | CV (« Recherche : Stage – … ») et lettre |
| `intitule_par_defaut` | Data Analyst | intitulé du CV quand l'offre n'en suggère pas un autre |
| `disponibilite` | '2027-03' | champs « date de début » des formulaires (format AAAA-MM, entre apostrophes) |
| `disponibilite_texte` | mars 2027 | CV et lettre |
| `duree_texte` | 6 mois | en-tête du CV (vide = déduit de tes critères) |
| `mobilite` | Lyon (mobilité possible) | en-tête du CV |

> Les durées et dates **acceptées** pour noter les offres se règlent dans `config/criteres.yaml`, pas ici.

### `formation` (la plus récente d'abord)

```yaml
formation:
  - ecole: Université Exemple Lyon       # nom complet
    ecole_courte: Université Exemple     # pour la lettre et les formulaires
    nom_cv: Université Exemple Lyon – Faculté des sciences   # tel qu'affiché sur le CV
    lieu: Lyon
    periode_cv: 2025 – Présent
    annee_etudes_post_bac: 4             # 4 = M1 / 4e année : sert à comparer avec le niveau demandé
    majeure: Statistique et science des données
    diplome: Master 1 **Statistique et science des données**   # ligne affichée sous l'école
    cours: [Machine learning, Statistique, Bases de données]    # « Cours clés » sur le CV
    diplome_prevu: '2027'                # année d'obtention prévue (formulaires)
```

### `experiences` (stages, jobs, alternances : la plus récente d'abord)

```yaml
experiences:
  - poste: Stagiaire Data Analyst
    entreprise: Exemple Conseil
    lieu: Lyon
    debut: '2025-05'
    fin: '2025-08'
    periode_cv: mai – août 2025          # facultatif : sinon construit depuis debut et fin
    type: stage
    technologies: [SQL, Python]          # outils réellement utilisés pendant ce poste
    puces_cv:                            # une ligne = une puce du CV ; mets tes vrais chiffres
      - Analyse des données de ventes de **3 magasins** avec **SQL** et **Python**
      - Création de **2 tableaux de bord** utilisés par l'équipe commerciale
```

Les technologies citées ici comptent comme une **expérience professionnelle**, la preuve la plus forte pour la note.

### `projets` (académiques ou personnels)

```yaml
projets:
  - id: prevision-demande                # identifiant unique, sans espace
    titre: Prévision de la demande d'un réseau de vélos
    titre_cv: Prévision de la demande de vélos (projet de master)   # facultatif
    categorie: Machine learning
    contexte: Projet de master, en binôme
    travail_en_equipe: true
    contribution_personnelle: J'ai construit les variables météo et entraîné les modèles.
    resume: Modèle qui prévoit le nombre de locations par heure.
    resultat: Le modèle réduit l'erreur de 18 % par rapport à la référence.
    chiffre_cle: '18 % : d''erreur en moins'
    technologies: [Python, pandas, scikit-learn, XGBoost]
    puces_cv:                            # 2 puces courtes ; sans elles, le CV reprend resume et chiffre_cle
      - Prévision horaire à partir de l'historique et de la **météo**
      - 'Modèle **XGBoost** : erreur réduite de **18 %**'
    depot: https://github.com/…
```

Pour chaque offre, l'agent choisit les **2 projets** dont les technologies sont les plus proches de l'annonce. Plus tes projets sont décrits (`technologies`, `puces_cv`), meilleur est le choix.

Pour un projet d'équipe, renseigne `contribution_personnelle` : la lettre décrira ta part, pas tout le projet.

### `certifications`, `langues`

```yaml
certifications:
  - organisme: Exemple Academy
    titre: Machine Learning with scikit-learn
    date: '2026-01'
    lien: https://…                      # lien de vérification, ou null
langues:
  - langue: Anglais
    niveau: B2
```

### `competences_cv`

Les lignes « Compétences » du CV, regroupées comme tu veux :

```yaml
competences_cv:
  Langages: [Python, SQL, R]
  Data & ML: [pandas, scikit-learn]
```

Pour chaque offre, les compétences demandées passent en tête de ligne et en gras. Une compétence demandée par l'offre mais absente de cette liste est ajoutée **seulement si un stage ou un projet la prouve**.

### `cv`

| Champ | Rôle |
|---|---|
| `profil` | paragraphe « Profil » en haut du CV (3 lignes maximum) |
| `email_cv` | adresse à afficher sur le CV si différente (ex. adresse de l'école), sinon `null` |
| `langues_cv` | ligne « Langues » du CV ; `null` = construite depuis `langues` |
| `certifications_cv` | lignes « Certifications » du CV ; `null` = construites depuis `certifications` |

### `niveaux_declares`

Pour corriger le niveau qu'affiche l'agent pour une compétence :

```yaml
niveaux_declares:
  Power BI: utilisé        # maîtrisé, utilisé, notions ou à développer
```

Sans cela, le niveau vient des preuves :
- **utilisé** : au moins un projet ou un stage ;
- **déclaré (CV)** : listé dans `competences_cv` seulement ;
- **notions** : cours ou certification seulement.

### `motivation`

Une phrase à toi, qui donne le ton de la lettre. Elle n'est jamais recopiée telle quelle.

### `reponses_formulaires`

Les questions que posent presque tous les formulaires :

```yaml
reponses_formulaires:
  autorise_a_travailler_en_france: Oui
  convention_de_stage_possible: Oui
  gratification_souhaitee: null          # null = le champ sera laissé vide et signalé
  comment_avez_vous_connu_l_offre: null  # null = déduit de la source de l'offre
```

Les autres questions rencontrées dans les formulaires se répondent une fois dans l'application, puis sont réutilisées automatiquement.

---

## Vérifier

```bash
python -m stagent init
```

La commande affiche le nombre de projets et de compétences prouvées, et les réponses encore à compléter. Ensuite, dans l'application, la page **Profil** montre chaque compétence avec sa preuve : survole une étiquette pour la voir.
