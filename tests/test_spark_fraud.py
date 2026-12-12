"""stream.spark_fraud: schema vs contract, and an end-to-end Spark run on a file stream.

The Spark run needs Java (skipped without it) but no Kafka: build_alerts is fed from Parquet
files and written to a memory sink.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
import yaml

from stream import spark_fraud as sf
from tests.conftest import TrainedFraud

ROOT = Path(__file__).resolve().parent.parent


def test_schema_matches_card_contract() -> None:
    contract = yaml.safe_load((ROOT / "config" / "contracts" / "card-txns.yaml").read_text())
    names: list[str] = []
    for f in contract["fields"]:
        names += [f"v{i}" for i in range(1, 29)] if f["name"] == "v1..v28" else [f["name"]]
    assert [f.name for f in sf.card_schema().fields] == names


def test_kafka_package_matches_pyspark() -> None:
    import pyspark

    assert sf.kafka_package().endswith(f"_2.12:{pyspark.__version__}")


def test_epoch_seconds() -> None:
    s = pd.Series(pd.to_datetime(["1970-01-01T00:01:00Z", "2026-12-12T00:00:00Z"]))
    expected = datetime(2026, 12, 12, tzinfo=UTC).timestamp()
    assert sf.epoch_seconds(s).tolist() == [60.0, expected]


@pytest.fixture(scope="module")
def spark() -> Any:
    if sf.java_major_version() not in sf.SUPPORTED_JAVA:
        pytest.skip("Spark tests need Java 11 or 17 (set JAVA_HOME)")
    session = sf.spark_session("p3-test", with_kafka=False)
    session.sparkContext.setLogLevel("ERROR")
    yield session
    session.stop()


def card_frame(trained: TrainedFraud) -> pd.DataFrame:
    df = pd.read_parquet(trained.out / "ulb_replay.parquet").reset_index(drop=True)
    anchor = pd.Timestamp("2026-12-12T00:00:00Z")
    df["event_time"] = anchor + pd.to_timedelta(
        df["source_time_s"] - df["source_time_s"].iloc[0], unit="s"
    )
    df["replay_run_id"] = "run-test"
    df["dataset"] = "ulb-ccfraud"
    df["produced_at"] = pd.Timestamp("2026-12-12T09:00:00Z")
    cols = [f.name for f in sf.card_schema().fields] + ["produced_at"]
    # Spark 3.5 reads microsecond Parquet timestamps, not pandas' default nanoseconds.
    for col in ("event_time", "produced_at"):
        df[col] = df[col].astype("datetime64[us, UTC]")
    return df[cols]


def test_spark_pipeline_end_to_end(spark: Any, trained_fraud: TrainedFraud, tmp_path: Path) -> None:
    from pyspark.sql.types import StructField, StructType, TimestampType

    from stream.fraud_scoring import load_bundle, repeat_counts, score_alerts

    df = card_frame(trained_fraud)
    src = tmp_path / "in"
    src.mkdir()
    half = len(df) // 2
    df.iloc[:half].to_parquet(src / "part-0.parquet", index=False)
    df.iloc[half:].to_parquet(src / "part-1.parquet", index=False)

    schema = StructType([*sf.card_schema().fields, StructField("produced_at", TimestampType())])
    stream = spark.readStream.schema(schema).option("maxFilesPerTrigger", 1).parquet(str(src))
    alerts = sf.build_alerts(stream, str(trained_fraud.model))
    query = (
        alerts.writeStream.format("memory")
        .queryName("alerts_test")
        .option("checkpointLocation", str(tmp_path / "chk"))
        .outputMode("append")
        .trigger(availableNow=True)
        .start()
    )
    query.awaitTermination(240)
    rows = spark.sql("select key, value from alerts_test").toPandas()

    # Same alerts as scoring the whole slice offline with the same rules.
    offline = df.assign(repeat_count=repeat_counts(df["amount"], df["source_time_s"], 60))
    expected = score_alerts(load_bundle(trained_fraud.model), offline)
    assert len(rows) == len(expected) > 0
    got = {r.key: json.loads(r.value) for r in rows.itertuples()}
    assert set(got) == {a["event_id"] for a in expected}
    for a in expected:
        g = got[a["event_id"]]
        assert g["rules"] == a["rules"]
        assert len(g["drivers"]) == 3
        assert [d["feature"] for d in g["drivers"]] == [d["feature"] for d in a["drivers"]]
        assert g["produced_at"] == "2026-12-12T09:00:00.000Z"
    assert any("REPEAT_AMOUNT" in a["rules"] for a in got.values())


def test_check_java_rejects_unsupported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sf, "java_major_version", lambda: 21)
    with pytest.raises(RuntimeError, match="Java 11 or 17"):
        sf.check_java()


def test_tail_alerts_checker(trained_fraud: TrainedFraud) -> None:
    from stream.fraud_scoring import load_bundle, repeat_counts, score_alerts
    from stream.tail_alerts import alert_problems

    df = card_frame(trained_fraud)
    df = df.assign(repeat_count=repeat_counts(df["amount"], df["source_time_s"], 60))
    alert = score_alerts(load_bundle(trained_fraud.model), df)[0]
    assert alert_problems(alert) == []
    broken = json.loads(json.dumps(alert))
    broken["drivers"] = broken["drivers"][:2]
    broken["evidence"]["items"][0]["data"]["Class"] = 1
    problems = alert_problems(broken)
    assert "2 drivers, expected 3" in problems
    assert any("label-like keys ['class']" in p for p in problems)
