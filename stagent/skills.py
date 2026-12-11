"""Référentiel de compétences : nom canonique, famille et variantes d'écriture.

Sert à deux choses :
- relier les technologies citées dans le profil (projets, expériences) à un nom unique ;
- repérer les technologies demandées dans une annonce.

La détection se fait par mots entiers, sans tenir compte de la casse ni des accents.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# famille -> {nom canonique: [variantes]}
TAXONOMY: dict[str, dict[str, list[str]]] = {
    "langage": {
        "Python": ["python", "python3"],
        "SQL": ["sql", "t-sql", "pl/sql", "plsql"],
        "R": [r"\bR\b(?!&)"],  # traité à part : sensible à la casse
        "Java": ["java"],
        "Scala": ["scala"],
        "C++": ["c++", "cpp"],
        "C#": ["c#", "csharp"],
        "JavaScript": ["javascript", "js", "ecmascript"],
        "TypeScript": ["typescript"],
        "PHP": ["php"],
        "Go": ["golang"],
        "Bash": ["bash", "shell", "shell scripting"],
        "HTML/CSS": ["html", "css", "html5", "css3"],
    },
    "data-science": {
        "pandas": ["pandas"],
        "NumPy": ["numpy"],
        "SciPy": ["scipy"],
        "scikit-learn": ["scikit-learn", "sklearn", "scikit learn"],
        "statsmodels": ["statsmodels"],
        "XGBoost": ["xgboost"],
        "LightGBM": ["lightgbm"],
        "CatBoost": ["catboost"],
        "Optuna": ["optuna"],
        "Jupyter": ["jupyter", "jupyterlab", "notebook", "notebooks"],
        "Statistiques": ["statistiques", "statistics", "statistical", "statistique", "econometrie", "econometrics"],
        "Séries temporelles": ["series temporelles", "time series", "prevision", "forecasting"],
        "Machine learning": ["machine learning", "apprentissage automatique", "ml"],
    },
    "ia": {
        "Deep learning": ["deep learning", "apprentissage profond", "reseaux de neurones", "neural networks"],
        "PyTorch": ["pytorch", "torch"],
        "TensorFlow": ["tensorflow", "keras"],
        "Computer vision": ["computer vision", "vision par ordinateur", "opencv", "traitement d'images", "image classification"],
        "NLP": ["nlp", "natural language processing", "traitement du langage", "text mining"],
        "LLM": ["llm", "llms", "large language model", "large language models", "gpt", "chatgpt", "llama", "llama 3"],
        "RAG": ["rag", "retrieval augmented generation", "retrieval-augmented"],
        "IA générative": ["ia generative", "generative ai", "genai", "gen ai", "modeles de diffusion", "diffusion models", "gan", "gans", "vae"],
        "Hugging Face": ["hugging face", "huggingface", "transformers"],
        "LangChain": ["langchain", "llamaindex"],
        "MLOps": ["mlops", "mlflow", "model monitoring", "deploiement de modeles"],
    },
    "data-engineering": {
        "ETL": ["etl", "elt", "pipeline de donnees", "pipelines de donnees", "data pipeline", "data pipelines", "ingestion"],
        "Spark": ["spark", "pyspark", "databricks"],
        "Airflow": ["airflow"],
        "dbt": ["dbt"],
        "Kafka": ["kafka"],
        "RabbitMQ": ["rabbitmq"],
        "Parquet": ["parquet", "pyarrow"],
        "PostgreSQL": ["postgresql", "postgres"],
        "MySQL": ["mysql", "mariadb"],
        "MongoDB": ["mongodb", "mongo"],
        "SQLite": ["sqlite"],
        "Data warehouse": ["data warehouse", "entrepot de donnees", "snowflake", "bigquery", "redshift"],
        "Qualité des données": ["qualite des donnees", "data quality", "data cleaning", "nettoyage des donnees"],
    },
    "analyse-viz": {
        "Power BI": ["power bi", "powerbi"],
        "Tableau": [r"\btableau software\b", "tableau desktop"],
        "Excel": ["excel", "vba"],
        "Matplotlib": ["matplotlib"],
        "seaborn": ["seaborn"],
        "Plotly": ["plotly", "dash"],
        "Streamlit": ["streamlit"],
        "Looker": ["looker", "looker studio", "data studio"],
        "Tableaux de bord": ["dashboard", "dashboards", "tableau de bord", "tableaux de bord", "reporting", "dataviz", "data visualization", "visualisation de donnees"],
    },
    "dev-ops": {
        "Git": ["git", "github", "gitlab"],
        "Docker": ["docker", "docker compose", "docker-compose", "conteneurisation"],
        "Kubernetes": ["kubernetes", "k8s"],
        "CI/CD": ["ci/cd", "github actions", "gitlab ci", "integration continue", "jenkins"],
        "FastAPI": ["fastapi"],
        "Flask": ["flask"],
        "Django": ["django"],
        "REST API": ["api rest", "rest api", "restful", "api", "apis"],
        "Node.js": ["node.js", "nodejs", "express.js", "expressjs"],
        "React": ["react", "react.js", "reactjs"],
        "Linux": ["linux", "unix"],
        "Tests": ["pytest", "tests unitaires", "unit tests", "unit testing"],
        "Prometheus/Grafana": ["prometheus", "grafana"],
    },
    "cloud": {
        "AWS": ["aws", "amazon web services", "s3", "sagemaker", "lambda"],
        "Azure": ["azure"],
        "GCP": ["gcp", "google cloud", "vertex ai"],
    },
}

FAMILY_LABELS = {
    "langage": "Langages",
    "data-science": "Data science et ML",
    "ia": "IA et deep learning",
    "data-engineering": "Data engineering",
    "analyse-viz": "Analyse et visualisation",
    "dev-ops": "Développement et outillage",
    "cloud": "Cloud",
}


def fold(text: str) -> str:
    """Minuscules sans accents, pour comparer des textes en français et en anglais."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return text.lower()


@dataclass(frozen=True)
class Skill:
    name: str
    family: str


_PATTERNS: list[tuple[Skill, re.Pattern[str]]] = []
for _family, _skills in TAXONOMY.items():
    for _name, _variants in _skills.items():
        if _name == "R":
            # « R » seul : on exige la majuscule, un contexte de langage, sinon trop de faux positifs.
            _PATTERNS.append((Skill(_name, _family), re.compile(r"(?<![\w&/])R(?=\s*(?:,|/|\)|et\b|and\b|ou\b|or\b|studio\b|$))")))
            continue
        alts = []
        for v in _variants:
            if v.startswith(r"\b"):
                alts.append(v)
            else:
                alts.append(r"(?<![\w+#.])" + re.escape(fold(v)) + r"(?![\w+#])")
        _PATTERNS.append((Skill(_name, _family), re.compile("|".join(alts))))

SKILL_BY_NAME: dict[str, Skill] = {s.name: s for s, _ in _PATTERNS}


def find_skills(text: str) -> list[Skill]:
    """Compétences repérées dans un texte libre, dans l'ordre du référentiel, sans doublon."""
    if not text:
        return []
    folded = fold(text)
    found: list[Skill] = []
    for skill, pat in _PATTERNS:
        target = text if skill.name == "R" else folded
        if pat.search(target):
            found.append(skill)
    return found


def canonical(name: str) -> str | None:
    """Nom canonique d'une technologie écrite librement (« sklearn » -> « scikit-learn »)."""
    hits = find_skills(name)
    return hits[0].name if hits else None
