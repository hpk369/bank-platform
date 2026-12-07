# Fraud & AML Streaming Platform

> Real public fraud and money-laundering data, replayed through Kafka and Spark into an analyst
> console where an open-source LLM writes case notes live and every note is checked against the evidence.

Part of my Customer Engineer portfolio, built from
[ce-portfolio-template](https://github.com/hpk369/ce-portfolio-template).

> [!NOTE]
> **v3 is in development on this branch.** The current public version of the Banking Transaction
> Platform is on `main`. This branch replaces it once the live demo passes its checks.

## The problem

<!-- Two or three sentences: analysts triaging streaming alerts need to see why a case was flagged
     and write it up fast; demos built on synthetic data and self-grading rules don't show that. -->

## Demo

- Live demo: <!-- link (Phase 09) -->
- Recorded replay (if the live stack is down): <!-- GitHub Pages link -->
- Video walkthrough (about 2 minutes): <!-- link -->

## Data

Real data, replayed timing, no real customers affected. Sources and licences: [data/DATA_CARD.md](data/DATA_CARD.md).

| Lane | Dataset | What's real |
| --- | --- | --- |
| Fraud | ULB Credit Card Fraud (Worldline + ULB) | European card transactions, two days in Sep 2013; features are PCA-anonymised |
| AML | Elliptic / Elliptic++ | Bitcoin transactions and wallets from the public ledger, labelled illicit / licit / unknown |

## Architecture

```mermaid
flowchart LR
  rp["Replayer<br/>(Google Cloud VM)"] --> k[("Kafka<br/>Aiven free")]
  k --> sf["Spark: fraud lane<br/>(Google Cloud VM)"]
  k --> sa["Spark: AML lane<br/>(Google Cloud VM)"]
  sf --> k
  sa --> k
  k -->|alerts| app["Console<br/>(HF Docker Space)"]
  app --> pg[("Postgres<br/>Aiven free")]
  browser["Visitor's browser"] --> app
  browser -->|case evidence| llm["Case-notes LLM<br/>(HF ZeroGPU Space)"]
```

The code-level views (components, classes, call graph) are generated on every commit:
[docs/diagrams/architecture.md](docs/diagrams/architecture.md).

## Run it locally

```bash
cp .env.example .env                  # Kafka, Postgres, Hugging Face and Kaggle variables
uv sync && uv run pytest
```

<!-- Phase 03: the docker compose command that starts a local Kafka + Spark, and what to open. -->

## Evaluation

<!-- Phase 08: links to eval/results/ fraud, AML, notes and pipeline scorecards. Measured numbers only. -->

## Key decisions

| ADR | Decision |
| --- | --- |
| [0001](docs/adr/) | <!-- e.g. real public datasets only; labels never used as rules --> |

## Docs

- [Integration guide](docs/integration-guide.md): for the customer's engineers
- [Runbook](docs/runbook.md): for whoever is on call
- [Changelog](CHANGELOG.md) and [code diagrams](docs/diagrams/architecture.md)
- [How this repo is set up](docs/template-guide.md): Claude Code rules, CI and workflow
- [BUILD.md](BUILD.md): phases and the files each one adds

## What I'd do next

<!-- Three bullets (Phase 10). -->
