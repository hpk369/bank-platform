"""Prompt building and input validation for the case-notes Space.

Pure Python with no Gradio, torch or transformers imports, so it is unit-tested in the main
repo. The Space's only input is an evidence JSON (from the console's /api/cases/{id}) and,
on the one automatic retry, the checker's issue list. Anything else is rejected.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

MAX_NEW_TOKENS = 350
TEMPERATURE = 0.2
TOP_P = 0.9
MAX_EVIDENCE_BYTES = 20_000
MAX_ITEMS = 60
MAX_ITEM_TEXT = 400
MAX_ISSUES = 20
MAX_ISSUE_TEXT = 200
LANES = ("fraud", "aml")
EVIDENCE_ID = re.compile(r"^E\d{1,3}$")
CASE_ID = re.compile(r"^[A-Za-z0-9._:-]{1,80}$")

SYSTEM_PROMPT = (Path(__file__).resolve().parent / "prompt.md").read_text().strip()


class InputError(ValueError):
    """The request is not a valid evidence JSON (or issue list)."""


def parse_evidence(raw: str) -> dict[str, Any]:
    """Validate the evidence JSON and keep only what the model may see: case_id, lane and
    each item's id and text."""
    if len(raw.encode()) > MAX_EVIDENCE_BYTES:
        raise InputError(f"evidence is larger than {MAX_EVIDENCE_BYTES} bytes")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as err:
        raise InputError("evidence is not valid JSON") from err
    if not isinstance(data, dict) or data.get("version") != 1:
        raise InputError("evidence must be an object with version 1")
    if data.get("lane") not in LANES:
        raise InputError(f"lane must be one of {', '.join(LANES)}")
    case_id = str(data.get("case_id", ""))
    if not CASE_ID.match(case_id):
        raise InputError("case_id is missing or malformed")
    items = data.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        raise InputError(f"items must be a list of 1 to {MAX_ITEMS} entries")
    clean = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            raise InputError("every item must be an object")
        eid, text = item.get("id"), item.get("text")
        if not isinstance(eid, str) or not EVIDENCE_ID.match(eid) or eid in seen:
            raise InputError("every item needs a unique id like E1")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_ITEM_TEXT:
            raise InputError(f"item {eid} needs a text of 1 to {MAX_ITEM_TEXT} characters")
        seen.add(eid)
        clean.append({"id": eid, "text": text.strip()})
    return {"case_id": case_id, "lane": data["lane"], "items": clean}


def parse_issues(raw: str | None) -> list[dict[str, str]]:
    """The checker's issues from a failed first attempt (optional)."""
    if not raw or not raw.strip():
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as err:
        raise InputError("issues are not valid JSON") from err
    if isinstance(data, dict):
        data = data.get("issues", [])
    if not isinstance(data, list) or len(data) > MAX_ISSUES:
        raise InputError(f"issues must be a list of at most {MAX_ISSUES} entries")
    out = []
    for issue in data:
        if not isinstance(issue, dict):
            raise InputError("every issue must be an object")
        out.append({k: str(issue.get(k, ""))[:MAX_ISSUE_TEXT] for k in ("code", "claim", "detail")})
    return out


def build_messages(
    evidence: dict[str, Any], issues: list[dict[str, str]] | None = None
) -> list[dict[str, str]]:
    payload = json.dumps(evidence, ensure_ascii=False, indent=1)
    user = f"Evidence for case {evidence['case_id']} ({evidence['lane']} lane):\n{payload}"
    if issues:
        listed = "\n".join(
            f"- {i['code']}: {i['claim']!r} ({i['detail']})"
            if i["claim"]
            else f"- {i['code']}: {i['detail']}"
            for i in issues
        )
        user += (
            "\n\nYour previous note failed the evidence check with these problems:\n"
            f"{listed}\nWrite the note again from the evidence and fix every problem."
        )
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]
