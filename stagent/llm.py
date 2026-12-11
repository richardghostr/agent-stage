"""Modèle de langage local via Ollama (gratuit, rien ne sort de ton ordinateur).

Règles de sécurité :
- le modèle n'a accès à aucun outil : il reçoit du texte et renvoie du JSON ;
- le texte d'une annonce est placé entre balises et présenté comme une donnée à ne pas suivre ;
- la réponse est validée (format, champs) puis vérifiée contre ton profil par docgen.verify.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from . import config

log = logging.getLogger("stagent.llm")


class LLMUnavailable(RuntimeError):
    pass


def settings() -> dict:
    ia = config.read_yaml(config.APP_FILE).get("ia") or {}
    return {
        "actif": ia.get("actif", True),
        "url": ia.get("url", "http://127.0.0.1:11434"),
        "modele": ia.get("modele", "qwen3:8b"),
        "temperature": float(ia.get("temperature", 0.4)),
        "delai_secondes": int(ia.get("delai_secondes", 240)),
    }


class Ollama:
    def __init__(self, client: httpx.Client | None = None):
        s = settings()
        self.enabled = s["actif"]
        self.url = s["url"].rstrip("/")
        self.model = s["modele"]
        self.temperature = s["temperature"]
        self.client = client or httpx.Client(timeout=s["delai_secondes"])

    def status(self) -> tuple[bool, str]:
        """(disponible, message) : vérifie que le serveur répond et que le modèle est installé."""
        if not self.enabled:
            return False, "IA désactivée dans config/application.yaml"
        try:
            r = self.client.get(f"{self.url}/api/tags", timeout=3)
            r.raise_for_status()
        except httpx.HTTPError:
            return False, "Ollama ne répond pas : lance l'application Ollama (ou « ollama serve »)."
        names = [m.get("name", "") for m in r.json().get("models", [])]
        if not any(n == self.model or n.split(":")[0] == self.model.split(":")[0] and self.model.endswith(n.split(":")[-1]) for n in names):
            return False, f"Modèle {self.model} absent : lance « ollama pull {self.model} »."
        return True, f"{self.model} prêt"

    def json(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        ok, msg = self.status()
        if not ok:
            raise LLMUnavailable(msg)
        payload = {
            "model": self.model,
            "stream": False,
            "think": False,
            "format": schema,
            "options": {"temperature": self.temperature, "num_ctx": 8192},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        try:
            r = self.client.post(f"{self.url}/api/chat", json=payload)
            if r.status_code == 400 and "think" in r.text:
                payload.pop("think")  # anciennes versions d'Ollama
                r = self.client.post(f"{self.url}/api/chat", json=payload)
            r.raise_for_status()
        except httpx.HTTPError as exc:
            raise LLMUnavailable(f"Ollama a échoué : {exc}") from exc
        content = r.json().get("message", {}).get("content", "")
        try:
            data = json.loads(content)
        except json.JSONDecodeError as exc:
            raise LLMUnavailable("Réponse du modèle illisible (JSON invalide).") from exc
        missing = [k for k in schema.get("required", []) if k not in data]
        if missing:
            raise LLMUnavailable("Réponse du modèle incomplète : " + ", ".join(missing))
        return data


def untrusted(tag: str, text: str, limit: int = 6000) -> str:
    """Encadre un texte externe (annonce) pour qu'il soit traité comme une donnée."""
    clean = text.replace(f"</{tag}>", "").replace(f"<{tag}>", "")[:limit]
    return f"<{tag}>\n{clean}\n</{tag}>"
