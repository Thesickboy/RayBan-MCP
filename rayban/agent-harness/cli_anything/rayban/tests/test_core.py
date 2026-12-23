"""Tests unitaires : médias, configuration, client du pont (contre le faux pont)."""

from __future__ import annotations

import base64

import pytest

from cli_anything.rayban.core import audio, camera, config, device, media
from cli_anything.rayban.tests import mock_bridge
from cli_anything.rayban.utils.rayban_backend import BridgeClient, BridgeError


@pytest.fixture()
def bridge(tmp_path, monkeypatch):
    monkeypatch.setenv("RAYBAN_CONFIG", str(tmp_path / "config.json"))
    for var in ("RAYBAN_BRIDGE_URL", "RAYBAN_BRIDGE_TOKEN", "RAYBAN_CAPTURES_DIR"):
        monkeypatch.delenv(var, raising=False)
    server, state, url = mock_bridge.start(token="s3cret")
    yield BridgeClient(url, "s3cret"), state, tmp_path
    server.shutdown()


# -- médias ---------------------------------------------------------------

def test_jpeg_size_reads_sof():
    data = mock_bridge.make_jpeg(504, 896, "t")
    assert media.jpeg_size(data) == (504, 896)


def test_jpeg_size_rejects_non_jpeg():
    with pytest.raises(ValueError, match="JPEG"):
        media.jpeg_size(b"\x89PNG\r\n\x1a\n" + b"0" * 20)


def test_wav_info():
    info = media.wav_info(mock_bridge.make_wav(1.5))
    assert info == {"sample_rate": 16000, "channels": 1, "sample_width": 2, "duration_s": 1.5}


def test_wav_info_rejects_garbage():
    with pytest.raises(ValueError, match="WAV"):
        media.wav_info(b"not a wav file at all")


# -- configuration --------------------------------------------------------

def test_config_precedence(tmp_path, monkeypatch):
    monkeypatch.setenv("RAYBAN_CONFIG", str(tmp_path / "c.json"))
    monkeypatch.delenv("RAYBAN_BRIDGE_URL", raising=False)
    config.save({"url": "http://file:8790", "token": "filetok"})
    assert config.resolve()["url"] == "http://file:8790"
    monkeypatch.setenv("RAYBAN_BRIDGE_URL", "http://env:8790")
    assert config.resolve()["url"] == "http://env:8790"
    cfg = config.resolve({"url": "http://opt:8790"})
    assert cfg["url"] == "http://opt:8790" and cfg["_source"]["url"] == "option"
    assert cfg["token"] == "filetok"


def test_config_rejects_unknown_key(tmp_path, monkeypatch):
    monkeypatch.setenv("RAYBAN_CONFIG", str(tmp_path / "c.json"))
    with pytest.raises(ValueError):
        config.save({"nope": 1})


def test_config_masks_token(tmp_path, monkeypatch):
    monkeypatch.setenv("RAYBAN_CONFIG", str(tmp_path / "c.json"))
    config.save({"token": "abcdefghijkl"})
    assert config.masked(config.resolve())["token"] == "abc…kl"


# -- client ---------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("192.168.1.20", "http://192.168.1.20:8790/v1"),
    ("192.168.1.20:9000", "http://192.168.1.20:9000/v1"),
    ("http://10.0.0.5:8790/", "http://10.0.0.5:8790/v1"),
])
def test_url_normalisation(raw, expected):
    assert BridgeClient(raw).base == expected


def test_missing_url_is_explicit():
    with pytest.raises(BridgeError) as e:
        BridgeClient("")
    assert e.value.code == "not_configured"


def test_unreachable_is_explicit():
    with pytest.raises(BridgeError) as e:
        BridgeClient("http://127.0.0.1:1", timeout=2).ping()
    assert e.value.code == "unreachable" and "Tailscale" in e.value.message


def test_several_addresses_pick_the_one_that_answers(bridge):
    client, _, _ = bridge
    url = client.base[:-3]  # sans « /v1 »
    multi = BridgeClient(f"http://127.0.0.1:1; {url}", "s3cret", timeout=5)
    assert multi.ping()["app"] == "rayban-bridge"
    assert multi.base == url + "/v1"
    with pytest.raises(BridgeError) as e:
        BridgeClient("127.0.0.1:1;127.0.0.1:2", timeout=2).ping()
    assert e.value.code == "unreachable" and "127.0.0.1:2" in e.value.message


def test_bad_token_rejected(bridge):
    client, _, _ = bridge
    bad = BridgeClient(client.base[:-3], "wrong")
    bad.ping()  # ping est public
    with pytest.raises(BridgeError) as e:
        bad.status()
    assert e.value.code == "unauthorized" and e.value.http_status == 401


# -- opérations contre le faux pont ----------------------------------------

def test_status_ready(bridge):
    client, _, _ = bridge
    st = device.status(client)
    assert st["ready"]["camera"] is True and st["problems"] == []


def test_status_reports_problems(bridge):
    client, state, _ = bridge
    state.connected = False
    st = device.status(client)
    assert st["ready"]["camera"] is False
    assert any("lunettes" in p for p in st["problems"])


def test_photo_saved_and_valid(bridge):
    client, state, tmp = bridge
    res = camera.photo(client, str(tmp / "caps"))
    assert res["format"] == "jpeg" and (res["width"], res["height"]) == (1440, 2560)
    data = open(res["path"], "rb").read()
    assert data.startswith(media.JPEG_MAGIC) and len(data) == res["bytes"]
    assert state.photos == 1


def test_snapshot_requires_stream(bridge):
    client, _, tmp = bridge
    with pytest.raises(BridgeError) as e:
        camera.snapshot(client, str(tmp))
    assert e.value.code == "no_frame"
    camera.stream_start(client, "low", 7)
    res = camera.snapshot(client, str(tmp))
    assert (res["width"], res["height"]) == (360, 640) and res["frame_age_ms"] == 40
    assert camera.stream_stop(client)["stream"]["state"] == "stopped"


def test_stream_validates_locally(bridge):
    client, _, _ = bridge
    with pytest.raises(BridgeError, match="fps"):
        camera.stream_start(client, "medium", 60)


def test_camera_unavailable_free_apple_id(bridge):
    client, state, tmp = bridge
    state.camera_available = False
    with pytest.raises(BridgeError) as e:
        camera.photo(client, str(tmp))
    assert e.value.code == "camera_unavailable"
    # l'audio Bluetooth doit continuer de marcher
    res = audio.listen(client, 2, "fr-FR", str(tmp))
    assert res["source"] == "bluetooth"


def test_listen_transcript_and_wav(bridge):
    client, _, tmp = bridge
    res = audio.listen(client, 2, "fr-FR", str(tmp / "caps"))
    assert res["transcript"] == mock_bridge.MOCK_TRANSCRIPT
    assert res["wav"]["duration_s"] == 2.0
    assert "audio_wav_b64" not in res
    assert open(res["path"], "rb").read(4) == b"RIFF"


def test_listen_falls_back_to_phone_mic(bridge):
    client, state, tmp = bridge
    state.connected = False
    assert audio.listen(client, 1, "fr-FR", str(tmp), save_wav=False)["source"] == "phone"
    with pytest.raises(BridgeError) as e:
        audio.listen(client, 1, "fr-FR", str(tmp), source="glasses")
    assert e.value.code == "no_device"


def test_listen_bounds():
    with pytest.raises(BridgeError):
        audio.listen(BridgeClient("http://x"), 0.5, "fr-FR", ".")


def test_say(bridge):
    client, state, _ = bridge
    res = audio.say(client, "Bonjour tout le monde", "fr-FR")
    assert res["spoken"] is True and state.said == ["Bonjour tout le monde"]


def test_say_rejects_empty():
    with pytest.raises(BridgeError, match="vide"):
        audio.say(BridgeClient("http://x"), "   ", "fr-FR")


def test_wav_b64_roundtrip():
    wav = mock_bridge.make_wav(1)
    assert media.wav_info(base64.b64decode(base64.b64encode(wav)))["duration_s"] == 1.0
