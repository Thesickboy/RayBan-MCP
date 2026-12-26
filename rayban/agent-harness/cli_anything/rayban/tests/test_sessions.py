"""Ouverture de sessions Claude Code depuis la voix (sans lancer de vraie fenêtre)."""

import base64
import json
import sys
from pathlib import Path

import pytest

from cli_anything.rayban.core import agent, sessions


@pytest.fixture()
def tree(tmp_path):
    for d in ("Documents/Jarvis", "Documents/Pokz", "Documents/Pokz-sauvegardes",
              "Documents/node_modules/jarvis", "Projets/RayBan-MCP", ".cache/jarvis"):
        (tmp_path / d).mkdir(parents=True)
    return tmp_path


def test_find_projects(tree):
    assert sessions.find_projects("jarvis", [tree])[0].path == tree / "Documents" / "Jarvis"
    assert sessions.find_projects("le projet Pokz", [tree])[0].path.name == "Pokz"
    assert sessions.find_projects("ray ban mcp", [tree])[0].path.name == "RayBan-MCP"
    names = [p.path.name for p in sessions.find_projects("jarvis", [tree])]
    assert names == ["Jarvis"]  # node_modules et dossiers cachés ignorés
    assert sessions.find_projects("inexistant", [tree]) == []


def test_resolve_folder(tree):
    assert sessions.resolve_folder(str(tree / "Projets"), [tree]) == tree / "Projets"
    with pytest.raises(sessions.SessionError):
        sessions.resolve_folder("rien du tout", [tree])


def test_is_trusted(tmp_path):
    state = tmp_path / "claude.json"
    folder = tmp_path / "Jarvis"
    folder.mkdir()
    assert sessions.is_trusted(folder, state) is None
    state.write_text(json.dumps({"projects": {str(folder).replace("\\", "/"):
                                              {"hasTrustDialogAccepted": True}}}), encoding="utf-8")
    assert sessions.is_trusted(folder, state) is True
    state.write_text(json.dumps({"projects": {}}), encoding="utf-8")
    assert sessions.is_trusted(folder, state) is False


def test_untrusted_folder_refused(tree, tmp_path, monkeypatch):
    state = tmp_path / "state.json"
    state.write_text('{"projects": {}}', encoding="utf-8")
    monkeypatch.setenv("RAYBAN_CLAUDE_STATE", str(state))
    monkeypatch.setattr(sessions.shutil, "which", lambda name: "claude")
    with pytest.raises(sessions.SessionError, match="Trust this"):
        sessions.create_session("jarvis", "fais x", [tree])


def test_create_session_launches(tree, tmp_path, monkeypatch):
    target = tree / "Documents" / "Jarvis"
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"projects": {str(target).replace("\\", "/"):
                                              {"hasTrustDialogAccepted": True}}}), encoding="utf-8")
    monkeypatch.setenv("RAYBAN_CLAUDE_STATE", str(state))
    monkeypatch.setattr(sessions.shutil, "which", lambda name: "claude")
    seen = {}

    class FakePopen:
        pid = 42

        def __init__(self, cmd, **kw):
            seen["cmd"], seen["kw"] = cmd, kw

    monkeypatch.setattr(sessions.subprocess, "Popen", FakePopen)
    res = sessions.create_session("jarvis", "corrige le bouton", [tree], name="Bouton",
                                  report_back=True)
    assert res == {"name": "Bouton", "folder": str(target), "pid": 42, "allow_edits": False}
    if sys.platform == "win32":
        script = base64.b64decode(seen["cmd"][-1]).decode("utf-16-le")
        texts = _texts(script)
        assert texts[-3:-1] == ["--name", "Bouton"] and "corrige le bouton" in texts[-1]
        assert "Lunettes" in texts[-1] and "stdin" not in seen["kw"]
    with pytest.raises(sessions.SessionError, match="hors des dossiers"):
        sessions.create_session(str(tmp_path.parent), "x", [tree / "Documents"])


def _texts(script):
    """Les textes cachés en base64 dans le script PowerShell."""
    import re
    return [base64.b64decode(x).decode() for x in re.findall(r"FromBase64String\('([^']*)'\)", script)]


@pytest.mark.skipif(sys.platform != "win32", reason="lanceur PowerShell propre à Windows")
def test_quotes_are_safe():
    cmd = sessions.launch_command(Path("C:/x"), "l'idée « test » ; & | %PATH%", "Nom", "claude")
    script = base64.b64decode(cmd[-1]).decode("utf-16-le")
    assert _texts(script)[-1] == "l'idée « test » ; & | %PATH%"
    assert "PATH" not in script


def test_voice_confirmation_phrase():
    phrase = agent.describe("mcp__rayban__pc_new_session",
                            {"folder": r"C:\Users\x\Documents\Jarvis", "prompt": "corrige le bouton"})
    assert "Jarvis" in phrase and "corrige le bouton" in phrase
    assert "mcp__rayban__pc_find_projects" in agent.FREE_TOOLS
    assert "mcp__rayban__pc_new_session" not in agent.FREE_TOOLS
