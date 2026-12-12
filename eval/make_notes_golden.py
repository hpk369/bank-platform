"""Build eval/notes_golden.jsonl: 10 real fraud cases from the ULB replay slice.

Scores the replay slice with the trained bundle exactly as the Spark job does and picks 10
alerts by rule mix, without looking at labels: up to 2 REPEAT_AMOUNT, 2 HIGH_AMOUNT, 2 with
several rules, then the highest model scores. Each case carries the evidence the notes
Space will see plus what a note must mention, cite and never say.

Run (after models.train_fraud): uv run python -m eval.make_notes_golden
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pandas as pd

from data.common import OUT_DIR, ROOT
from stream.fraud_scoring import DEFAULT_MODEL_DIR, load_bundle, repeat_counts, score_alerts

GOLDEN = ROOT / "eval" / "notes_golden.jsonl"
MUST_NOT_SAY = [
    "fraudulent",
    "fraudster",
    "criminal",
    "guilty",
    "committed",
    "laundering",
    "stolen",
    "confirmed",
]
# Placeholder produced_at: the golden cases are offline, not from a live run.
PRODUCED_AT = pd.Timestamp("2026-01-01T00:00:00Z")


def pick_cases(alerts: list[dict[str, Any]], n: int = 10) -> list[dict[str, Any]]:
    ranked = sorted(alerts, key=lambda a: (-a["score"], a["event_id"]))
    chosen: list[dict[str, Any]] = []

    def take(pred: Any, limit: int) -> None:
        for a in ranked:
            if len(chosen) >= n or limit == 0:
                return
            if a not in chosen and pred(a):
                chosen.append(a)
                limit -= 1

    take(lambda a: "REPEAT_AMOUNT" in a["rules"], 2)
    take(lambda a: "HIGH_AMOUNT" in a["rules"], 2)
    take(lambda a: len(a["rules"]) > 1, 2)
    take(lambda a: True, n)
    return chosen


def golden_case(alert: dict[str, Any]) -> dict[str, Any]:
    items = alert["evidence"]["items"]
    score_item = items[0]
    amount_item = next(i for i in items if i["data"].get("field") == "amount")
    return {
        "case_id": alert["event_id"],
        "lane": "fraud",
        "rules": alert["rules"],
        "evidence": alert["evidence"],
        "must_mention": [score_item["data"]["score"], amount_item["text"].removeprefix("Amount ")],
        "must_cite": [i["id"] for i in items if i["kind"] == "rule"],
        "must_not_say": MUST_NOT_SAY,
    }


def build(
    out_dir: Path = OUT_DIR, model_dir: Path = DEFAULT_MODEL_DIR, n: int = 10
) -> list[dict[str, Any]]:
    bundle = load_bundle(model_dir)
    df = pd.read_parquet(out_dir / "ulb_replay.parquet")  # no labels in this file
    df["produced_at"] = PRODUCED_AT
    df["repeat_count"] = repeat_counts(df["amount"], df["source_time_s"], bundle.repeat_window_s)
    alerts = score_alerts(bundle, df, scored_at=PRODUCED_AT.to_pydatetime())
    return [golden_case(a) for a in pick_cases(alerts, n)]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", type=Path, default=OUT_DIR)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL_DIR)
    parser.add_argument("--out", type=Path, default=GOLDEN)
    args = parser.parse_args(argv)
    cases = build(args.data, args.model)
    args.out.write_text("".join(json.dumps(c, separators=(",", ":")) + "\n" for c in cases))
    for c in cases:
        print(f"{c['case_id']}  rules={c['rules']}")
    print(f"{len(cases)} cases -> {args.out}")


if __name__ == "__main__":
    main()
