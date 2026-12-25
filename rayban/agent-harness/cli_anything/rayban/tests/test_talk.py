"""Mode conversation : routage vocal, boucle, cerveaux (faux pont, faux Ollama, faux Claude)."""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from cli_anything.rayban.core import brain, talk
from cli_anything.rayban.core.intent import CLAUDE, OLLAMA, parse
from cli_anything.rayban.tests import mock_bridge
from cli_anything.rayban.tests.test_full_e2e import _resolve_cli
from cli_anything.rayban.utils.rayban_backend import BridgeClient, BridgeError


# -- à qui on parle ---------------------------------------------------------

@pytest.mark.parametrize("text,who", [
    ("Claude, quelle heure est-il ?", CLAUDE),
    ("Dis Claude combien font 3 et 4", CLAUDE),
    ("demande à Claude la météo", CLAUDE),
    ("Ollama, raconte une blague", OLLAMA),
    ("au lama raconte une blague", OLLAMA),
    ("O lama raconte une blague", OLLAMA),
    ("Hé Olama raconte une blague", OLLAMA),
    ("modèle local, traduis bonjour", OLLAMA),
    ("demande au modèle local de traduire bonjour", OLLAMA),
    ("Quelle heure est-il ?", None),
    ("le lama est un animal", None),
    ("Claude Monet était peintre", None),
    ("local commercial à louer", None),
    ("j'ai parlé à Claude hier", None),
])
def test_parse_brain(text, who):
    it = parse(text)
    assert (it.brain, it.command, it.question) == (who, None, text)


@pytest.mark.parametrize("text,who,command", [
    ("Claude", CLAUDE, "switch"), ("passe sur Ollama", OLLAMA, "switch"),
    ("passe en local", OLLAMA, "switch"), ("Reviens à Claude, s'il te plaît", CLAUDE, "switch"),
    ("Stop.", None, "stop"), ("Claude, arrête-toi !", CLAUDE, "stop"),
    ("Nouvelle conversation", None, "reset"), ("Répète", None, "repeat"), ("", None, None),
])
def test_parse_commands(text, who, command):
    it = parse(text)
    assert (it.brain, it.command, it.question) == (who, command, "")


# -- texte → voix -----------------------------------------------------------

def test_for_speech_strips_markdown():
    assert talk.for_speech("# Titre\n- **gras** et [lien](http://x.y)\n`code` https://a.b/c") \
        == "Titre gras et lien code"


def test_chunks_respect_limit_and_lose_nothing():
    text = " ".join(f"Phrase numéro {i}." for i in range(300)) + " " + "mot " * 600 + "x" * 2000
    parts = talk.chunks(text, 1500)
    assert all(0 < len(p) <= 1500 for p in parts)
    assert "".join("".join(parts).split()) == "".join(text.split())


# -- boucle -----------------------------------------------------------------

class FakeBrain(brain.Brain):
    def __init__(self, name, fail=False, delay=0.0):
        super().__init__("fr-FR")
        self.name = self.label = name
        self.seen, self.fail, self.delay = [], fail, delay

    def _complete(self, messages):
        time.sleep(self.delay)
        if self.fail:
            raise brain.BrainError("panne", "Je suis en panne.")
        self.seen.append(messages[-1]["content"])
        return f"{self.name} répond {len(messages)}"


@pytest.fixture()
def converse():
    servers = []

    def go(phrases, brains=None, **kw):
        server, state, url = mock_bridge.start(token="t", phrases=list(phrases))
        servers.append(server)
        brains = brains or {n: FakeBrain(n) for n in (CLAUDE, OLLAMA)}
        events = []
        conv = talk.Conversation(talk.GlassesIO(BridgeClient(url, "t"), "fr-FR"), brains,
                                 emit=lambda k, **d: events.append((k, d)), idle_exit=2, **kw)
        return conv.run(), state, brains, events
    yield go
    for s in servers:
        s.shutdown()


def test_switch_by_voice_and_separate_histories(converse):
    res, state, brains, _ = converse(
        ["bonjour", "Ollama, mon secret", "et ensuite ?", "Claude, tu sais quoi ?", "stop", "jamais lu"])
    assert brains[CLAUDE].seen == ["bonjour", "Claude, tu sais quoi ?"]
    assert brains[OLLAMA].seen == ["Ollama, mon secret", "et ensuite ?"]
    assert not any("secret" in m["content"] for m in brains[CLAUDE].history)
    assert state.said[-1] == "À bientôt." and state.phrases == ["jamais lu"]
    assert res == {"turns": 4, "brain": CLAUDE}


def test_asleep_ignores_until_named(converse):
    _, state, brains, events = converse(["", "on parle entre nous", "Claude, tu es là ?", "salut", "stop"])
    assert brains[CLAUDE].seen == ["salut"]
    assert "on parle entre nous" not in json.dumps(events, ensure_ascii=False)
    assert state.said[0] == "claude t'écoute."


def test_always_name(converse):
    _, _, brains, _ = converse(["bonjour", "Claude, un", "deux", "Claude, stop"], always_name=True)
    assert brains[CLAUDE].seen == ["Claude, un"]


def test_brain_failure_is_spoken_and_loop_continues(converse):
    brains = {CLAUDE: FakeBrain(CLAUDE, fail=True), OLLAMA: FakeBrain(OLLAMA)}
    _, state, _, _ = converse(["bonjour", "Ollama, et toi ?", "stop"], brains)
    assert state.said[0] == "Je suis en panne." and brains[OLLAMA].seen == ["Ollama, et toi ?"]
    assert brains[CLAUDE].history == []


def test_slow_brain_says_wait(converse):
    brains = {CLAUDE: FakeBrain(CLAUDE, delay=0.3), OLLAMA: FakeBrain(OLLAMA)}
    _, state, _, _ = converse(["bonjour", "stop"], brains, patience_s=0.05)
    assert state.said[0].startswith("Je cherche") and state.said[1] == "claude répond 1"


def test_reset_and_repeat(converse):
    _, state, _, _ = converse(["un", "répète", "nouvelle conversation", "deux", "stop"])
    assert state.said[:2] == ["claude répond 1"] * 2 and state.said[3] == "claude répond 1"


def test_listen_request_keeps_no_audio(converse):
    _, state, _, _ = converse(["stop"])
    req = state.listens[0]
    assert req["until_silence"] is True and req["include_audio"] is False
    assert "Ollama" in req["hints"]


def test_wrong_token_stops_at_once():
    server, _, url = mock_bridge.start(token="t", phrases=[])
    conv = talk.Conversation(talk.GlassesIO(BridgeClient(url, "faux"), "fr-FR"), {CLAUDE: FakeBrain(CLAUDE)})
    with pytest.raises(BridgeError, match="unauthorized"):
        conv.run()
    server.shutdown()


# -- cerveaux ---------------------------------------------------------------

@pytest.fixture()
def ollama():
    calls = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def reply(self, obj):
            data = json.dumps(obj).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.reply({"models": [{"name": "nomic-embed-text"}, {"name": "gros:671b-cloud"}, {"name": "petit:1b"}]})

        def do_POST(self):
            calls.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.reply({"message": {"content": "<think>hum</think>Salut de l'éléphant"}})

    server = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", calls
    server.shutdown()


def test_ollama_brain(ollama):
    url, calls = ollama
    b = brain.OllamaBrain("fr-FR", url=url)
    assert b.ask("bonjour") == "Salut de l'éléphant"
    b.ask("encore")
    assert calls[0]["model"] == "petit:1b" and calls[0]["think"] is False
    assert [m["role"] for m in calls[1]["messages"]] == ["system", "user", "assistant", "user"]


def test_ollama_not_running():
    with pytest.raises(brain.BrainError) as e:
        brain.OllamaBrain("fr-FR", "m", "http://127.0.0.1:9").ask("bonjour")
    assert "pas lancé" in e.value.spoken


def test_claude_brain_only_gets_web_search(monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(cmd=cmd, prompt=kw["input"].decode("utf-8"))
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"result": "Été"}).encode("utf-8"), b"")
    monkeypatch.setattr(brain.shutil, "which", lambda n: "claude")
    monkeypatch.setattr(brain.subprocess, "run", fake_run)
    b = brain.ClaudeBrain("fr-FR")
    assert b.ask("--help ; rm -rf") == "Été"
    assert "--help ; rm -rf" not in seen["cmd"] and seen["prompt"] == "--help ; rm -rf"
    assert seen["cmd"][seen["cmd"].index("--tools") + 1] == "WebSearch" and "--safe-mode" in seen["cmd"]
    b.ask("suite")
    assert "Toi : Été" in seen["prompt"]


def test_claude_error_is_reported(monkeypatch):
    monkeypatch.setattr(brain.shutil, "which", lambda n: "claude")
    monkeypatch.setattr(brain.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, b"", b"not logged in"))
    with pytest.raises(brain.BrainError, match="not logged in"):
        brain.ClaudeBrain("fr-FR").ask("bonjour")


# -- CLI --------------------------------------------------------------------

def test_cli_talk_json(tmp_path, ollama):
    server, state, url = mock_bridge.start(token="t", phrases=["Ollama, bonjour", "stop"])
    env = dict(os.environ, RAYBAN_CONFIG=str(tmp_path / "c.json"), RAYBAN_BRIDGE_URL=url,
               RAYBAN_BRIDGE_TOKEN="t", RAYBAN_OLLAMA_URL=ollama[0])
    p = subprocess.run(_resolve_cli() + ["--json", "talk"], env=env, capture_output=True, timeout=60)
    server.shutdown()
    events = [json.loads(line) for line in p.stdout.decode("utf-8").splitlines()]
    assert p.returncode == 0, p.stderr
    assert events[-1] == {"event": "end", "turns": 1, "brain": "ollama"}
    assert state.said[0] == "Salut de l'éléphant"


def test_sleep_mic_phone_only_while_asleep():
    from cli_anything.rayban.core import talk as talk_core

    class Client:
        def __init__(self):
            self.sources = []

        def listen_phrase(self, max_s, silence, wait, lang, source, hints, cue=True, include_audio=False):
            self.sources.append((source, cue))
            return {"transcript": ""}

    c = Client()
    io = talk_core.GlassesIO(c, "fr-FR", sleep_mic="phone")
    io.listen(cue=True)    # réveillé : micro des lunettes (auto), avec bip
    io.listen(cue=False)   # en veille : micro de l'iPhone, sans bip
    assert c.sources == [("auto", True), ("phone", False)]
    io2 = talk_core.GlassesIO(Client(), "fr-FR")
    io2.listen(cue=False)
    assert io2.client.sources == [("auto", False)]


def test_with_wake_name():
    from cli_anything.rayban.core.talk import with_wake_name
    assert with_wake_name("Claude, aide-moi pour la pâte", "Claude") == "Claude, aide-moi pour la pâte"
    assert with_wake_name("ok clode combien de farine", "Claude") == "Claude, combien de farine"
    assert with_wake_name("combien de farine", "Claude") == "Claude, combien de farine"
    assert with_wake_name("Claude.", "Claude") == "Claude"


def test_continuous_listening_uses_wake_then_phrase(monkeypatch):
    from cli_anything.rayban.core import talk as talk_core

    class Client:
        def __init__(self):
            self.calls = []

        def status(self):
            return {"can_wake": True}

        def wake(self, words, lang, hints, silence, wait, max_s, timeout, cue=True, include_audio=True):
            self.calls.append(("wake", cue))
            return {"woke": True, "word": "claude", "transcript": "clode il faut combien d'oeufs"}

        def listen_phrase(self, max_s, silence, wait, lang, source, hints, cue=True, include_audio=False):
            self.calls.append(("listen", source, cue, include_audio))
            return {"transcript": "trois", "speech": True}

    c = Client()
    io = talk_core.GlassesIO(c, "fr-FR", stt_spec="iphone")
    assert io.listen(cue=False) == "Claude, il faut combien d'oeufs"
    assert io.listen(cue=True) == "trois"
    assert c.calls == [("wake", True), ("listen", "auto", True, False)]


def test_old_bridge_without_wake_falls_back():
    from cli_anything.rayban.core import talk as talk_core
    from cli_anything.rayban.utils.rayban_backend import BridgeError

    class Client:
        def status(self):
            return {"can_wake": True}

        def wake(self, *a, **k):
            raise BridgeError("not_found", "/v1/wake", 404)

        def listen_phrase(self, *a, **k):
            return {"transcript": "Claude bonjour"}

    io = talk_core.GlassesIO(Client(), "fr-FR", stt_spec="iphone")
    assert io.listen(cue=False) == "Claude bonjour"
    assert io._can_wake is False


def test_whisper_text_preferred(monkeypatch):
    from cli_anything.rayban.core import stt, talk as talk_core
    monkeypatch.setattr(stt, "transcribe", lambda wav, lang, model, hints: "Leonida.direct à 19h")
    io = talk_core.GlassesIO(object(), "fr-FR", stt_spec="whisper")
    assert io._text({"transcript": "léonidas point direct", "audio_wav_b64": "UklGRg=="}) == "Leonida.direct à 19h"
    monkeypatch.setattr(stt, "transcribe", lambda *a: (_ for _ in ()).throw(stt.STTError("x")))
    assert io._text({"transcript": "texte iphone", "audio_wav_b64": "UklGRg=="}) == "texte iphone"


def test_find_wake():
    from cli_anything.rayban.core.talk import find_wake
    assert find_wake("Claude, combien de farine ?") == ("Claude", "combien de farine?")
    assert find_wake("ok Claude") == ("Claude", "")
    assert find_wake("dis Ollama quelle heure") == ("Ollama", "quelle heure")
    assert find_wake("je fais une pâte à crêpes") is None


def test_wake_on_pc_uses_apple_wake_and_whisper_text(monkeypatch):
    from cli_anything.rayban.core import stt, talk as talk_core

    class Client:
        def __init__(self):
            self.played = 0

        def listen_phrase(self, *a, **k):
            return {"transcript": "Claude combien de farine", "audio_wav_b64": "UklGRg=="}

        def post_json(self, path, body, timeout=None):
            self.played += 1
            return {"played": True}

    monkeypatch.setattr(stt, "transcribe", lambda *a: "Combien de farine pour quatre ?")
    c = Client()
    io = talk_core.GlassesIO(c, "fr-FR", stt_spec="whisper")
    assert io._wake_on_pc() == "Claude, Combien de farine pour quatre ?"
    assert c.played == 1  # le bip


def test_voice_check_ignores_other_voices(monkeypatch):
    from cli_anything.rayban.core import speaker, stt, talk as talk_core
    monkeypatch.setattr(speaker, "available", lambda: True)
    monkeypatch.setattr(speaker, "enrolled", lambda: True)
    monkeypatch.setattr(stt, "transcribe", lambda *a: "Claude, quelle heure ?")
    logs = []
    io = talk_core.GlassesIO(object(), "fr-FR", stt_spec="whisper", voice_check=True, log=logs.append)
    assert io.wants_audio
    monkeypatch.setattr(speaker, "is_user", lambda wav, th: (False, 0.12))
    assert io._text({"transcript": "Claude, quelle heure ?", "audio_wav_b64": "UklGRg=="}) == ""
    assert logs and "0.12" in logs[0]
    monkeypatch.setattr(speaker, "is_user", lambda wav, th: (True, 0.71))
    assert io._text({"transcript": "x", "audio_wav_b64": "UklGRg=="}) == "Claude, quelle heure ?"


def test_voice_check_off_without_voiceprint(monkeypatch):
    from cli_anything.rayban.core import speaker, talk as talk_core
    monkeypatch.setattr(speaker, "enrolled", lambda: False)
    io = talk_core.GlassesIO(object(), "fr-FR", voice_check=True)
    assert io.voice_check is False and not io.wants_audio


def test_speaker_enroll_and_score(tmp_path, monkeypatch):
    np = pytest.importorskip("numpy")
    from cli_anything.rayban.core import speaker
    monkeypatch.setattr(speaker, "PRINT", tmp_path / "vp.npy")
    vecs = {b"a": np.array([1, 0, 0], np.float32), b"b": np.array([0.9, 0.1, 0], np.float32),
            b"tv": np.array([0, 1, 0], np.float32)}
    monkeypatch.setattr(speaker, "embed", lambda w: vecs[w] / np.linalg.norm(vecs[w]))
    assert speaker.enroll([b"a", b"b"])["phrases"] == 2
    assert speaker.is_user(b"a")[0] is True
    assert speaker.is_user(b"tv")[0] is False
    assert speaker.forget() is True and speaker.is_user(b"tv")[0] is True


def test_thinking_tones_while_brain_works():
    import time as _t
    from cli_anything.rayban.core import talk as talk_core

    class IO:
        def __init__(self):
            self.tones, self.said = [], []

        def beep(self, kind="wake"):
            self.tones.append(kind)

        def say(self, text):
            self.said.append(text)

    class Slow:
        wait_phrase = "Je cherche."

        def ask(self, q):
            _t.sleep(0.5)
            return "Réponse."

    io = IO()
    conv = talk_core.Conversation(io, {"claude": Slow()}, "claude", patience_s=0.1)
    conv.pulse_s = 0.15
    conv.ask("question")
    assert io.tones[0] == "thinking" and "pulse" in io.tones
    assert io.said[-1] == "Réponse."
    for kind in talk_core.TONES:
        assert talk_core.cue_wav(kind)[:4] == b"RIFF"


def test_film_mode_frees_glasses_and_comes_back():
    from cli_anything.rayban.core import intent, talk as talk_core
    assert intent.parse("Claude, je filme").command == "film"
    assert intent.parse("Claude, j'ai fini de filmer").command == "film_done"

    class Client:
        def __init__(self):
            self.posts = []

        def post_json(self, path, body, timeout=None):
            self.posts.append((path, body))
            return {}

    c = Client()
    io = talk_core.GlassesIO(c, "fr-FR")
    assert io.film(True)
    assert c.posts == [("/glasses/release", {}), ("/wake_mic", {"mic": "phone"})]
    assert io._film_timer is not None
    assert io.film(False)
    assert c.posts[-1] == ("/wake_mic", {"mic": "glasses"}) and io._film_timer is None
