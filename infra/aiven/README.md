# Aiven (Kafka `p3-kafka`, Postgres `p3-postgres`)

Both services are on the Aiven **free tier** and were created by hand in the Aiven console;
nothing here creates or changes them. This file documents what the code expects.

## Kafka topics (already created, 2 partitions each)

The free tier allows at most 5 topics × 2 partitions, about 250 KiB/s, no Kafka Connect, and the
service powers off after about 24 h without traffic.

| Topic | Key | Producer | Consumers | Contract |
| --- | --- | --- | --- | --- |
| `card-txns` | `event_id` | `stream/replayer.py` (VM) | `stream/spark_fraud.py` (VM) | `config/contracts/card-txns.yaml` |
| `chain-txns` | `event_id` | replayer, AML source (Block 5) | `stream/spark_aml.py` (Block 5) | `config/contracts/chain-txns.yaml` |
| `alerts` | `event_id` | Spark fraud (and AML) jobs | console Space (`fincrime-console` group), `stream/tail_alerts.py` | `config/contracts/alerts.yaml` |
| `case-events` | — | not used yet | — | — |
| `ops-heartbeat` | `source` | replayer, every 10 s | console Space (health dot) | `config/contracts/ops-heartbeat.yaml` |

Messages are UTF-8 JSON. No message on any topic carries a label field (the contracts list the
forbidden names and the tests enforce it). Replay stays under ~150 msg/s to keep inside the cap.

## Connecting

- **Auth:** SASL_SSL, mechanism `SCRAM-SHA-256` (fallback `SCRAM-SHA-512`), user `avnadmin`.
  Env names: `KAFKA_BOOTSTRAP`, `KAFKA_AUTH=sasl`, `KAFKA_SASL_MECHANISM`, `KAFKA_USER`, `KAFKA_PASSWORD`.
- **CA certificate:** from the service's Overview page.
  - VM (Spark and confluent-kafka): a file, `KAFKA_CA_PEM_PATH=/etc/p3/ca.pem`.
  - Console Space: the file's **contents** in the secret `KAFKA_CA_PEM`.
- **Consumer groups:** `fincrime-console` (the Space; offsets are committed after each case is
  stored, so a restart resumes), `tail-alerts-<random>` (throwaway, never committed).

## Postgres

`DATABASE_URL` (`postgres://…?sslmode=require`), used only by the console Space. The console
creates its tables on start (`space/store.py`): `cases` (one row per `event_id`, upserted, so a
replayed or duplicate alert never makes a second case) and `heartbeats` (latest per source).

## When it's powered off

Free services power off when idle. Symptoms: the replayer and Spark logs show connection
retries, the console's health dot goes red. Fix: power the service on in the Aiven console; the
systemd services and the Space reconnect by themselves.
