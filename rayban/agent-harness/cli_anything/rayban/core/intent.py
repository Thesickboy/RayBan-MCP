"""Comprendre à qui s'adresse une phrase : « Claude, … », « Ollama, … », « passe en local ».

La reconnaissance vocale écrit « Ollama » de plein de façons (« au lama »,
« o lama », « olama »…) : on compare un texte sans accents ni ponctuation.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

CLAUDE, OLLAMA = "claude", "ollama"
BRAINS = (CLAUDE, OLLAMA)

_GREET = r"(?:(?:dis|ok|okay|hey|he|eh|salut|bonjour|alors|et|toi|say|hi|hello)\s+)*"
_VERB = (r"(?:(?:passe|passer|bascule|change|reviens|retourne|switch|go)\s+(?:moi\s+)?"
         r"(?:sur|a|en|vers|avec|to|back to)?\s*"
         r"|(?:demande|pose la question|parle|ask|talk)\s+(?:a|avec|to)?\s*)")
_CLAUDE = r"claude(?!\s+(?:monet|francois|debussy|nougaro|chabrol|bernard)\b)"
_OLLAMA = r"(?:(?:au|o|oh|a|hola)\s+)?(?:ol+ama|al+ama|l+ama)|(?:le\s+|au\s+)?modele\s+local|(?:l\s+)?ia\s+locale|(?:the\s+)?local\s+model"

# « lama » tout seul est aussi un animal : « le lama mange » ne passe pas (il y a « le »).
_NAMED = re.compile(rf"^{_GREET}(?P<verb>{_VERB})?(?:(?P<claude>{_CLAUDE})|(?P<ollama>{_OLLAMA}))\b\s*(?P<rest>.*)$")
_LOCAL = re.compile(rf"^{_GREET}{_VERB}local\b\s*(?P<rest>.*)$")

_COMMANDS = {
    "stop": {"stop", "arrete", "arrete toi", "termine", "au revoir", "a plus tard", "bonne nuit",
             "c est tout", "merci c est tout", "fin de la conversation", "arrete la conversation",
             "coupe le micro", "ferme le micro", "eteins le micro", "bye", "goodbye", "that s all", "stop listening"},
    "reset": {"nouvelle conversation", "oublie tout", "on repart a zero", "repars a zero",
              "new conversation", "forget everything"},
    "film": {"je filme", "je vais filmer", "mode video", "mode film", "je fais une video",
             "libere les lunettes", "libere le micro", "pause micro", "je prends une video"},
    "film_done": {"j ai fini de filmer", "c est bon j ai fini", "fin de la video", "reprends le micro",
                  "reprends les lunettes", "j ai fini la video"},
    "repeat": {"repete", "repete s il te plait", "tu peux repeter", "redis", "redis le",
               "repeat", "say that again"},
}


_POLITE = re.compile(r"^(?:(?:bon|alors|euh|ok|et)\s+)+|(?:\s+(?:maintenant|stp|s il te plait|s il vous plait|merci|please))+$")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


@dataclass(frozen=True)
class Intent:
    """brain : nommé dans la phrase (sinon None). command : stop/reset/repeat/switch.
    question : phrase d'origine à envoyer au modèle (vide s'il n'y a pas de question)."""

    brain: str | None = None
    command: str | None = None
    question: str = ""


def parse(text: str) -> Intent:
    norm = normalize(text)
    if not norm:
        return Intent()
    brain, rest = None, norm
    if m := _NAMED.match(norm):
        brain = CLAUDE if m["claude"] else OLLAMA
        rest = m["rest"]
    elif m := _LOCAL.match(norm):
        brain, rest = OLLAMA, m["rest"]
    order = _POLITE.sub("", rest).strip()  # « je filme maintenant s'il te plaît »
    for command, phrases in _COMMANDS.items():
        if rest in phrases or order in phrases:
            return Intent(brain, command)
    if brain and rest in ("", "s il te plait", "stp", "please", "maintenant", "tu es la", "t es la"):
        return Intent(brain, "switch")
    # Phrase complète, nom compris : rien n'est perdu si la coupe était fausse.
    return Intent(brain, None, text.strip())
