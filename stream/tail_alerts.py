"""Read alerts from Kafka and check each one: contract fields, 3 drivers, evidence IDs, no labels.

The Block 2A gate check for the local stack. Prints one line per alert and a PASS/FAIL summary.

Run: uv run python -m stream.tail_alerts [--count 20] [--timeout 120] [--from-beginning]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from typing import Any

import yaml

from data.common import CONFIG, forbidden_label_names, load_constants


def alert_problems(alert: dict[str, Any]) -> list[str]:
    contract = yaml.safe_load((CONFIG / "contracts" / "alerts.yaml").read_text())
    names = [f["name"] for f in contract["fields"]]
    problems = []
    if list(alert) != names:
        problems.append(f"fields {list(alert)} != contract")
    drivers = alert.get("drivers", [])
    if len(drivers) != 3:
        problems.append(f"{len(drivers)} drivers, expected 3")
    ids = {i.get("id") for i in alert.get("evidence", {}).get("items", [])}
    if any(d.get("evidence_id") not in ids for d in drivers):
        problems.append("a driver cites a missing evidence ID")
    if not alert.get("rules"):
        problems.append("no rules fired")
    keys: set[str] = set()

    def walk(x: Any) -> None:
        if isinstance(x, dict):
            keys.update(str(k).lower() for k in x)
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(alert)
    leaked = keys & forbidden_label_names()
    if leaked:
        problems.append(f"label-like keys {sorted(leaked)}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--from-beginning", action="store_true")
    args = parser.parse_args(argv)

    from confluent_kafka import Consumer

    from stream.common.kafka_conf import kafka_client_conf

    conf = kafka_client_conf("confluent") | {
        "group.id": f"tail-alerts-{uuid.uuid4().hex[:8]}",
        "auto.offset.reset": "earliest" if args.from_beginning else "latest",
        "enable.auto.commit": False,
    }
    consumer = Consumer(conf)
    consumer.subscribe([load_constants()["topics"]["alerts"]])
    seen = bad = 0
    deadline = time.time() + args.timeout
    try:
        while seen < args.count and time.time() < deadline:
            msg = consumer.poll(1.0)
            if msg is None or msg.error():
                continue
            alert = json.loads(msg.value() or b"{}")
            problems = alert_problems(alert)
            seen += 1
            bad += bool(problems)
            drivers = ", ".join(d["feature"] for d in alert.get("drivers", []))
            status = "ok " if not problems else "BAD"
            print(
                f"{status} {alert.get('event_id')} rules={alert.get('rules')} drivers=[{drivers}]"
            )
            for p in problems:
                print(f"    {p}")
    finally:
        consumer.close()
    ok = seen > 0 and bad == 0
    print(f"{'PASS' if ok else 'FAIL'}: {seen} alerts read, {bad} with problems")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
