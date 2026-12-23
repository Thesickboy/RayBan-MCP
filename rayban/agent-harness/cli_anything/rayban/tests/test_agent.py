"""Claude avec accès au PC (ClaudeAgentBrain), confirmation vocale et alertes des sessions."""

import json
import sys
import time
from pathlib import Path

import pytest

from cli_anything.rayban.core import notify
from cli_anything.rayban.core.agent import ClaudeAgentBrain, describe, is_yes
from cli_anything.rayban.core.brain import BrainError
from cli_anything.rayban.core.talk import Conversation

FAKE = [sys.executable, str(Path(__file__).with_name("fake_claude.py"))]


@pytest.fixture
def brain(tmp_path):
    b = ClaudeAgentBrain("fr-FR", dirs=[str(tmp_path)], timeout=10, command=FAKE)
    yield b
    b.close()


# -- oui / non ---------------------------------------------------------------------

@pytest.mark.parametrize("text", ["oui", "Oui !", "ouais", "d'accord", "vas-y", "OK", "oui vas-y",
                                  "je confirme", "pas de problème", "yes", "oui merci"])
def test_yes(text):
    assert is_yes(text) is True


@pytest.mark.parametrize("text", ["non", "Non merci", "annule", "surtout pas", "stop", "no"])
def test_no(text):
    assert is_yes(text) is False


@pytest.mark.parametrize("text", ["", "euh", "quelle heure est-il", "peut-être"])
def test_not_understood(text):
    assert is_yes(text) is None


def test_describe():
    assert "Dire salut" in describe("Bash", {"command": "echo salut", "description": "Dire salut"})
    assert "notes.txt" in describe("Edit", {"file_path": r"C:\x\notes.txt"})
    assert "C:\\x" not in describe("Write", {"file_path": r"C:\x\notes.txt"})
    msg = describe("SendMessage", {"to": "Jarvis", "message": "où en es-tu ?"})
    assert "Jarvis" in msg and "où en es-tu" in msg
    assert len(describe("Bash", {"command": "x" * 1000})) < 220


# -- processus continu ------------------------------------------------------------------

def test_keeps_one_process_and_history(brain):
    assert brain.ask("bonjour") == "Réponse à : bonjour (tour 1)"
    pid = brain.proc.pid
    assert brain.ask("et toi") == "Réponse à : et toi (tour 2)"
    assert brain.proc.pid == pid


def test_reset_starts_fresh(brain):
    brain.ask("bonjour")
    brain.reset()
    assert brain.ask("encore") == "Réponse à : encore (tour 1)"


def test_permission_allowed_and_denied(brain):
    asked = []
    brain.confirm = lambda phrase: asked.append(phrase) or True
    assert brain.ask("commande salut") == "C'est fait."
    assert "Dire salut" in asked[0]
    brain.confirm = lambda phrase: False
    assert brain.ask("commande encore") == "Je ne l'ai pas fait."


def test_confirm_crash_means_no(brain):
    def boom(phrase):
        raise RuntimeError("micro HS")
    brain.confirm = boom
    assert brain.ask("commande") == "Je ne l'ai pas fait."


def test_spontaneous_message_goes_to_poll(brain):
    assert brain.ask("message plus tard") == "J'attends la réponse."
    deadline = time.time() + 5
    got = []
    while not got and time.time() < deadline:
        got = brain.poll()
        time.sleep(0.05)
    assert got == ["La session Jarvis dit : tout va bien."]
    assert brain.ask("bonjour").startswith("Réponse à : bonjour")


def test_error_result(brain):
    with pytest.raises(BrainError):
        brain.ask("erreur")


def test_process_exit_is_reported_then_restarts(brain):
    with pytest.raises(BrainError) as e:
        brain.ask("quitte")
    assert "arrêté" in e.value.spoken
    assert brain.ask("bonjour") == "Réponse à : bonjour (tour 1)"


def test_missing_claude():
    b = ClaudeAgentBrain("fr-FR", command=["introuvable-xyz-123"])
    with pytest.raises(BrainError):
        b.ask("bonjour")


def test_real_command_line_is_locked_down(monkeypatch, tmp_path):
    monkeypatch.setenv("RAYBAN_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setattr("shutil.which", lambda name: "claude")
    b = ClaudeAgentBrain("fr-FR", dirs=[str(tmp_path), str(tmp_path)])
    cmd = b._cmd()
    joined = " ".join(cmd)
    assert cmd[cmd.index("--setting-sources") + 1] == ""
    assert "--strict-mcp-config" in cmd and "--permission-prompt-tool" in cmd
    free = cmd[cmd.index("--allowedTools") + 1].split(",")
    assert "Bash" not in free and "Write" not in free and "Edit" not in free and "SendMessage" not in free
    assert "mcp__rayban__glasses_look" in free
    assert "mcp__rayban__glasses_listen" in cmd[cmd.index("--disallowedTools") + 1]
    assert "--add-dir" in joined
    mcp = json.loads(Path(cmd[cmd.index("--mcp-config") + 1]).read_text(encoding="utf-8"))
    assert mcp["mcpServers"]["rayban"]["args"] == ["-m", "cli_anything.rayban.mcp_server"]


# -- conversation : confirmation vocale et livraison des messages -----------------------

class ScriptIO:
    def __init__(self, heard):
        self.heard, self.said = list(heard), []

    def listen(self, cue=True):
        return self.heard.pop(0) if self.heard else "stop"

    def say(self, text):
        self.said.append(text)


def test_voice_confirmation_flow(brain):
    io = ScriptIO(["Claude, commande salut", "euh", "oui", "stop"])
    conv = Conversation(io, {"claude": brain}, patience_s=30)
    conv.run()
    said = " | ".join(io.said)
    assert "Dire salut" in said and "Tu confirmes ?" in said
    assert "Réponds oui ou non." in said and "C'est parti." in said
    assert "C'est fait." in said
    assert brain.proc is None  # fermé à la fin


def test_voice_refusal(brain):
    io = ScriptIO(["Claude, commande salut", "non", "stop"])
    Conversation(io, {"claude": brain}, patience_s=30).run()
    assert "Je ne l'ai pas fait." in io.said


def test_inbox_messages_are_spoken(brain):
    box = [["La session Jarvis a fini."]]
    io = ScriptIO(["stop"])
    Conversation(io, {"claude": brain}, inbox=lambda: box.pop() if box else []).run()
    assert io.said[0] == "La session Jarvis a fini."


# -- alertes des sessions (hooks) -----------------------------------------------------------

@pytest.fixture
def cfgdir(monkeypatch, tmp_path):
    monkeypatch.setenv("RAYBAN_CONFIG", str(tmp_path / "config.json"))
    return tmp_path


def hook(event, sid="s1", cwd=r"C:\Users\x\Documents\Jarvis", **extra):
    return {"hook_event_name": event, "session_id": sid, "cwd": cwd, **extra}


def test_stop_announced_only_after_long_work(cfgdir):
    assert notify.from_hook(hook("UserPromptSubmit"), 60, now=1000) is None
    assert notify.from_hook(hook("Stop"), 60, now=1010) is None  # 10 s : réponse courte
    notify.from_hook(hook("UserPromptSubmit"), 60, now=2000)
    assert notify.from_hook(hook("Stop"), 60, now=2100) == "La session Jarvis a fini."
    assert notify.from_hook(hook("Stop"), 60, now=2200) is None  # pas de nouvelle demande


def test_notification_and_dedup(cfgdir):
    assert notify.from_hook(hook("Notification", message="Claude needs your permission to use Bash"),
                            now=100) == "La session Jarvis attend ta réponse."
    assert notify.from_hook(hook("Notification", message="again"), now=110) is None  # doublon
    assert notify.from_hook(hook("Notification", notification_type="idle_prompt"), now=500) is None
    assert notify.from_hook(hook("Notification", sid="s2", cwd="/home/x/bin"), now=111) \
        == "La session bin attend ta réponse."


def test_inbox_roundtrip(cfgdir):
    notify.push("un")
    notify.push("un")
    notify.push("deux")
    assert notify.take() == ["un", "deux"]
    assert notify.take() == []


def test_talk_session_lock(cfgdir):
    assert not notify.talk_running()
    with notify.talk_session():
        assert notify.talk_running()
        assert notify.deliver("coucou") == "inbox"
    assert not notify.talk_running()
    assert notify.take() == ["coucou"]


def test_install_keeps_other_hooks(tmp_path):
    settings = tmp_path / "settings.json"
    other = {"hooks": [{"type": "command", "command": "echo autre"}]}
    settings.write_text(json.dumps({"model": "sonnet", "hooks": {"Stop": [other]}}), encoding="utf-8")
    notify.install(settings)
    notify.install(settings)  # deux fois : pas de doublon
    data = json.loads(settings.read_text(encoding="utf-8"))
    assert data["model"] == "sonnet"
    assert data["hooks"]["Stop"][0] == other and len(data["hooks"]["Stop"]) == 2
    assert all(len(data["hooks"][e]) >= 1 for e in notify.EVENTS)
    assert notify.uninstall(settings)["removed"] == 3
    data = json.loads(settings.read_text(encoding="utf-8"))
    assert data["hooks"] == {"Stop": [other]}


# -- audio d'arrière-plan signalé par le pont -----------------------------------------------

class StatusClient:
    def __init__(self, extra):
        self.extra = extra

    def ping(self):
        return {"app": "rayban-bridge", "protocol": 1}

    def status(self):
        return {"registration": "registered", "device": {"connected": True},
                "camera_available": True, **self.extra}


def test_background_audio_problem():
    from cli_anything.rayban.core import device
    assert device.status(StatusClient({}))["problems"] == []  # ancien pont
    assert device.status(StatusClient({"background_audio": True}))["problems"] == []
    probs = device.status(StatusClient({"background_audio": False}))["problems"]
    assert len(probs) == 1 and "arrière-plan" in probs[0]


def test_label_uses_session_title(cfgdir, tmp_path):
    t = tmp_path / "s.jsonl"
    lines = [{"type": "ai-title", "aiTitle": "Titre auto"},
             {"type": "user", "message": "x" * 100},
             {"type": "custom-title", "customTitle": "Mon \"projet\" é"},
             {"type": "agent-name", "agentName": "Jarvis assistant vocal et gestion intelligente des tâches"}]
    t.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines), encoding="utf-8")
    p = {"cwd": r"C:\Users\x\.local\bin", "transcript_path": str(t)}
    assert notify.session_label(p) == "Jarvis assistant vocal et gestion intelligente…"
    t.write_text(json.dumps(lines[2], ensure_ascii=False), encoding="utf-8")
    assert notify.session_label(p) == 'Mon "projet" é'
    t.write_text('{"type":"user"}', encoding="utf-8")
    assert notify.session_label(p) == "bin"
    assert notify.session_label({"cwd": "/x/bin", "transcript_path": str(tmp_path / "absent")}) == "bin"


def test_title_found_before_tail(tmp_path):
    t = tmp_path / "big.jsonl"
    t.write_text(json.dumps({"agentName": "Vieux nom"}) + "\n" + "x" * 5000, encoding="utf-8")
    assert notify.transcript_title(t, tail_bytes=1000) == "Vieux nom"
