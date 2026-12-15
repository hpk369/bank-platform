"""Check Kafka messages against config/contracts before they reach Postgres or a browser.

Messages come from our own jobs, but the console still treats them as untrusted input:
required fields and types, lane enum, 3 drivers that cite existing evidence IDs, no label-like
keys anywhere, bounded sizes.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from space.settings import contract

EVENT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
EVIDENCE_ID = re.compile(r"^E\d{1,3}$")
MAX_EVIDENCE_ITEMS = 60
MAX_TEXT = 400

_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "double": (int, float),
    "int": (int,),
    "timestamp": (str,),
    "object": (dict,),
    "array<string>": (list,),
    "array<object>": (list,),
}


def forbidden_names() -> set[str]:
    names: set[str] = set()
    for name in ("alerts", "ops-heartbeat", "card-txns", "chain-txns"):
        names |= {str(n).lower() for n in contract(name).get("forbidden_fields", [])}
    return names


def _keys(x: Any) -> set[str]:
    if isinstance(x, dict):
        out = {str(k).lower() for k in x}
        for v in x.values():
            out |= _keys(v)
        return out
    if isinstance(x, list):
        out = set()
        for v in x:
            out |= _keys(v)
        return out
    return set()


def _is_timestamp(value: Any) -> bool:
    try:
        datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _field_problems(msg: dict[str, Any], name: str) -> list[str]:
    problems = []
    for field in contract(name)["fields"]:
        key, required = field["name"], field.get("required", False)
        if key not in msg or msg[key] is None:
            if required:
                problems.append(f"missing {key}")
            continue
        value = msg[key]
        types = _TYPES.get(field["type"], (object,))
        if isinstance(value, bool) or not isinstance(value, types):
            problems.append(f"{key} has the wrong type")
        elif field["type"] == "timestamp" and not _is_timestamp(value):
            problems.append(f"{key} is not a timestamp")
        elif "enum" in field and value not in field["enum"]:
            problems.append(f"{key} not in {field['enum']}")
    return problems


def alert_problems(msg: Any) -> list[str]:
    if not isinstance(msg, dict):
        return ["not a JSON object"]
    problems = _field_problems(msg, "alerts")
    if problems:
        return problems
    if not EVENT_ID.match(msg["event_id"]):
        problems.append("event_id has unexpected characters")
    if not 0.0 <= float(msg["score"]) <= 1.0:
        problems.append("score outside 0-1")
    if not all(isinstance(r, str) and re.fullmatch(r"[A-Z_]{2,32}", r) for r in msg["rules"]):
        problems.append("bad rule name")
    items = msg["evidence"].get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_EVIDENCE_ITEMS:
        problems.append("evidence.items missing or too long")
        items = []
    ids = set()
    for item in items:
        if not isinstance(item, dict) or not EVIDENCE_ID.match(str(item.get("id", ""))):
            problems.append("evidence item without a valid id")
            break
        if not isinstance(item.get("text"), str) or len(item["text"]) > MAX_TEXT:
            problems.append(f"evidence {item['id']} text missing or too long")
        ids.add(item["id"])
    drivers = msg["drivers"]
    if len(drivers) != 3:
        problems.append(f"{len(drivers)} drivers, expected 3")
    elif any(not isinstance(d, dict) or d.get("evidence_id") not in ids for d in drivers):
        problems.append("a driver cites a missing evidence ID")
    leaked = _keys(msg) & forbidden_names()
    if leaked:
        problems.append(f"label-like keys {sorted(leaked)}")
    return problems


def heartbeat_problems(msg: Any) -> list[str]:
    if not isinstance(msg, dict):
        return ["not a JSON object"]
    problems = _field_problems(msg, "ops-heartbeat")
    leaked = _keys(msg) & forbidden_names()
    if leaked:
        problems.append(f"label-like keys {sorted(leaked)}")
    return problems


def case_summary(alert: dict[str, Any]) -> dict[str, Any]:
    """What the queue list shows (the full alert stays behind /api/cases/{id})."""
    return {
        "event_id": alert["event_id"],
        "lane": alert["lane"],
        "score": alert["score"],
        "threshold": alert["threshold"],
        "rules": alert["rules"],
        "scored_at": alert["scored_at"],
        "produced_at": alert["produced_at"],
        "top_driver": alert["drivers"][0].get("display_name") if alert["drivers"] else None,
    }
