"""Tests E2E : la CLI installée et le serveur MCP, en sous-processus.

Par défaut contre le faux pont (mock_bridge). Avec un vrai iPhone :
    set RAYBAN_E2E_REAL=1 & set RAYBAN_BRIDGE_URL=http://<ip>:8790 & set RAYBAN_BRIDGE_TOKEN=<jeton>
les tests `real_*` tournent contre les vraies lunettes (photo, écoute, parole).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import anyio
import pytest

from cli_anything.rayban.core import media
from cli_anything.rayban.tests import mock_bridge

REAL = os.environ.get("RAYBAN_E2E_REAL") == "1"


def _resolve_cli(name: str = "cli-anything-rayban") -> list[str]:
    """Commande installée si présente, sinon module Python (même code)."""
    exe = shutil.which(name, path=str(Path(sys.executable).parent) + os.pathsep
                       + os.environ.get("PATH", ""))
    if exe:
        return [exe]
    module = {"cli-anything-rayban": "cli_anything.rayban",
              "cli-anything-rayban-mcp": "cli_anything.rayban.mcp_server"}[name]
    return [sys.executable, "-m", module]


@pytest.fixture()
def env(tmp_path):
    server, state, url = mock_bridge.start(token="e2e")
    e = dict(os.environ, RAYBAN_CONFIG=str(tmp_path / "config.json"),
             RAYBAN_BRIDGE_URL=url, RAYBAN_BRIDGE_TOKEN="e2e",
             RAYBAN_CAPTURES_DIR=str(tmp_path / "caps"))
    yield e, state, tmp_path
    server.shutdown()


def cli(env, *args, check=True):
    p = subprocess.run(_resolve_cli() + ["--json", *args], env=env, capture_output=True,
                       timeout=60)
    out = p.stdout.decode("utf-8")
    if check:
        assert p.returncode == 0, (out, p.stderr.decode("utf-8", "replace"))
    return p.returncode, json.loads(out) if out.strip() else None


# -- CLI --------------------------------------------------------------------

def test_cli_status(env):
    e, _, _ = env
    _, st = cli(e, "status")
    assert st["app"] == "rayban-bridge" and st["ready"]["camera"] is True


def test_cli_photo_produces_real_jpeg(env):
    e, _, tmp = env
    out = tmp / "look.jpg"
    _, res = cli(e, "camera", "photo", "-o", str(out))
    data = out.read_bytes()
    assert data.startswith(media.JPEG_MAGIC)
    assert media.jpeg_size(data) == (res["width"], res["height"])
    print(f"\n  artefact : {out} ({len(data)} octets)")


def test_cli_stream_snapshot_cycle(env):
    e, _, _ = env
    code, err = cli(e, "camera", "snapshot", check=False)
    assert code == 2 and err["error"]["code"] == "no_frame"
    cli(e, "camera", "stream", "start", "--resolution", "high", "--fps", "24")
    _, snap = cli(e, "camera", "snapshot")
    assert (snap["width"], snap["height"]) == (720, 1280)
    _, stopped = cli(e, "camera", "stream", "stop")
    assert stopped["stream"]["state"] == "stopped"


def test_cli_listen_and_say(env):
    e, state, _ = env
    _, res = cli(e, "audio", "listen", "-s", "3")
    assert res["transcript"] == mock_bridge.MOCK_TRANSCRIPT
    assert Path(res["path"]).read_bytes()[:4] == b"RIFF" and res["wav"]["duration_s"] == 3.0
    _, said = cli(e, "audio", "say", "Il", "fait", "beau")
    assert said["spoken"] and state.said == ["Il fait beau"]


def test_cli_accents_utf8(env):
    e, state, _ = env
    cli(e, "audio", "say", "Ça marche, éè à")
    assert state.said == ["Ça marche, éè à"]


def test_cli_config_set_and_test(env, tmp_path):
    e, _, _ = env
    url, token = e.pop("RAYBAN_BRIDGE_URL"), e.pop("RAYBAN_BRIDGE_TOKEN")
    code, err = cli(e, "config", "test", check=False)
    assert code == 2 and err["error"]["code"] == "not_configured"
    _, shown = cli(e, "config", "set", "--url", url, "--token", token)
    assert shown["source"]["url"] == "fichier" and token not in json.dumps(shown)
    _, ok = cli(e, "config", "test")
    assert ok["ok"] is True


def test_cli_wrong_token(env):
    e, _, _ = env
    e["RAYBAN_BRIDGE_TOKEN"] = "faux"
    code, err = cli(e, "status", check=False)
    assert code == 2 and err["error"]["code"] == "unauthorized"


# -- MCP --------------------------------------------------------------------

def _mcp_session(env, scenario):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    cmd = _resolve_cli("cli-anything-rayban-mcp")
    params = StdioServerParameters(command=cmd[0], args=cmd[1:], env=env)

    async def go():
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                return await scenario(s)
    return anyio.run(go)


def test_mcp_lists_tools(env):
    e, _, _ = env

    async def scenario(s):
        return sorted(t.name for t in (await s.list_tools()).tools)
    assert _mcp_session(e, scenario) == ["glasses_listen", "glasses_look", "glasses_say",
                                         "glasses_snapshot", "glasses_status",
                                         "glasses_stream", "pc_find_projects", "pc_new_session"]


def test_mcp_look_returns_image(env):
    e, _, _ = env

    async def scenario(s):
        return await s.call_tool("glasses_look", {})
    res = _mcp_session(e, scenario)
    assert not res.is_error
    kinds = [c.type for c in res.content]
    assert kinds == ["image", "text"]
    img = res.content[0]
    assert img.mime_type == "image/jpeg"
    import base64
    assert base64.b64decode(img.data).startswith(media.JPEG_MAGIC)


def test_mcp_listen_say_stream(env):
    e, state, _ = env

    async def scenario(s):
        a = await s.call_tool("glasses_listen", {"seconds": 2})
        b = await s.call_tool("glasses_say", {"text": "Salut"})
        c = await s.call_tool("glasses_stream", {"action": "start", "fps": 7})
        d = await s.call_tool("glasses_snapshot", {})
        return a, b, c, d
    a, b, c, d = _mcp_session(e, scenario)
    assert mock_bridge.MOCK_TRANSCRIPT in a.content[0].text
    assert not b.is_error and state.said == ["Salut"]
    assert json.loads(c.content[0].text)["stream"]["state"] == "streaming"
    assert d.content[0].type == "image"


def test_mcp_error_is_tool_error(env):
    e, state, _ = env
    state.camera_available = False

    async def scenario(s):
        return await s.call_tool("glasses_look", {})
    res = _mcp_session(e, scenario)
    assert res.is_error and "camera_unavailable" in res.content[0].text


# -- vraies lunettes (optionnel) ---------------------------------------------

real = pytest.mark.skipif(not REAL, reason="RAYBAN_E2E_REAL=1 requis (vrai iPhone + lunettes)")


@real
def test_real_status():
    p = subprocess.run(_resolve_cli() + ["--json", "status"], capture_output=True, timeout=30)
    st = json.loads(p.stdout)
    print("\n", json.dumps(st, indent=2, ensure_ascii=False))
    assert st["app"] == "rayban-bridge"


@real
def test_real_photo(tmp_path):
    out = tmp_path / "real.jpg"
    p = subprocess.run(_resolve_cli() + ["--json", "camera", "photo", "-o", str(out)],
                       capture_output=True, timeout=90)
    assert p.returncode == 0, p.stdout
    assert media.jpeg_size(out.read_bytes())[0] > 0
    print(f"\n  artefact : {out}")


@real
def test_real_say_and_listen():
    p = subprocess.run(_resolve_cli() + ["--json", "audio", "say", "Test du pont réussi"],
                       capture_output=True, timeout=60)
    assert p.returncode == 0, p.stdout
    p = subprocess.run(_resolve_cli() + ["--json", "audio", "listen", "-s", "4"],
                       capture_output=True, timeout=90)
    assert p.returncode == 0, p.stdout
    print("\n", p.stdout.decode("utf-8"))
