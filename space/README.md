---
title: fincrime-console
emoji: 🗂️
colorFrom: gray
colorTo: gray
sdk: docker
app_port: 7860
pinned: false
license: mit
short_description: Fraud & AML case queue fed by Kafka and Spark (real data)
---

# fincrime-console

Analyst console for the fraud & AML streaming demo. Alerts from the Spark jobs arrive on Kafka
(Aiven), are checked against their contract, stored as cases in Postgres (one per `event_id`),
and appear here live. The data is real public data (ULB credit-card fraud) replayed with its
original timing; no real customer is affected. "Flagged" means a rule or the model fired.

Routes: `/` (queue), `/api/cases`, `/api/cases/{id}`, `/api/health`, `/api/stream` (SSE).

Space secrets: `DATABASE_URL`, `KAFKA_BOOTSTRAP`, `KAFKA_AUTH=sasl`, `KAFKA_SASL_MECHANISM`,
`KAFKA_USER`, `KAFKA_PASSWORD`, `KAFKA_CA_PEM` (the CA file's contents).

Source: `space/` in hpk369/bank-platform (branch v3), deployed with `scripts/deploy_space.sh`.
