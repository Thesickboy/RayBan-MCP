"""Mode conversation : écouter → comprendre à qui on parle → répondre dans les lunettes.

Deux états :
- éveillé : toute phrase part au cerveau actif ;
- en veille (après un silence) : seules les phrases qui commencent par un nom
  (« Claude, … » / « Ollama, … ») sont traitées, le reste est ignoré et jamais affiché.
"""

from __future__ import annotations

import base64
import re
import threading
import time
from collections.abc import Callable

from cli_anything.rayban.core import speaker, audio, intent, stt
from cli_anything.rayban.core.agent import is_yes
from cli_anything.rayban.core.brain import Brain, BrainError
from cli_anything.rayban.utils.rayban_backend import BridgeClient, BridgeError

HINTS = ["Claude", "Ollama"]
MAX_CHUNK = 1500   # caractères par appel à /say (limite du pont : 2000)
MAX_BRIDGE_FAILURES = 3


def for_speech(text: str) -> str:
    """Retire ce qui se lit mal à voix haute (markdown, liens)."""
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"^\s*(?:#+|[-*•]|>)\s+", "", text, flags=re.M)
    text = re.sub(r"[*`]|__", "", text)
    return " ".join(text.split())


def chunks(text: str, size: int = MAX_CHUNK) -> list[str]:
    """Découpe aux fins de phrases pour respecter la limite du pont."""
    out: list[str] = []
    for sentence in re.split(r"(?<=[.!?…])\s+", text):
        while len(sentence) > size:
            cut = sentence.rfind(" ", 0, size)
            cut = cut if cut > 0 else size
            out.append(sentence[:cut])
            sentence = sentence[cut:].strip()
        if out and len(out[-1]) + len(sentence) < size:
            out[-1] = f"{out[-1]} {sentence}"
        elif sentence:
            out.append(sentence)
    return out


_WAKE_RE = re.compile(r"^\W*(?:(?:ok|okay|hey|eh|dis|alors)\W+)?(?:claude|clode|claud|ollama)\b[\s,.!?:;-]*",
                      re.IGNORECASE)


_FOLD = str.maketrans("éèêëàâäôöûüùîïç", "eeeeaaaoouuuiic")
_WAKE_TOKENS = {"claude": "Claude", "clode": "Claude", "claud": "Claude", "klod": "Claude",
                "clod": "Claude", "ollama": "Ollama"}


def find_wake(text: str) -> tuple[str, str] | None:
    """(« Claude » ou « Ollama », ce qui suit) si le mot de réveil est dans la phrase."""
    words = re.findall(r"[\w'-]+|[^\w\s]", text or "")
    for i, w in enumerate(words):
        name = _WAKE_TOKENS.get(w.lower().translate(_FOLD))
        if name:
            rest = " ".join(words[i + 1:])
            rest = re.sub(r"\s+([,.!?;:])", r"\1", rest).lstrip(" ,.!?;:-")
            return name, rest.strip()
    return None


TONES = {
    "wake": (((660, 0.11), (990, 0.14)), 0.35),     # deux notes montantes : je t'écoute
    "thinking": (((990, 0.09), (740, 0.13)), 0.25),  # deux notes descendantes : compris, je réfléchis
    "pulse": (((520, 0.09), (0, 0.06), (520, 0.09)), 0.12),  # petit battement doux : je réfléchis encore
}


def cue_wav(kind: str = "wake") -> bytes:
    """Petits sons des lunettes (voir TONES)."""
    import io
    import math
    import struct
    import wave
    notes, volume = TONES[kind]
    rate, out = 16000, []
    for freq, dur in notes:
        n = int(rate * dur)
        for i in range(n):
            fade = math.sin(math.pi * i / n)
            out.append(int(volume * fade * math.sin(2 * math.pi * freq * i / rate) * 32767) if freq else 0)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(struct.pack(f"<{len(out)}h", *out))
    return buf.getvalue()


def with_wake_name(text: str, name: str) -> str:
    """Après le mot de réveil, la phrase commence toujours par le nom (« Claude, … »)."""
    rest = _WAKE_RE.sub("", text.strip(), count=1).strip()
    return f"{name}, {rest}" if rest else name


class GlassesIO:
    """Micro et haut-parleur des lunettes, via le pont."""

    def __init__(self, client: BridgeClient, lang: str, max_seconds: float = 30,
                 silence_s: float = 1.2, wait_s: float = 8, source: str = "auto",
                 sleep_mic: str = "glasses", stt_spec: str | None = "iphone", wake_timeout_s: float = 12,
                 voice_check: bool = False, voice_threshold: float = 0.45,
                 log: Callable[[str], None] | None = None):
        self.client, self.lang, self.source, self.sleep_mic = client, lang, source, sleep_mic
        self.voice_check = voice_check and speaker.available() and speaker.enrolled()
        self.voice_threshold = voice_threshold
        self.sleep_mic_wake = "glasses"  # micro de l'écoute continue hors mode film
        self.log = log or (lambda msg: None)
        self.max_seconds, self.silence_s, self.wait_s = max_seconds, silence_s, wait_s
        self.wake_timeout_s = wake_timeout_s
        self._can_wake: bool | None = None
        self._reviving: threading.Thread | None = None
        self._told_fallback = False
        self.mic_open = True
        self.filming = False
        self.on_film_timeout: Callable[[], None] = lambda: None
        try:
            self.stt_engine, self.stt_model = stt.parse(stt_spec)
        except stt.STTError:
            self.stt_engine, self.stt_model = "iphone", stt.DEFAULT_MODEL

    def warm(self) -> None:
        """Charge Whisper avant la première phrase (sinon ~10 s d'attente la première fois)."""
        if self.stt_engine == "whisper":
            try:
                stt.warm(self.stt_model)
            except stt.STTError:
                self.stt_engine = "iphone"
        if self.voice_check:
            try:
                speaker.warm()
            except Exception:  # pas de vérification plutôt que pas de conversation
                self.voice_check = False

    def can_wake(self) -> bool:
        if self._can_wake is None:
            try:
                self._can_wake = bool(self.client.status().get("can_wake"))
            except BridgeError:
                return False
            except Exception:  # client sans status (tests, ancien pont)
                self._can_wake = False
        return self._can_wake

    def listen(self, cue: bool = True) -> str:
        """`cue=False` = veille : attendre « Claude » ; sinon écouter la phrase suivante."""
        if self.can_wake():
            try:
                return self._listen_continuous(awake=cue)
            except BridgeError as e:
                if e.code != "not_found":
                    raise
                self._can_wake = False  # ancienne app : ancienne méthode
        # Pas de bip en veille : il reviendrait toutes les quelques secondes.
        # En veille avec sleep_mic=phone : micro de l'iPhone, les lunettes restent en
        # haute qualité (le micro des lunettes fait passer le Bluetooth en mode appel).
        source = "phone" if (not cue and self.sleep_mic == "phone") else self.source
        data = audio.listen_phrase(self.client, self.lang, self.max_seconds, self.silence_s,
                                   self.wait_s, source, HINTS, cue, keep_audio=self.wants_audio)
        return self._text(data)

    def _listen_continuous(self, awake: bool) -> str:
        """Micro de l'iPhone toujours ouvert (la musique n'est jamais coupée)."""
        if not awake and self.stt_engine == "whisper":
            return self._wake_on_pc()
        if awake:
            data = audio.listen_phrase(self.client, self.lang, self.max_seconds, self.silence_s,
                                       self.wait_s, "auto", HINTS, True,
                                       keep_audio=self.wants_audio)
            return self._text(data)
        data = self.client.wake(["claude", "ollama"], self.lang, HINTS, self.silence_s, 6,
                                self.max_seconds, self.wake_timeout_s, cue=True,
                                include_audio=self.wants_audio)
        if not data.get("woke"):
            return ""
        name = "Ollama" if data.get("word") == "ollama" else "Claude"
        return with_wake_name(self._text(data), name)

    def _wake_on_pc(self) -> str:
        """Veille : l'iPhone envoie de courts morceaux de son, Whisper cherche « Claude ».

        La reconnaissance de l'iPhone peut rester muette sur un micro ouvert en continu ;
        Whisper, sur le PC, reconnaît le mot de réveil bien plus sûrement. Rien ne sort du
        réseau local, et un morceau sans mot de réveil est oublié aussitôt.
        """
        data = audio.listen_phrase(self.client, self.lang, 12, 0.8, 4, "auto", HINTS, False, keep_audio=True)
        apple = (data.get("transcript") or "").strip()
        whisper = self._text(data)
        # L'iPhone entend mieux le « Claude » du début, Whisper comprend mieux la suite.
        by_whisper, by_apple = find_wake(whisper), find_wake(apple)
        if by_whisper:
            name, rest = by_whisper
        elif by_apple:
            name = by_apple[0]
            rest = whisper if whisper and whisper != apple else by_apple[1]
        else:
            return ""
        self.beep()
        if len(rest.split()) >= 2:  # « Claude, combien de farine ? » dit d'une traite
            return f"{name}, {rest}"
        follow = audio.listen_phrase(self.client, self.lang, self.max_seconds, self.silence_s,
                                     self.wait_s, "auto", HINTS, False, keep_audio=True)
        more = self._text(follow).strip()
        return f"{name}, {rest} {more}".strip(" ,") if (rest or more) else name

    def prepare_voice(self) -> str:
        """Lance la voix choisie si elle est arrêtée. "" si tout va bien, sinon la raison."""
        from cli_anything.rayban.core import config as config_core, voice, voice_server
        cfg = config_core.resolve()
        try:
            engine, url = voice.parse(cfg.get("voice", "iphone"))
            if engine == "server":
                voice_server.ensure(url, cfg.get("voice_start") or "")
            return ""
        except voice.VoiceError as e:
            return str(e)

    def _revive_voice(self) -> None:
        """La voix est tombée en pleine conversation : la relancer sans faire attendre."""
        if self._reviving and self._reviving.is_alive():
            return

        def work() -> None:
            if why := self.prepare_voice():
                self.log(f"⚠ voix pas relancée : {why}")
        self._reviving = threading.Thread(target=work, daemon=True)
        self._reviving.start()

    def close(self) -> None:
        """Fin de conversation : le micro de l'iPhone se ferme, la voix lancée par nous aussi."""
        timer = getattr(self, "_film_timer", None)
        if timer:
            timer.cancel()
        try:
            self.client.post_json("/mic/close", {}, timeout=8)
        except Exception:  # noqa: BLE001 - app injoignable : elle le ferme seule après 3 min
            pass
        if self.filming:  # sinon l'app garderait le micro de l'iPhone pour la prochaine fois
            try:
                self.client.post_json("/wake_mic", {"mic": self.sleep_mic_wake}, timeout=8)
            except Exception:  # noqa: BLE001
                pass
        from cli_anything.rayban.core import voice_server
        voice_server.stop()

    FILM_MAX_S = 15 * 60  # le micro des lunettes revient seul après ce délai

    def film(self, on: bool) -> bool:
        """Mode film : rend le micro et la caméra des lunettes à Meta (vidéos, « Hey Meta »).

        L'écoute continue passe par le micro de l'iPhone pendant ce temps ; elle revient sur
        les lunettes avec « Claude, j'ai fini de filmer » ou toute seule au bout de 15 min.
        """
        timer = getattr(self, "_film_timer", None)
        if timer:
            timer.cancel()
            self._film_timer = None
        try:
            if on:
                self.client.post_json("/glasses/release", {}, timeout=15)
            res = self.client.post_json("/wake_mic", {"mic": "phone" if on else self.sleep_mic_wake},
                                        timeout=20)
            # En arrière-plan, iOS peut refuser de rouvrir l'autre micro.
            self.mic_open = bool(res.get("wake_listening", True))
            self.filming = on
        except BridgeError:
            return False
        if on:
            self._film_timer = threading.Timer(self.FILM_MAX_S, self._film_over)
            self._film_timer.daemon = True
            self._film_timer.start()
        return True

    def _film_over(self) -> None:
        if not self.film(False) or not self.mic_open:
            self.on_film_timeout()

    def beep(self, kind: str = "wake") -> None:
        """Petit son dans les lunettes (n'arrête pas le micro)."""
        try:
            self.client.post_json("/play", {"audio_b64": base64.b64encode(cue_wav(kind)).decode()},
                                  timeout=10)
        except BridgeError:
            pass

    @property
    def wants_audio(self) -> bool:
        return self.stt_engine == "whisper" or self.voice_check

    def _text(self, data: dict) -> str:
        """Whisper sur le PC si possible (plus fiable), sinon le texte de l'iPhone.

        Avec la vérification de voix, une phrase qui n'est pas de l'utilisateur donne "".
        """
        apple = (data.get("transcript") or "").strip()
        b64 = data.get("audio_wav_b64")
        if self.voice_check and b64:
            try:
                ok, sc = speaker.is_user(base64.b64decode(b64), self.voice_threshold)
            except Exception:
                ok, sc = True, None
            if not ok:
                self.log(f"(autre voix ignorée, ressemblance {sc:.2f})")
                return ""
        if self.stt_engine == "whisper" and b64:
            try:
                text = stt.transcribe(base64.b64decode(b64), self.lang, self.stt_model, HINTS)
                if text:
                    return text
            except Exception:  # Whisper indisponible : le texte de l'iPhone suffit
                pass
        return apple

    def say(self, text: str) -> None:
        for part in chunks(for_speech(text)):
            res = audio.say(self.client, part, self.lang)
            why = res.get("voice_fallback") if isinstance(res, dict) else None
            if why:
                if not self._told_fallback:
                    self.log(f"⚠ voix générique de l'iPhone : {why}")
                self._told_fallback = True
                self._revive_voice()
            else:
                self._told_fallback = False


class KeyboardIO:
    """Pour essayer sans lunettes : on tape au lieu de parler."""

    def listen(self, cue: bool = True) -> str:
        try:
            while not (line := input("toi > ").strip()):
                pass
            return line
        except EOFError:
            return "stop"

    def say(self, text: str) -> None:
        pass  # l'événement affiché suffit


class Conversation:
    """`emit(kind, **data)` reçoit chaque événement (affichage ou JSON).

    `inbox()` renvoie les alertes à lire entre deux phrases (sessions Claude Code
    qui ont fini, messages…). Un cerveau qui a `confirm` reçoit `self.confirm` pour
    faire valider ses actions à voix haute, et `poll()` pour ses messages spontanés.
    """

    def __init__(self, io, brains: dict[str, Brain], start: str = intent.CLAUDE,
                 always_name: bool = False, emit: Callable[..., None] | None = None,
                 idle_exit: int = 0, patience_s: float = 6,
                 inbox: Callable[[], list[str]] | None = None):
        self.io, self.brains, self.current = io, brains, start
        self.always_name, self.idle_exit, self.patience_s = always_name, idle_exit, patience_s
        self.pulse_s = 4.0
        self.emit = emit or (lambda kind, **data: None)
        self.inbox = inbox
        self.awake = not always_name
        self.last_answer = ""
        self.turns = 0
        self.lock = threading.RLock()  # un seul à la fois sur le micro / haut-parleur
        if hasattr(io, "on_film_timeout"):
            io.on_film_timeout = lambda: self.say("Pour me reparler, ouvre l'application un instant.")
        for brain in brains.values():
            if hasattr(brain, "confirm"):
                brain.confirm = self.confirm

    def _speak(self, text: str) -> None:
        with self.lock:
            self.io.say(text)

    def say(self, text: str, kind: str = "info") -> None:
        self.emit(kind, text=text, brain=self.current)
        self._speak(text)

    def confirm(self, phrase: str) -> bool:
        """Demande « oui / non » à voix haute. Dans le doute : non."""
        with self.lock:
            self.emit("confirm", text=phrase, brain=self.current)
            self.io.say(f"{phrase} Tu confirmes ?")
            for _ in range(2):
                heard = self.io.listen()
                verdict = is_yes(heard)
                if verdict is not None:
                    self.emit("confirmed" if verdict else "refused", text=heard, brain=self.current)
                    self.io.say("C'est parti." if verdict else "D'accord, je ne le fais pas.")
                    return verdict
                if heard:
                    self.io.say("Réponds oui ou non.")
            self.emit("refused", text="", brain=self.current)
            self.io.say("Sans réponse claire, je ne le fais pas.")
            return False

    def deliver(self) -> None:
        """Lit ce qui est arrivé entre deux phrases : messages des sessions, alertes."""
        texts: list[str] = []
        for brain in self.brains.values():
            poll = getattr(brain, "poll", None)
            if poll:
                try:
                    texts += poll()
                except Exception:  # noqa: BLE001 - une alerte ratée ne coupe pas la conversation
                    pass
        if self.inbox:
            try:
                texts += self.inbox()
            except Exception:  # noqa: BLE001
                pass
        for text in texts:
            self.emit("message", text=text, brain=self.current)
            self._speak(text)

    def close(self) -> None:
        for brain in self.brains.values():
            close = getattr(brain, "close", None)
            if close:
                close()

    def warm(self) -> None:
        threading.Thread(target=self.brains[self.current].warm, daemon=True).start()
        if hasattr(self.io, "warm"):
            threading.Thread(target=self.io.warm, daemon=True).start()

    def ask(self, question: str) -> None:
        """Interroge le cerveau actif ; dit « Je cherche » si ça dure."""
        brain, box = self.brains[self.current], {}

        def work():
            try:
                box["answer"] = brain.ask(question)
            except BrainError as e:
                box["error"] = e
            except Exception as e:  # noqa: BLE001 - une panne ne doit pas figer la boucle
                box["error"] = BrainError(f"{type(e).__name__}: {e}", "Une erreur est survenue.")

        started = time.monotonic()
        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        tone = getattr(self.io, "beep", None)
        if tone:  # « compris, je réfléchis », puis un battement doux tant que ça dure
            tone("thinking")
        worker.join(self.patience_s)
        if worker.is_alive():
            self.say(brain.wait_phrase)
            while worker.is_alive():
                worker.join(self.pulse_s)
                if worker.is_alive() and tone:
                    tone("pulse")
        if err := box.get("error"):
            self.emit("error", text=str(err), brain=self.current)
            self._speak(err.spoken)
            return
        self.turns += 1
        self.last_answer = box["answer"]
        self.emit("answer", text=self.last_answer, brain=self.current,
                  seconds=round(time.monotonic() - started, 1))
        self._speak(self.last_answer)

    def handle(self, text: str) -> bool:
        """Traite une phrase. Renvoie False quand la conversation est finie."""
        it = intent.parse(text)
        if not self.awake and not it.brain:
            self.emit("ignored")
            return True
        self.emit("heard", text=text)
        switched = bool(it.brain) and it.brain != self.current
        if it.brain:
            self.current = it.brain
            self.awake = True
        label = self.brains[self.current].label
        if it.command == "stop":
            self.say("À bientôt.")
            return False
        if it.command == "reset":
            self.brains[self.current].reset()
            self.say("C'est oublié, on repart de zéro.")
        elif it.command in ("film", "film_done"):
            filming = it.command == "film"
            done = getattr(self.io, "film", lambda on: False)(filming)
            if not done:
                self.say("Je n'arrive pas à changer de micro.")
            elif not getattr(self.io, "mic_open", True):
                self.say(("Les lunettes sont libres, tu peux filmer. " if filming else "")
                         + "Pour me reparler, ouvre l'application un instant.")
            elif filming:
                self.say("Les lunettes sont libres, tu peux filmer. Dis « Claude, j'ai fini de filmer ».")
            else:
                self.say("Je t'écoute de nouveau par les lunettes.")
        elif it.command == "repeat":
            self.say(self.last_answer or "Je n'ai encore rien dit.", "answer")
        elif it.command == "switch":
            self.warm()
            self.say(f"{label} t'écoute.")
            return True  # la question vient juste après : rester éveillé
        elif it.question:
            if switched:
                self.emit("switch", brain=self.current)
            self.ask(it.question)
        if self.always_name:
            self.awake = False
        return True

    def run(self) -> dict:
        """Boucle jusqu'à « stop », Ctrl+C, ou `idle_exit` écoutes vides de suite."""
        try:
            return self._loop()
        finally:
            self.close()

    def _loop(self) -> dict:
        idle = failures = 0
        told = ""  # dernière raison « micro fermé / coupé » déjà annoncée
        self.emit("ready", brain=self.current, awake=self.awake)
        self.warm()
        while True:
            try:
                self.deliver()
                with self.lock:
                    text = self.io.listen(cue=self.awake)
                if text:
                    idle = 0
                    if not self.handle(text):
                        break
                else:
                    idle += 1
                    if self.awake:
                        self.awake = False
                        self.emit("sleep")
                    if self.idle_exit and idle >= self.idle_exit:
                        break
                failures = 0
                told = ""
            except BridgeError as e:
                if e.code in ("app_in_background", "mic_off"):
                    # iOS refuse le micro tant que l'app n'est pas revenue à l'écran, ou
                    # l'utilisateur l'a coupé : on attend sans insister (prévenir une fois suffit).
                    if e.code != told:
                        self.emit("error", text=e.message, brain=self.current)
                    told = e.code
                    time.sleep(5)
                    continue
                failures += 1
                told = ""
                # Coupure WiFi passagère : réessayer. Jeton faux, micro refusé… : arrêter.
                if e.code not in ("unreachable", "timeout", "busy", "internal"):
                    raise
                # Une conversation de cuisine dure longtemps : on ne lâche pas pour une
                # coupure passagère, on prévient puis on réessaie de plus en plus calmement.
                if failures <= MAX_BRIDGE_FAILURES:
                    self.emit("error", text=e.message, brain=self.current)
                time.sleep(min(2 ** failures, 20) * 0.5)
        return {"turns": self.turns, "brain": self.current}
