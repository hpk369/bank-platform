# SPEC: Project 3 — Fraud & AML Streaming Platform (bank-platform v3)

> Anything not written here is out of scope. Phase plans: Obsidian vault,
> `Fraud and AML Streaming Platform/Plans/P3 00 - Plan Index`. File map: BUILD.md.

## Problem
Fraud and financial-crime teams have to triage alerts from streaming systems quickly and explain
each decision. Most portfolio fraud demos run on synthetic data, grade themselves with the label,
and never show the streaming stack running. This project shows real public data moving through
real Kafka and Spark, honest detection metrics, and analyst case notes an LLM writes live that
are checked against the evidence.

## Users and scenario
A reviewer (hiring manager, customer engineer, application-support lead) opens the console with
no sign-in and in 60 seconds: watches cases arrive from two lanes, opens a fraud case (score,
SHAP drivers, rules), generates case notes (✓ grounded badge), opens an AML case (2-hop fund-flow
graph), and compares rules vs model vs combined on the scoreboard.

## MVP scope
- In:
  - Fraud lane on the ULB Credit Card Fraud dataset; AML lane on Elliptic / Elliptic++
  - Replayer → Aiven Kafka (5 topics) → Spark Structured Streaming on a Google Cloud VM
  - Rules + gradient-boosted models; SHAP drivers; label-based scoring by a separate evaluator
  - Case queue and analyst console (FastAPI on a Hugging Face Docker Space, Aiven Postgres)
  - Live case notes from an open-source model on a ZeroGPU Space, called from the browser;
    deterministic faithfulness check; CPU fallback model
  - Drift, pipeline-health and labelled-performance panels
  - Recorded-replay fallback on GitHub Pages
- Out (explicitly):
  - Synthetic datasets (PaySim, IBM AML), IEEE-CIS hosting, Elliptic2, GNNs
  - Free-text prompts from visitors; any visitor action that persists for other visitors
  - Paid hosting beyond the existing Hugging Face PRO plan and the Google Cloud trial credit
  - "Break something" drill (parked)

## Architecture constraints
- Python 3.12, uv; Spark 3.5 Structured Streaming in `local[2]` on a Google Cloud `e2-standard-2`
  (2 vCPU / 8 GB, x86, Ubuntu 22.04, `northamerica-northeast2`), 3 GB per Spark job; paid from the
  $300 / 90-day trial credit (until ~Mar 7, 2027)
- Kafka: Aiven free tier, SASL_SSL, max 5 topics × 2 partitions, ~125 KiB/s each way
- Topics: `card-txns`, `chain-txns`, `alerts`, `case-events`, `ops-heartbeat`
- Web: Hugging Face Docker Space on CPU Basic (disk not persistent); cases in Aiven Postgres
- LLM: Gradio Space on ZeroGPU, open-source model, temperature ≤ 0.2; CPU fallback in the console Space
- Datasets and models published to Hugging Face Hub repos; never committed to git
- Labels only in side tables read by the evaluator

## Done when
- [ ] Console works in incognito on a phone with no sign-in
- [ ] Both lanes stream through real Kafka + Spark; health panel shows broker, lag and batch time
- [ ] Spark restart resumes from checkpoint without duplicate alerts
- [ ] Model beats rules on the replay slice (PR-AUC); rules / model / combined panel live
- [ ] Every alert shows its top 3 drivers
- [ ] 20/20 golden case notes ✓ grounded; CPU fallback works with the ZeroGPU Space paused
- [ ] Stopping the replayer switches the page to the recorded replay within 30 s
- [ ] `make eval` writes the fraud, AML, notes and pipeline scorecards

## Deliverables
1. Live demo link:
2. README with architecture diagram: README.md (generated diagrams: docs/diagrams/architecture.md)
3. ADRs: docs/adr/
4. Integration guide: docs/integration-guide.md
5. Runbook: docs/runbook.md
6. CI passing: .github/workflows/ci.yml
7. Demo video link:

## Open questions
- Licences of the ULB and Elliptic / Elliptic++ datasets (re-hosting on the Hugging Face Hub allowed?)
- Does the Aiven free Kafka service pause when idle?
- Does a browser call to the ZeroGPU Space use the visitor's quota when they're signed out?
- Custom domain name (e.g. fincrime.inkandinfra.com)
