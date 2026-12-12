"""Config files match BUILD-PLAN section 6, and no contract lets a label through."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
CONTRACTS = ROOT / "config" / "contracts"
TOPICS = {"card-txns", "chain-txns", "alerts", "case-events", "ops-heartbeat"}
LABEL_NAMES = {"class", "label", "is_fraud", "illicit", "is_illicit", "target", "y"}


def load(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text())
    assert isinstance(data, dict)
    return data


def field_names(contract: dict[str, Any]) -> list[str]:
    return [f["name"] for f in contract["fields"]]


def expand(names: list[str]) -> set[str]:
    """Expand the `v1..v28` shorthand into v1, v2, ... v28."""
    out: set[str] = set()
    for name in names:
        if name == "v1..v28":
            out |= {f"v{i}" for i in range(1, 29)}
        else:
            out.add(name)
    return out


def test_constants_topics() -> None:
    constants = load(ROOT / "config" / "constants.yaml")
    assert set(constants["topics"].values()) == TOPICS
    assert constants["kafka"]["partitions_per_topic"] == 2


def test_card_txns_contract() -> None:
    c = load(CONTRACTS / "card-txns.yaml")
    assert c["topic"] == "card-txns" and c["key"] == "event_id"
    expected = {"event_id", "event_time", "source_time_s", "amount", "replay_run_id", "dataset"}
    assert expand(field_names(c)) == expected | {f"v{i}" for i in range(1, 29)}


def test_chain_txns_contract() -> None:
    c = load(CONTRACTS / "chain-txns.yaml")
    assert c["topic"] == "chain-txns" and c["key"] == "event_id"
    assert set(field_names(c)) == {"event_id", "time_step", "replay_run_id", "dataset"}


def test_alerts_contract() -> None:
    c = load(CONTRACTS / "alerts.yaml")
    assert c["topic"] == "alerts" and c["key"] == "event_id"
    expected = {
        "event_id",
        "lane",
        "score",
        "threshold",
        "rules",
        "drivers",
        "evidence",
        "produced_at",
        "scored_at",
    }
    assert set(field_names(c)) == expected
    drivers = next(f for f in c["fields"] if f["name"] == "drivers")
    assert drivers["length"] == 3


@pytest.mark.parametrize("name", ["card-txns.yaml", "chain-txns.yaml", "alerts.yaml"])
def test_no_label_fields_in_contracts(name: str) -> None:
    c = load(CONTRACTS / name)
    fields = {n.lower() for n in expand(field_names(c))}
    forbidden = {n.lower() for n in c["forbidden_fields"]}
    assert "class" in forbidden or "label" in forbidden
    assert not fields & forbidden
    assert not fields & LABEL_NAMES
    assert c["topic"] in TOPICS


def test_env_example_lists_kafka_names_without_values() -> None:
    lines = (ROOT / ".env.example").read_text().splitlines()
    entries = dict(
        line.split("=", 1) for line in lines if line and not line.startswith("#") and "=" in line
    )
    for name in (
        "KAFKA_BOOTSTRAP",
        "KAFKA_AUTH",
        "KAFKA_SASL_MECHANISM",
        "KAFKA_USER",
        "KAFKA_PASSWORD",
        "KAFKA_CA_PEM_PATH",
        "KAFKA_CA_PEM",
        "KAFKA_CLIENT_CERT_PATH",
        "KAFKA_CLIENT_KEY_PATH",
    ):
        assert name in entries
    assert all(value == "" for value in entries.values())
