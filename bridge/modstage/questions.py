"""Questions an agent asks a person, from four protocols, in one shape.

A question is {id, header, text, options: [{label, value, description}], multi, free, type, required}. A person's
answers are {question id: [text, ...]}; `check` holds them to what was asked before any adapter sends them on.
Three sources: Codex `item/tool/requestUserInput`, Muse `userInput/request`, and the form of an MCP / ACP
elicitation (a flat JSON schema).
"""

from __future__ import annotations

MAX_TEXT = 4000


def _q(qid, text, header="", options=None, multi=False, free=False, kind="text", required=True) -> dict:
    return {"id": str(qid), "header": str(header or "")[:80], "text": str(text or "")[:1200], "options": options or [],
            "multi": bool(multi), "free": bool(free), "type": kind, "required": bool(required)}


def _opt(label, value=None, description="") -> dict:
    return {"label": str(label)[:200], "value": str(label if value is None else value), "description": str(description or "")[:400]}


def from_codex(items: list[dict]) -> list[dict]:
    out = []
    for q in items:
        options = [_opt(o.get("label"), None, o.get("description")) for o in q.get("options") or []]
        out.append(_q(q.get("id"), q.get("question"), q.get("header"), options, free=not options or q.get("isOther")))
    return out


def from_muse(items: list[dict]) -> list[dict]:
    return [_q(q.get("id"), q.get("question"), q.get("header"),
               [_opt(o.get("label"), None, o.get("description")) for o in q.get("options") or []],
               multi=(q.get("selection") or {}).get("mode") == "multiple", free=True) for q in items]


def _enum(field: dict) -> list[dict]:
    titled = [o for o in field.get("oneOf") or field.get("anyOf") or [] if isinstance(o, dict) and "const" in o]
    if titled:
        return [_opt(o.get("title") or o["const"], o["const"], o.get("description")) for o in titled]
    names = field.get("enumNames") or []
    return [_opt(names[i] if i < len(names) else v, v) for i, v in enumerate(field.get("enum") or [])]


def from_schema(schema: dict) -> list[dict]:
    """The fields of an elicitation form. A field of a kind MCP forms do not have is asked as text."""
    needed = set(schema.get("required") or [])
    out = []
    for name, field in (schema.get("properties") or {}).items():
        field = field if isinstance(field, dict) else {}
        kind = field.get("type") if field.get("type") in ("boolean", "number", "integer", "array") else "text"
        options = _enum(field.get("items") or {}) if kind == "array" else _enum(field)
        if kind == "boolean":
            options = [_opt("Yes", "true"), _opt("No", "false")]
        out.append(_q(name, field.get("description") or field.get("title") or name, field.get("title") or name, options,
                      multi=kind == "array", free=not options, kind=kind, required=name in needed))
    return out


def check(questions: list[dict], answers: object) -> dict[str, list[str]]:
    """The answers as {id: [text]}, or ValueError naming what is missing or was not offered."""
    given = answers if isinstance(answers, dict) else {}
    out: dict[str, list[str]] = {}
    for q in questions:
        raw = given.get(q["id"])
        values = [str(v).strip()[:MAX_TEXT] for v in (raw if isinstance(raw, list) else [raw]) if v is not None and str(v).strip()]
        name = q["header"] or q["text"]
        if not values:
            if q["required"]:
                raise ValueError(f"no answer to: {name}")
            continue
        if len(values) > 1 and not q["multi"]:
            raise ValueError(f"only one answer fits: {name}")
        offered = {o["label"]: o["value"] for o in q["options"]} | {o["value"]: o["value"] for o in q["options"]}
        if not q["free"] and any(v not in offered for v in values):
            raise ValueError(f"not one of the choices for: {name}")
        values = [offered.get(v, v) for v in values]
        if q["type"] in ("number", "integer"):
            try:
                [int(v) if q["type"] == "integer" else float(v) for v in values]
            except ValueError as exc:
                raise ValueError(f"a number is needed for: {name}") from exc
        out[q["id"]] = values
    return out


def as_form(questions: list[dict], answers: dict[str, list[str]]) -> dict:
    """Checked answers as an elicitation's `content`, each in its field's own type."""
    cast = {"boolean": lambda v: v == "true", "integer": int, "number": float}
    out = {}
    for q in questions:
        if q["id"] in answers:
            values = answers[q["id"]]
            out[q["id"]] = values if q["type"] == "array" else cast.get(q["type"], str)(values[0])
    return out


def as_muse(questions: list[dict], answers: dict[str, list[str]]) -> list[dict]:
    out = []
    for q in questions:
        values = answers.get(q["id"]) or []
        labels = {o["label"] for o in q["options"]}
        entry = {"questionId": q["id"]}
        if values and all(v in labels for v in values):
            entry |= {"selectedLabels": values} if q["multi"] else {"selectedLabel": values[0]}
        else:
            entry["freeText"] = ", ".join(values)[:500]
        out.append(entry)
    return out
