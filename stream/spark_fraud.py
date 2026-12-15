"""Spark Structured Streaming fraud lane: card-txns -> score + rules + drivers -> alerts.

Pipeline (``local[2]``, ``ProcessingTime("2 seconds")``, ``maxOffsetsPerTrigger``):
1. Read ``card-txns`` from Kafka, parse the JSON with the contract schema; ``produced_at`` is
   the Kafka record timestamp.
2. Watermark on ``event_time``; ``applyInPandasWithState`` keyed by amount in cents keeps the
   recent event times per amount, so REPEAT_AMOUNT survives restarts via the checkpoint.
3. ``mapInPandas`` scores each batch with the LightGBM bundle (``FRAUD_MODEL_DIR``), applies
   the rules, builds drivers and evidence, and keeps only rows where a rule fires.
4. Write to ``alerts`` keyed by ``event_id``. Kafka sinks are at-least-once: the console
   upserts by ``event_id``, so a replayed batch after a restart does not duplicate cases.

No label column exists anywhere in this job's input or output.

Run: uv run python -m stream.spark_fraud   (env: KAFKA_*, FRAUD_MODEL_DIR, SPARK_CHECKPOINT_DIR)
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pandas as pd

from data.common import ROOT, load_constants
from stream.fraud_scoring import (
    DEFAULT_MODEL_DIR,
    alerts_to_kafka_rows,
    cached_bundle,
    repeat_counts_for_group,
    score_alerts,
)

DEFAULT_CHECKPOINT = ROOT / "checkpoints" / "fraud"
ALERT_SCHEMA = "key string, value string"


def card_schema() -> Any:
    from pyspark.sql.types import DoubleType, StringType, StructField, StructType, TimestampType

    fields = [
        StructField("event_id", StringType()),
        StructField("event_time", TimestampType()),
        StructField("source_time_s", DoubleType()),
        StructField("amount", DoubleType()),
        *[StructField(f"v{i}", DoubleType()) for i in range(1, 29)],
        StructField("replay_run_id", StringType()),
        StructField("dataset", StringType()),
    ]
    return StructType(fields)


def kafka_package() -> str:
    import pyspark

    return f"org.apache.spark:spark-sql-kafka-0-10_2.12:{pyspark.__version__}"


SUPPORTED_JAVA = (11, 17)


def java_major_version() -> int | None:
    """Major version of the `java` Spark will launch (JAVA_HOME first), or None if absent."""
    java_home = os.environ.get("JAVA_HOME")
    java = str(Path(java_home) / "bin" / "java") if java_home else shutil.which("java")
    if not java or not Path(java).exists():
        return None
    out = subprocess.run([java, "-version"], capture_output=True, text=True).stderr
    match = re.search(r'version "(\d+)(?:\.(\d+))?', out)
    if not match:
        return None
    major = int(match.group(1))
    return int(match.group(2) or 0) if major == 1 else major


def check_java() -> None:
    major = java_major_version()
    if major not in SUPPORTED_JAVA:
        raise RuntimeError(
            f"Spark 3.5 here needs Java 11 or 17 (found {major}); on Java 21 Arrow fails inside "
            "pandas UDFs. Point JAVA_HOME at a Java 17 install."
        )


def spark_session(app: str = "p3-spark-fraud", with_kafka: bool = True) -> Any:
    from pyspark.sql import SparkSession

    check_java()

    spark_cfg = load_constants()["spark"]
    builder = (
        SparkSession.builder.appName(app)
        .master(spark_cfg["master"])
        .config(
            "spark.driver.memory",
            os.environ.get("SPARK_DRIVER_MEMORY") or spark_cfg["driver_memory"],
        )
        .config("spark.sql.shuffle.partitions", str(spark_cfg["shuffle_partitions"]))
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.execution.arrow.pyspark.enabled", "true")
        .config("spark.ui.showConsoleProgress", "false")
    )
    if with_kafka:
        builder = builder.config("spark.jars.packages", kafka_package())
    return builder.getOrCreate()


def epoch_seconds(ts: pd.Series) -> pd.Series:
    return (pd.to_datetime(ts, utc=True) - pd.Timestamp(0, tz="UTC")) / pd.Timedelta(seconds=1)


def repeat_state_fn(window_s: float) -> Callable[..., Iterator[pd.DataFrame]]:
    """Per-amount state for applyInPandasWithState: recent event times (seconds)."""

    def fn(
        key: tuple[Any, ...], pdfs: Iterator[pd.DataFrame], state: Any
    ) -> Iterator[pd.DataFrame]:
        if state.hasTimedOut:
            state.remove()
            return
        pdf = pd.concat(list(pdfs), ignore_index=True)
        if pdf.empty:
            return
        pdf = pdf.sort_values("event_time", kind="mergesort").reset_index(drop=True)
        previous = list(state.get[0]) if state.exists else []
        times = epoch_seconds(pdf["event_time"]).tolist()
        counts, keep = repeat_counts_for_group(previous, times, window_s)
        state.update((keep,))
        state.setTimeoutTimestamp(int((max(keep) + window_s) * 1000))
        yield pdf.assign(repeat_count=counts).drop(columns=["amount_cents"])

    return fn


def score_fn(model_dir: str) -> Callable[[Iterator[pd.DataFrame]], Iterator[pd.DataFrame]]:
    def fn(batches: Iterator[pd.DataFrame]) -> Iterator[pd.DataFrame]:
        bundle = cached_bundle(model_dir)
        for pdf in batches:
            yield alerts_to_kafka_rows(score_alerts(bundle, pdf))

    return fn


def build_alerts(parsed: Any, model_dir: str) -> Any:
    """card-txns rows (+ ``produced_at``) -> ``key``/``value`` alert rows. Kafka-free, so the
    smoke test can drive it from a file stream."""
    from pyspark.sql import functions as F
    from pyspark.sql.streaming.state import GroupStateTimeout
    from pyspark.sql.types import IntegerType, StructField, StructType

    spark_cfg = load_constants()["spark"]
    window_s = float(load_constants()["thresholds"]["fraud"]["repeat_window_s"])
    with_cents = parsed.withWatermark("event_time", spark_cfg["watermark"]).withColumn(
        "amount_cents", F.round(F.col("amount") * 100).cast("long")
    )
    out_schema = StructType(
        [f for f in parsed.schema.fields] + [StructField("repeat_count", IntegerType())]
    )
    counted = with_cents.groupBy("amount_cents").applyInPandasWithState(
        repeat_state_fn(window_s),
        outputStructType=out_schema,
        stateStructType="times array<double>",
        outputMode="append",
        timeoutConf=GroupStateTimeout.EventTimeTimeout,
    )
    return counted.mapInPandas(score_fn(model_dir), ALERT_SCHEMA)


def read_card_txns(spark: Any, starting_offsets: str) -> Any:
    from pyspark.sql import functions as F

    from stream.common.kafka_conf import kafka_client_conf

    const = load_constants()
    raw = (
        spark.readStream.format("kafka")
        .options(**kafka_client_conf("spark"))
        .option("subscribe", const["topics"]["card_txns"])
        .option("startingOffsets", starting_offsets)
        .option("maxOffsetsPerTrigger", str(const["spark"]["max_offsets_per_trigger"]))
        .option("failOnDataLoss", "false")
        .load()
    )
    return raw.select(
        F.from_json(F.col("value").cast("string"), card_schema()).alias("m"),
        F.col("timestamp").alias("produced_at"),
    ).select("m.*", "produced_at")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--starting-offsets", default="latest", choices=["latest", "earliest"])
    parser.add_argument(
        "--checkpoint", default=os.environ.get("SPARK_CHECKPOINT_DIR") or str(DEFAULT_CHECKPOINT)
    )
    parser.add_argument(
        "--model", default=os.environ.get("FRAUD_MODEL_DIR") or str(DEFAULT_MODEL_DIR)
    )
    args = parser.parse_args(argv)

    from stream.common.kafka_conf import kafka_client_conf

    const = load_constants()
    spark = spark_session()
    spark.sparkContext.setLogLevel("WARN")
    model_dir = str(Path(args.model).resolve())
    cached_bundle(model_dir)  # fail fast on a missing or mismatched model
    alerts = build_alerts(read_card_txns(spark, args.starting_offsets), model_dir)
    query = (
        alerts.writeStream.format("kafka")
        .options(**kafka_client_conf("spark"))
        .option("topic", const["topics"]["alerts"])
        .option("checkpointLocation", str(Path(args.checkpoint) / "alerts"))
        .trigger(processingTime=const["spark"]["trigger_interval"])
        .queryName("fraud-alerts")
        .start()
    )
    print(f"fraud lane running: checkpoint={args.checkpoint} model={model_dir}", flush=True)
    query.awaitTermination()


if __name__ == "__main__":
    main()
