"""Files handed to a run: images in each protocol's own shape, anything else by path."""

from __future__ import annotations

import base64


def b64(image: dict) -> str:
    with open(image["path"], "rb") as f:
        return base64.b64encode(f.read()).decode()


def with_paths(text: str, files: list[dict] | None) -> str:
    """The message plus the absolute paths of files the CLI cannot take inside a message. Every agent CLI has
    a tool that opens a file, and the media tools take paths, so nothing handed over is refused or dropped."""
    if not files:
        return text
    listing = "\n".join(f"- {f['path']} ({f['media_type']})" for f in files)
    return f"{text}\n\nAttached files (open them with your own file or image tools, or pass these paths to them):\n{listing}"


def split(files: list[dict] | None, native: bool = True) -> tuple[list[dict], list[dict]]:
    """(images to send inside the message, files to name by path)."""
    inline = [f for f in files or [] if native and f.get("inline")]
    return inline, [f for f in files or [] if f not in inline]


def attached(files: list[dict] | None) -> str:
    return f"  [+{len(files)} file(s)]" if files else ""
