"""Console settings: topic names and limits from config/constants.yaml, secrets from the env."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import yaml

CONFIG = Path(__file__).resolve().parent.parent / "config"


@cache
def constants() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((CONFIG / "constants.yaml").read_text())
    return data


@cache
def contract(name: str) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((CONFIG / "contracts" / f"{name}.yaml").read_text())
    return data


@dataclass(frozen=True)
class Settings:
    alerts_topic: str
    heartbeat_topic: str
    heartbeat_stale_s: float
    consumer_group: str = "fincrime-console"
    max_message_bytes: int = 64_000


def load_settings() -> Settings:
    c = constants()
    return Settings(
        alerts_topic=c["topics"]["alerts"],
        heartbeat_topic=c["topics"]["ops_heartbeat"],
        heartbeat_stale_s=float(c["ops"]["heartbeat_stale_s"]),
    )
