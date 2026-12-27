"""Mode conversation : écouter → comprendre à qui on parle → répondre dans les lunettes.

Deux états :
- éveillé : toute phrase part au cerveau actif ;
- en veille (après un silence) : seules les phrases qui commencent par un nom
  (« Claude, … » / « Ollama, … ») sont traitées, le reste est ignoré et jamais affiché.
"""

from __future__ import annotations

import base64
import queue
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from difflib import SequenceMatcher

from cli_anything.rayban.core import speaker, audio, intent, stt
from cli_anything.rayban.core.guard import is_yes
from cli_anything.rayban.core.tracelog import trace
from cli_anything.rayban.core.brain import Brain, BrainError
from cli_anything.rayban.utils.rayban_backend import BridgeClient, BridgeError

HINTS = ["Claude", "Ollama"]
MAX_CHUNK = 1500   # caractères par appel à /say (limite du pont : 2000)
MAX_BRIDGE_FAILURES = 3
# Sur un mot court (« oui », « Claude »), la ressemblance baisse pour tout le monde : mesuré
# 0,43-0,47 pour la bonne voix contre 0,13 au plus pour une autre. Seuil assoupli d'autant.
SHORT_SPEECH_S, SHORT_MARGIN = 1.5, 0.15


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
_WAKE_TOKENS = {"claude": "Claude", "clode": "Claude", "claud": "Claude", "klod": "Claude", "claudes": "Claude",
                "cloude": "Claude", "klaude": "Claude", "glaude": "Claude", "clod": "Claude",
                "ollama": "Ollama", "olama": "Ollama"}
# Ce qu'on peut dire juste avant le nom sans que la phrase parle de quelqu'un d'autre.
_BEFORE_NAME = {"ok", "okay", "hey", "he", "eh", "et", "dis", "alors", "bon", "ben", "bah", "euh", "ah", "oh",
                "salut", "bonjour", "bonsoir", "coucou", "allo", "oui", "non", "merci", "toi", "dis-moi",
                "ecoute", "bien", "donc", "s'il", "s’il", "te", "plait", "stp"}
# « Quelle heure est-il Claude ? » (sans virgule), mais pas « tu connais Claude ? ».
_QUESTION_RE = re.compile(r"\W*(?:quel(?:le)?s?|combien|pourquoi|peux-tu|est-ce que tu peux)\b", re.IGNORECASE)
_SURNAMES = {"monet", "francois", "debussy", "nougaro", "chabrol", "bernard", "makelele", "puel", "lelouch"}


def find_wake(text: str) -> tuple[str, str] | None:
    """(« Claude » ou « Ollama », la demande) si la phrase s'adresse à lui.

    Nom au début d'une phrase : la demande est ce qui suit. Nom à la fin après une virgule
    (« combien de farine, Claude ? ») : ce qui précède. Nom au milieu (« mon voisin Claude
    est parti ») : on parle de quelqu'un, pas à l'assistant.
    """
    text = text or ""
    words = [(m, m.group().lower().translate(_FOLD)) for m in re.finditer(r"[\w'’-]+|[^\w\s]", text)]
    for i, (m, word) in enumerate(words):
        name = _WAKE_TOKENS.get(word.strip("-'’"))
        if not name:
            continue
        after = [w for _, w in words[i + 1:] if w[0].isalnum()]
        if name == "Claude" and after and after[0] in _SURNAMES:
            continue
        starts = True
        for _, w in reversed(words[:i]):
            if w in ".!?…":
                break
            if w[0].isalnum() and w not in _BEFORE_NAME:
                starts = False
                break
        if starts and (after or i == 0 or all(not w[0].isalnum() or w in _BEFORE_NAME for _, w in words[:i])):
            rest = text[m.end():]
        elif not after and i and (words[i - 1][1] == "," or _QUESTION_RE.match(text) and "?" in text[m.end():]):
            rest = text[:words[i - 1][0].end()]
        else:
            continue
        rest = re.sub(r"\s+([,.!?;:])", r"\1", rest)
        return name, " ".join(rest.split()).strip(" ,.;:-«»\"").lstrip("!?")
    return None


def maybe_name(text: str) -> bool:
    """« Claude » a peut-être été dit mais mal entendu (« Laude », « Cloud », nom en milieu de phrase)."""
    words = [w.translate(_FOLD) for w in re.findall(r"\w+", (text or "").lower())]
    return any(w in _WAKE_TOKENS for w in words) or any(
        len(w) >= 4 and SequenceMatcher(None, w, "claude").ratio() >= 0.7 for w in words[:3])


_UNFINISHED = {"et", "ou", "de", "du", "des", "que", "qui", "pour", "avec", "le", "la", "les", "un", "une", "a",
               "dans", "sur", "mais", "donc", "si", "comment", "est", "mon", "ma", "mes", "euh"}


def unfinished(text: str) -> bool:
    """La phrase s'arrête au milieu (hésitation) : il faut écouter la suite."""
    words = intent.normalize(text).split()
    if len(words) >= 2 and text.rstrip(' »"').endswith(("?", "!")):
        return False  # « quelle heure il est ? » est complet
    return len(words) < 2 or text.rstrip().endswith((",", "…", "...")) or words[-1] in _UNFINISHED


TONES = {
    # Le silence du début laisse le Bluetooth se réveiller : sans lui, un son court est mangé.
    "wake": (((0, 0.18), (660, 0.10), (880, 0.10), (1320, 0.20)), 0.6),  # trois notes montantes : je t'ai entendu
    "unsure": (((0, 0.18), (440, 0.12), (0, 0.05), (440, 0.12)), 0.45),  # deux notes graves : redis « Claude »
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
                 sleep_mic: str = "app", stt_spec: str | None = "iphone", wake_timeout_s: float = 12,
                 voice_check: bool = False, voice_threshold: float = 0.45,
                 log: Callable[[str], None] | None = None):
        self.client, self.lang, self.source, self.sleep_mic = client, lang, source, sleep_mic
        self.voice_wanted = voice_check  # demandée ; `voice_check` = elle marche vraiment
        self.voice_check = voice_check and speaker.available() and speaker.enrolled()
        self.voice_threshold = voice_threshold
        self.sleep_mic_wake = "phone" if sleep_mic == "phone" else "glasses"  # hors mode film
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
        if self.voice_wanted and not self.voice_check:
            self.log("⚠ ta voix ne peut pas être vérifiée : tout le monde peut parler à Claude, "
                     "mais aucune action sur le PC ne sera confirmée.")

    def can_wake(self) -> bool:
        if self._can_wake is None:
            try:
                status = self.client.status()
                self._can_wake = bool(status.get("can_wake"))
                self._choose_mic(status)
            except BridgeError:
                return False
            except Exception:  # client sans status (tests, ancien pont)
                self._can_wake = False
        return self._can_wake

    def _choose_mic(self, status: dict) -> None:
        """Micro des conversations : celui choisi dans l'app, sauf réglage explicite sur le PC."""
        current = status.get("wake_mic")
        if self.sleep_mic == "app":
            self.sleep_mic_wake = current or self.sleep_mic_wake
        elif self._can_wake and current and current != self.sleep_mic_wake:
            try:
                self.client.post_json("/wake_mic", {"mic": self.sleep_mic_wake}, timeout=20)
            except BridgeError as e:
                self.log(f"⚠ micro pas changé : {e.message}")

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
        text, status = self._hear(data)
        return with_wake_name(text, name) if status == "ok" else ""

    def _wake_on_pc(self) -> str:
        """Veille : l'iPhone envoie de courts morceaux de son, Whisper cherche « Claude ».

        La reconnaissance de l'iPhone peut rester muette sur un micro ouvert en continu ;
        Whisper, sur le PC, reconnaît le mot de réveil bien plus sûrement. Rien ne sort du
        réseau local, et un morceau sans mot de réveil est oublié aussitôt.
        """
        data = audio.listen_phrase(self.client, self.lang, 12, 0.8, 4, "auto", HINTS, False, keep_audio=True)
        apple = (data.get("transcript") or "").strip()
        whisper, status = self._hear(data, wake=True)
        if status != "ok":  # silence, ou voix de quelqu'un d'autre : le texte de l'iPhone non plus
            return ""
        # L'iPhone entend mieux le « Claude » du début, Whisper comprend mieux la suite.
        by_whisper, by_apple = find_wake(whisper), find_wake(apple)
        if by_whisper:
            name, rest = by_whisper
        elif by_apple:
            name = by_apple[0]
            rest = whisper if whisper and whisper != apple else by_apple[1]
        else:
            unsure = maybe_name(whisper) or maybe_name(apple)
            trace("reveil", nom=False, doute=unsure)
            # Seulement si c'est bien sa voix : une télé ne doit pas faire sonner les lunettes.
            if unsure and self.voice_check:
                self.beep("unsure")
            return ""
        trace("reveil", nom=True)
        self.beep()
        whole = f"{name}, {rest}"
        # « Claude, stop » ou « Claude, combien de farine ? » dit d'une traite : pas d'attente.
        cut = whisper.rstrip(' »"').endswith((",", "...", "…"))  # find_wake a retiré ces signes
        if intent.parse(whole).command not in (None, "switch") or not (cut or unfinished(rest)):
            return whole
        follow = audio.listen_phrase(self.client, self.lang, self.max_seconds, self.silence_s,
                                     self.wait_s, "auto", HINTS, False, keep_audio=True)
        more, status = self._hear(follow)
        if status == "other" and not rest:
            return ""  # quelqu'un d'autre parle : rester en veille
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
            if on and not self.filming and self.sleep_mic == "app":
                try:  # le choix a pu changer dans l'app depuis le début
                    self.sleep_mic_wake = self.client.status().get("wake_mic") or self.sleep_mic_wake
                except Exception:  # noqa: BLE001
                    pass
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
            res = self.client.post_json("/play", {"audio_b64": base64.b64encode(cue_wav(kind)).decode()},
                                        timeout=10)
            if kind != "pulse":
                trace("son", nom=kind, sortie=(res or {}).get("audio_route"))
        except BridgeError as e:
            trace("son", nom=kind, panne=e.code)

    @property
    def wants_audio(self) -> bool:
        return self.stt_engine == "whisper" or self.voice_check

    def _text(self, data: dict) -> str:
        return self._hear(data)[0]

    def _hear(self, data: dict, wake: bool = False, strict: bool = False) -> tuple[str, str]:
        """(texte, état). États : ok, silence, other (autre voix), unverified (strict seulement).

        Whisper sur le PC si possible (plus fiable), sinon le texte de l'iPhone. `strict` : une
        confirmation ; si la voix doit être vérifiée et ne peut pas l'être, c'est refusé.
        """
        started = time.monotonic()
        apple = (data.get("transcript") or "").strip()
        b64 = data.get("audio_wav_b64")
        wav = base64.b64decode(b64) if b64 else b""
        speech = stt.speech_seconds(wav) if wav else None
        if speech == 0 or (speech is None and data.get("speech") is False and not apple):
            return "", "silence"
        score = None
        if self.voice_check and wav:
            limit = self.voice_threshold
            short = speech < SHORT_SPEECH_S if speech is not None else 0 < len(apple.split()) <= 3
            if short:
                limit = max(0.2, limit - SHORT_MARGIN)
            try:
                ok, score = speaker.is_user(wav, limit)
            except Exception:  # noqa: BLE001
                ok = True
            trace("voix", score=None if score is None else round(score, 2), seuil=round(limit, 2),
                  parole_s=None if speech is None else round(speech, 1), accepte=ok, confirmation=strict)
            if not ok:
                self.log(f"(autre voix ignorée, ressemblance {score:.2f})")
                return "", "other"
        if strict and self.voice_wanted and score is None:
            return "", "unverified"
        text = apple
        if self.stt_engine == "whisper" and wav:
            try:
                text = stt.transcribe(wav, self.lang, self.stt_model, None if wake else HINTS) or apple
            except Exception as e:  # noqa: BLE001 - Whisper indisponible : le texte de l'iPhone suffit
                trace("whisper", panne=type(e).__name__)
        if text:
            trace("transcription", veille=wake, calcul_s=round(time.monotonic() - started, 2))
        return text, "ok"

    def listen_strict(self) -> tuple[str, str]:
        """Réponse à une confirmation : (texte, état), voir `_hear`."""
        data = audio.listen_phrase(self.client, self.lang, 10, self.silence_s, self.wait_s, "auto",
                                   HINTS, True, keep_audio=self.wants_audio or self.voice_wanted)
        return self._hear(data, strict=True)

    def prepare(self, text: str) -> bytes | None:
        """Fabrique une phrase pendant que la précédente est dite."""
        return audio.render(for_speech(text), self.lang)

    def say_prepared(self, text: str, wav: Future) -> None:
        try:
            data = wav.result()
        except Exception:  # noqa: BLE001 - `say` refera l'essai et dira pourquoi la voix change
            data = None
        if data:
            try:
                audio.play_wav(self.client, data)
                self._told_fallback = False
                return
            except BridgeError as e:
                if e.code not in ("not_found", "bad_request"):
                    raise
        self.say(text)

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


class SpeechStream:
    """Dit les phrases dans l'ordre d'arrivée, la suivante se fabrique pendant qu'on parle."""

    def __init__(self, conv: Conversation):
        self.conv, self.io = conv, conv.io
        self.queue: queue.Queue = queue.Queue()
        self.pool = ThreadPoolExecutor(max_workers=1) if hasattr(self.io, "prepare") else None
        self.count, self.first_at, self.error = 0, None, None
        self.closed = self.cancelled = False
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def feed(self, text: str) -> None:
        if self.closed or not for_speech(text):
            return
        self.count += 1
        self.queue.put((text, self.pool.submit(self.io.prepare, text) if self.pool else None))

    @property
    def busy(self) -> bool:
        return self.queue.unfinished_tasks > 0

    def drain(self) -> None:
        self.queue.join()

    def close(self) -> None:
        """Attend la fin des phrases ; relance la panne éventuelle (app injoignable…)."""
        self.closed = True
        self.queue.put(None)
        self.thread.join()
        if self.pool:
            self.pool.shutdown(wait=False)
        if self.error:
            raise self.error

    def cancel(self) -> None:
        """Ctrl+C : ne plus rien dire, sans attendre."""
        self.closed = self.cancelled = True
        self.queue.put(None)
        if self.pool:
            self.pool.shutdown(wait=False, cancel_futures=True)

    def _run(self) -> None:
        while True:
            item = self.queue.get()
            try:
                if item is None:
                    return
                if self.error is None and not self.cancelled:
                    text, wav = item
                    if wav is not None:
                        wav.exception()  # attendre la fabrication sans bloquer le micro
                    with self.conv.lock:
                        self.first_at = self.first_at or time.monotonic()
                        self.io.say_prepared(text, wav) if wav is not None else self.io.say(text)
            except Exception as e:  # noqa: BLE001
                self.error = e
            finally:
                self.queue.task_done()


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
                brain.show = lambda text: self.emit("detail", text=text, brain=self.current)
        self.stream: SpeechStream | None = None
        self.confirming = False

    def _speak(self, text: str) -> None:
        with self.lock:
            self.io.say(text)

    def say(self, text: str, kind: str = "info") -> None:
        self.emit(kind, text=text, brain=self.current)
        self._speak(text)

    def confirm(self, phrase: str) -> bool:
        """Demande « oui / non » à voix haute. Dans le doute : non."""
        self.confirming = True  # plus de petit battement : il couvrirait le « oui »
        try:
            if stream := self.stream:
                stream.drain()  # finir la phrase en cours avant de poser la question
            return self._confirm(phrase)
        finally:
            self.confirming = False

    def _confirm(self, phrase: str) -> bool:
        with self.lock:
            self.emit("confirm", text=phrase, brain=self.current)
            self.io.say(f"{phrase} Tu confirmes ?")
            strict = getattr(self.io, "listen_strict", None)
            for _ in range(3):
                heard, status = strict() if strict else (self.io.listen(), "ok")
                if status == "unverified":
                    self.emit("refused", text="voix impossible à vérifier", brain=self.current)
                    self.io.say("Je ne peux pas vérifier ta voix, alors je ne le fais pas.")
                    return False
                if status == "other":
                    self.io.say("Je n'ai pas reconnu ta voix. Redis : oui, je confirme.")
                    continue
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
        stream = None
        if hasattr(brain, "on_text"):  # réponse dite dès la première phrase
            stream = self.stream = SpeechStream(self)
            brain.on_text = stream.feed
        broken: Exception | None = None
        try:
            self._wait_brain(brain, work, stream)
        except BaseException:  # Ctrl+C, ou app injoignable pendant l'attente
            if stream:
                self.stream = brain.on_text = None
                stream.cancel()
            raise
        thought = time.monotonic()
        if stream:
            self.stream = brain.on_text = None
            try:
                stream.close()
            except Exception as e:  # noqa: BLE001 - garder d'abord la réponse, prévenir ensuite
                broken = e
        if err := box.get("error"):
            self.emit("error", text=str(err), brain=self.current)
            if broken:
                raise broken
            self._speak(err.spoken)
            return
        self.turns += 1
        self.last_answer = box["answer"]
        self.emit("answer", text=self.last_answer, brain=self.current, seconds=round(thought - started, 1))
        if broken:
            raise broken  # « répète » redonnera cette réponse au retour de la liaison
        first = stream.first_at if stream else None
        if not (stream and getattr(brain, "streamed", False)):
            first = first or time.monotonic()
            self._speak(self.last_answer)
        trace("reponse", cerveau=self.current, fin_reflexion_s=round(thought - started, 1),
              premiere_phrase_s=round((first or thought) - started, 1), total_s=round(time.monotonic() - started, 1))

    def _wait_brain(self, brain, work: Callable[[], None], stream: SpeechStream | None) -> None:
        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        tone = getattr(self.io, "beep", None)
        if tone:  # « compris, je réfléchis », puis un battement doux tant que ça dure
            tone("thinking")
        worker.join(self.patience_s)
        if worker.is_alive() and not (self.confirming or (stream and stream.count)):
            self.say(brain.wait_phrase)
        while worker.is_alive():
            worker.join(self.pulse_s)
            if worker.is_alive() and tone and not (self.confirming or (stream and stream.busy)):
                tone("pulse")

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
                self.say("Je t'écoute de nouveau.")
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
                        trace("micro", raison=e.code)
                        if e.code == "app_in_background":  # loin du PC, l'écran ne suffit pas
                            try:
                                self._speak("Pour me reparler, ouvre l'application un instant.")
                            except BridgeError:
                                pass
                    told = e.code
                    time.sleep(5)
                    continue
                failures += 1
                told = ""
                trace("liaison", panne=e.code, essai=failures)
                # Coupure WiFi passagère : réessayer. Jeton faux, micro refusé… : arrêter.
                if e.code not in ("unreachable", "timeout", "busy", "internal"):
                    raise
                # Une conversation de cuisine dure longtemps : on ne lâche pas pour une
                # coupure passagère, on prévient puis on réessaie de plus en plus calmement.
                if failures <= MAX_BRIDGE_FAILURES:
                    self.emit("error", text=e.message, brain=self.current)
                time.sleep(min(2 ** failures, 20) * 0.5)
        return {"turns": self.turns, "brain": self.current}
