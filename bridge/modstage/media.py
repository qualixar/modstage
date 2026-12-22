"""Pictures, video, sound and 3D files an agent makes: found, checked and kept with the run.

Two ways in. An adapter hands over what its CLI's protocol carries (a saved path, or base64 bytes). And every
result and answer is read for the path of a media file, because several CLIs only say "saved it to x.mp4".
A path found in text counts only when the file was written after the run started, so an agent that merely
lists old pictures does not fill the gallery. In both cases the file's own first bytes must be media.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
import re
import uuid
from pathlib import Path

# extension -> (kind, MIME type)
TYPES = {
    ".png": ("image", "image/png"), ".jpg": ("image", "image/jpeg"), ".jpeg": ("image", "image/jpeg"),
    ".gif": ("image", "image/gif"), ".webp": ("image", "image/webp"),
    ".mp4": ("video", "video/mp4"), ".m4v": ("video", "video/mp4"), ".mov": ("video", "video/quicktime"),
    ".webm": ("video", "video/webm"),
    ".wav": ("audio", "audio/wav"), ".mp3": ("audio", "audio/mpeg"), ".m4a": ("audio", "audio/mp4"),
    ".ogg": ("audio", "audio/ogg"), ".flac": ("audio", "audio/flac"),
    ".glb": ("model", "model/gltf-binary"),
}
EXT_FOR = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp",
           "video/mp4": ".mp4", "video/quicktime": ".mov", "video/webm": ".webm",
           "audio/wav": ".wav", "audio/x-wav": ".wav", "audio/mpeg": ".mp3", "audio/mp4": ".m4a",
           "audio/ogg": ".ogg", "audio/flac": ".flac", "model/gltf-binary": ".glb"}
MAX_INLINE = 64 * 1024 * 1024   # bytes a CLI may hand over inside a message
MAX_PER_RUN = 200
SCAN_CHARS = 20_000
_EXTS = "|".join(sorted((e[1:] for e in TYPES), key=len, reverse=True))
_QUOTED = re.compile(r"[`\"'(]([^`\"'()\n]{1,1000}\.(?:%s))[`\"')]" % _EXTS, re.I)
_BARE = re.compile(r"[^\s`\"'<>()\[\]|*]{1,1000}\.(?:%s)(?![A-Za-z0-9])" % _EXTS, re.I)


def looks_like(head: bytes) -> str:
    """The kind of media these first bytes are, or ''."""
    if head.startswith((b"\x89PNG", b"\xff\xd8\xff", b"GIF8")) or (head[:4] == b"RIFF" and head[8:12] == b"WEBP"):
        return "image"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio"
    if head[4:8] == b"ftyp":
        return "audio" if head[8:12] in (b"M4A ", b"M4B ") else "video"
    if head.startswith(b"\x1aE\xdf\xa3"):
        return "video"
    if head.startswith((b"ID3", b"OggS", b"fLaC")) or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0):
        return "audio"
    return "model" if head.startswith(b"glTF") else ""


def describe(path: str) -> dict | None:
    """{path, name, kind, mime, bytes} for a real media file, else None."""
    full = os.path.realpath(path)
    typed = TYPES.get(os.path.splitext(full)[1].lower())
    if not typed:
        return None
    try:
        if not os.path.isfile(full):
            return None
        with open(full, "rb") as f:
            kind = looks_like(f.read(16))
        size = os.path.getsize(full)
    except OSError:
        return None
    if not kind or (kind != typed[0] and {kind, typed[0]} != {"audio", "video"}):
        return None
    return {"path": full, "name": os.path.basename(full), "kind": typed[0], "mime": typed[1], "bytes": size}


def size_text(n: int) -> str:
    return f"{n / 1_048_576:.1f} MB" if n >= 1_048_576 else f"{max(1, round(n / 1024))} KB"


def paths_in(text: str, cwd: str, since: float) -> list[str]:
    """Media files named in `text` (absolute, ~ or relative to the run's folder) written after `since`."""
    text = text[-SCAN_CHARS:]
    out: list[str] = []
    for raw in [m.group(1) for m in _QUOTED.finditer(text)] + _BARE.findall(text):
        name = raw.strip().removeprefix("file://")
        if "://" in name:
            continue
        full = os.path.realpath(os.path.join(cwd, os.path.expanduser(name)))
        try:
            fresh = os.path.isfile(full) and os.path.getmtime(full) >= since - 2
        except (OSError, ValueError):
            continue
        if fresh and full not in out:
            out.append(full)
    return out


def save_inline(folder: Path, data: str, mime: str) -> str:
    """Write base64 bytes (or a data: URL) a CLI sent inside a message to `folder`; '' when they are not media."""
    if data.startswith("data:"):
        head, _, data = data.partition(",")
        mime = head[5:].split(";")[0] or mime
    ext = EXT_FOR.get(mime.lower())
    if not ext or len(data) > MAX_INLINE * 4 // 3 + 4:
        return ""
    try:
        blob = base64.b64decode(data, validate=False)
    except (binascii.Error, ValueError):
        return ""
    if not looks_like(blob[:16]):
        return ""
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / f"{hashlib.sha256(blob).hexdigest()[:16]}{ext}"
    if not path.exists():
        tmp = path.with_name(f".{uuid.uuid4().hex}.tmp")
        tmp.write_bytes(blob)
        tmp.replace(path)
    return str(path)


def blocks(content: object) -> list[tuple[str, str]]:
    """(base64 or data URL, MIME) of every inline picture or sound in a tool result, whatever the dialect:
    MCP / ACP `{type: image, data, mimeType}`, Anthropic `{source: {data, media_type}}`, OpenAI `{imageUrl}`."""
    out: list[tuple[str, str]] = []
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict):
            continue
        if isinstance(block.get("content"), dict):   # ACP wraps the block once more
            block = block["content"]
        source = block.get("source") if isinstance(block.get("source"), dict) else {}
        resource = block.get("resource") if isinstance(block.get("resource"), dict) else {}
        url = block.get("imageUrl") or block.get("audioUrl") or ""
        if block.get("type") in ("image", "audio") and isinstance(block.get("data"), str):
            out.append((block["data"], str(block.get("mimeType") or "")))
        elif isinstance(source.get("data"), str):
            out.append((source["data"], str(source.get("media_type") or "")))
        elif isinstance(resource.get("blob"), str):
            out.append((resource["blob"], str(resource.get("mimeType") or "")))
        elif isinstance(url, str) and url.startswith("data:"):
            out.append((url, ""))
    return out


def links(content: object) -> list[str]:
    """file:// paths of ACP / MCP resource links in a tool result."""
    from urllib.parse import unquote, urlparse
    out = []
    for block in content if isinstance(content, list) else []:
        inner = block.get("content") if isinstance(block, dict) and isinstance(block.get("content"), dict) else block
        uri = inner.get("uri") if isinstance(inner, dict) else ""
        if isinstance(uri, str) and uri.startswith("file://"):
            out.append(unquote(urlparse(uri).path))
    return out


def serve(handler, item: dict) -> None:
    """Answer an HTTP GET with the file, honouring one byte range: a video player asks for ranges to seek."""
    size = os.path.getsize(item["path"])
    start, end, partial = 0, size - 1, False
    asked = re.fullmatch(r"bytes=(\d*)-(\d*)", handler.headers.get("Range") or "")
    if asked and any(asked.groups()):
        first, last = asked.groups()
        start = int(first) if first else max(0, size - int(last))
        end = min(int(last), size - 1) if first and last else size - 1
        partial = True
        if start > end:
            handler.send_response(416)
            handler.send_header("Content-Range", f"bytes */{size}")
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return
    handler.send_response(206 if partial else 200)
    handler.send_header("Content-Type", item["mime"])
    handler.send_header("Content-Length", str(end - start + 1))
    handler.send_header("Accept-Ranges", "bytes")
    handler.send_header("Cache-Control", "private, no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    if partial:
        handler.send_header("Content-Range", f"bytes {start}-{end}/{size}")
    handler.end_headers()
    with open(item["path"], "rb") as f:
        f.seek(start)
        left = end - start + 1
        while left > 0 and (chunk := f.read(min(left, 262_144))):
            handler.wfile.write(chunk)
            left -= len(chunk)
