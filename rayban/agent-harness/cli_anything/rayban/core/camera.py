"""Caméra des lunettes : photo, dernière image du flux, contrôle du flux."""

from __future__ import annotations

from cli_anything.rayban.core import media
from cli_anything.rayban.utils.rayban_backend import BridgeClient, BridgeError

RESOLUTIONS = ("low", "medium", "high")
FPS_VALUES = (2, 7, 15, 24, 30)


def _store(data: bytes, kind: str, captures_dir: str, out: str | None, headers: dict) -> dict:
    try:
        w, h = media.jpeg_size(data)
    except ValueError as e:
        raise BridgeError("bad_image", str(e)) from e
    path = media.save_bytes(media.capture_path(captures_dir, kind, "jpg", out), data)
    result = {"path": str(path), "bytes": len(data), "width": w, "height": h,
              "format": "jpeg"}
    age = headers.get("X-Frame-Age-Ms") or headers.get("x-frame-age-ms")
    if age is not None:
        result["frame_age_ms"] = int(age)
    return result


def photo(client: BridgeClient, captures_dir: str, out: str | None = None,
          timeout_s: float = 15) -> dict:
    resp = client.photo(timeout_s=timeout_s)
    return _store(resp.data, "photo", captures_dir, out, resp.headers)


def snapshot(client: BridgeClient, captures_dir: str, out: str | None = None) -> dict:
    resp = client.frame()
    return _store(resp.data, "frame", captures_dir, out, resp.headers)


def stream_start(client: BridgeClient, resolution: str = "medium", fps: int = 15) -> dict:
    if resolution not in RESOLUTIONS:
        raise BridgeError("bad_request", f"résolution {resolution!r} invalide ({RESOLUTIONS})")
    if fps not in FPS_VALUES:
        raise BridgeError("bad_request", f"fps {fps} invalide ({FPS_VALUES})")
    return client.stream_start(resolution, fps)


def stream_stop(client: BridgeClient) -> dict:
    return client.stream_stop()
