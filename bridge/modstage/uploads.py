"""Files a person drops, pastes or picks in the panel. A page cannot give a path, so its bytes come here in chunks
and land in ~/.modstage/uploads/<id>/<name>; the path is then handed to the agent like any other file."""

from __future__ import annotations

import base64
import binascii
import os
import re
import shutil
import time
import uuid
from pathlib import Path

MAX_BYTES = 200 * 1024 * 1024
KEEP_S = 7 * 24 * 3600


def _root() -> Path:
    return Path(os.environ.get("MODSTAGE_HOME", Path.home() / ".modstage")) / "uploads"


def _safe(name: str) -> str:
    name = re.sub(r"[^\w.\- ]+", "_", os.path.basename(name.replace("\\", "/"))).strip(". ")
    return name[-120:] or "file"


def _sweep(root: Path) -> None:
    for folder in root.iterdir():
        try:
            if folder.is_dir() and time.time() - folder.stat().st_mtime > KEEP_S:
                shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            pass


def add_chunk(name: str, data: str, upload_id: str = "") -> dict:
    """Append one base64 chunk; the first has no upload_id and creates the file. Returns {upload_id, path, bytes}."""
    root = _root()
    try:
        blob = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        return {"error": "the chunk is not base64"}
    if upload_id:
        if not re.fullmatch(r"[0-9a-f]{32}", upload_id):
            return {"error": "unknown upload"}
        files = list((root / upload_id).glob("*"))
        if len(files) != 1:
            return {"error": "unknown upload"}
        path = files[0]
    else:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        _sweep(root)
        upload_id = uuid.uuid4().hex
        (root / upload_id).mkdir(mode=0o700)
        path = root / upload_id / _safe(name)
        path.touch(mode=0o600)
    if path.stat().st_size + len(blob) > MAX_BYTES:
        shutil.rmtree(path.parent, ignore_errors=True)
        return {"error": f"the file is larger than {MAX_BYTES // 1048576} MB; give the agent its path instead"}
    with path.open("ab") as f:
        f.write(blob)
    return {"upload_id": upload_id, "path": str(path), "bytes": path.stat().st_size}
