"""Les « cerveaux » du mode conversation : Claude (Claude Code) et Ollama (local).

Chaque cerveau garde son propre historique : ce qui est dit au modèle local
n'est jamais transmis à Claude.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile

import requests

from cli_anything.rayban.core.intent import BRAINS, CLAUDE, OLLAMA

MAX_TURNS = 10  # échanges gardés en mémoire
KEEP_ALIVE = "30m"  # garder le modèle local chargé entre deux questions

SYSTEM_PROMPT = (
    "Tu es un assistant vocal dans les lunettes de l'utilisateur. Ta réponse est lue à voix "
    "haute : réponds en une à trois phrases courtes, sans markdown, sans liste, sans lien ni "
    "émoji. Le texte reçu vient d'une reconnaissance vocale : devine les mots mal transcrits, et "
    "demande de répéter si la phrase n'a pas de sens. Si tu ne sais pas, dis-le. "
    "Réponds dans la langue de l'utilisateur (langue réglée : {lang})."
)


class BrainError(RuntimeError):
    """Panne d'un cerveau. `spoken` est la phrase courte à dire dans les lunettes."""

    def __init__(self, message: str, spoken: str):
        super().__init__(message)
        self.spoken = spoken


class Brain:
    name = ""
    label = ""
    wait_phrase = "Je cherche, un instant."

    def warm(self) -> None:
        """Prépare le cerveau à l'avance (chargement du modèle). Ne lève jamais d'erreur."""

    def __init__(self, lang: str):
        self.system = SYSTEM_PROMPT.format(lang=lang)
        self.history: list[dict] = []

    def reset(self) -> None:
        self.history.clear()

    def ask(self, question: str) -> str:
        messages = [*self.history, {"role": "user", "content": question}]
        answer = self._complete(messages).strip()
        if not answer:
            raise BrainError(f"{self.label} : réponse vide", "Je n'ai pas eu de réponse.")
        self.history = [*messages, {"role": "assistant", "content": answer}][-2 * MAX_TURNS:]
        return answer

    def _complete(self, messages: list[dict]) -> str:
        raise NotImplementedError


class ClaudeBrain(Brain):
    """Claude via `claude -p` (ton abonnement Claude Code, sans clé API).

    Seul outil permis : la recherche web. Une phrase entendue au micro ne peut donc
    ni lire tes fichiers ni lancer de commande. --safe-mode coupe aussi CLAUDE.md,
    mémoire, hooks et serveurs MCP.
    """

    name, label = CLAUDE, "Claude"

    def __init__(self, lang: str, model: str = "sonnet", timeout: float = 120):
        super().__init__(lang)
        self.model, self.timeout = model, timeout

    def _complete(self, messages: list[dict]) -> str:
        exe = shutil.which("claude")
        if not exe:
            raise BrainError("Commande `claude` introuvable (installe Claude Code).",
                             "Claude n'est pas installé sur l'ordinateur.")
        who = {"user": "Utilisateur", "assistant": "Toi"}
        prompt = messages[-1]["content"]
        if len(messages) > 1:
            past = "\n".join(f"{who[m['role']]} : {m['content']}" for m in messages[:-1])
            prompt = f"Conversation jusqu'ici :\n{past}\n\nNouvelle phrase de l'utilisateur :\n{prompt}"
        cmd = [exe, "-p", "--model", self.model, "--safe-mode", "--no-session-persistence",
               "--tools", "WebSearch", "--allowedTools", "WebSearch",
               "--system-prompt", self.system, "--output-format", "json"]
        try:
            p = subprocess.run(cmd, input=prompt.encode("utf-8"), capture_output=True,
                               timeout=self.timeout, cwd=tempfile.gettempdir())
        except subprocess.TimeoutExpired as e:
            raise BrainError("Claude n'a pas répondu à temps.", "Claude met trop de temps.") from e
        except OSError as e:
            raise BrainError(f"Lancement de Claude impossible : {e}",
                             "Je n'arrive pas à lancer Claude.") from e
        try:
            data = json.loads(p.stdout.decode("utf-8"))
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        if p.returncode or data.get("is_error") or "result" not in data:
            detail = data.get("result") or p.stderr.decode("utf-8", "replace").strip()
            raise BrainError(f"Claude a échoué : {str(detail)[:300]}", "Claude a renvoyé une erreur.")
        return data["result"]


class OllamaBrain(Brain):
    """Modèle local via Ollama."""

    name, label = OLLAMA, "Ollama"
    wait_phrase = "Je réveille le modèle local, ça peut prendre une minute."

    def __init__(self, lang: str, model: str = "", url: str = "http://127.0.0.1:11434",
                 timeout: float = 300):
        super().__init__(lang)
        self.model, self.url, self.timeout = model, url.rstrip("/"), timeout

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        try:
            r = requests.request(method, self.url + path, json=body, timeout=(3, self.timeout))
        except requests.exceptions.ConnectionError as e:
            raise BrainError(f"Ollama injoignable sur {self.url} (lance l'app Ollama).",
                             "Ollama n'est pas lancé sur l'ordinateur.") from e
        except requests.exceptions.RequestException as e:
            raise BrainError(f"Ollama : {e}", "Le modèle local met trop de temps.") from e
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code >= 400:
            raise BrainError(f"Ollama : {data.get('error') or r.text[:300]}",
                             "Le modèle local a renvoyé une erreur.")
        return data

    def pick_model(self) -> str:
        """Modèle réglé, sinon le premier modèle de discussion installé."""
        if not self.model:
            names = [m["name"] for m in self._call("GET", "/api/tags").get("models", [])
                     if "embed" not in m["name"] and not m["name"].endswith("cloud")]  # cloud ≠ local
            if not names:
                raise BrainError("Aucun modèle Ollama installé (`ollama pull …`).",
                                 "Aucun modèle local n'est installé.")
            self.model = names[0]
        return self.model

    def warm(self) -> None:
        try:  # demande vide : Ollama charge seulement le modèle
            self._call("POST", "/api/generate", {"model": self.pick_model(), "keep_alive": KEEP_ALIVE})
            self.wait_phrase = Brain.wait_phrase
        except BrainError:
            pass  # la vraie question dira ce qui ne va pas

    def _complete(self, messages: list[dict]) -> str:
        data = self._call("POST", "/api/chat", {
            "model": self.pick_model(), "stream": False, "think": False, "keep_alive": KEEP_ALIVE,
            "messages": [{"role": "system", "content": self.system}, *messages]})
        self.wait_phrase = Brain.wait_phrase
        text = (data.get("message") or {}).get("content", "")
        return re.sub(r"<think>.*?</think>", "", text, flags=re.S)


def make_brains(cfg: dict) -> dict[str, Brain]:
    if cfg.get("claude_access") == "pc":
        from cli_anything.rayban.core.agent import ClaudeAgentBrain
        from cli_anything.rayban.core.config import dirs
        claude: Brain = ClaudeAgentBrain(cfg["lang"], cfg["claude_model"], dirs(cfg))
    else:
        claude = ClaudeBrain(cfg["lang"], cfg["claude_model"])
    brains = (claude, OllamaBrain(cfg["lang"], cfg["ollama_model"], cfg["ollama_url"]))
    return {b.name: b for b in brains}


__all__ = ["BRAINS", "Brain", "BrainError", "ClaudeBrain", "OllamaBrain", "make_brains"]
