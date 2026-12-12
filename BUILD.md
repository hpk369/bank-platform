# BUILD · Fraud & AML Streaming Platform (P3)

Upgrade of `hpk369/bank-platform`: real public datasets (ULB card fraud, Elliptic / Elliptic++ AML) replayed through real Kafka (Aiven free) and Spark Structured Streaming (Google Cloud `e2-standard-2` VM in Toronto), with an analyst console on Hugging Face and live LLM case notes.

Build brief for Claude Code: **`docs/BUILD-PLAN.md`** (blocks, gates, status). My own notes live in the Obsidian vault: `Agents/Fraud and AML Streaming Platform/` → **P3 00 - Plan Index**.

Status: **planned**. This `v3` branch starts from `ce-portfolio-template`; nothing below exists yet.

## Branches
- `v3`: this fresh codebase (orphan branch, no shared history with the old code). All P3 work happens here or on short branches off it.
- `main` and `Kafka-and-Spark-upgrade`: the current public version (linked from the resume). Untouched until release.
- **Release (Phase 09, only when the demo passes its gates):**
  1. `git tag v2-legacy main && git push origin v2-legacy`
  2. On `v3`: `git merge --allow-unrelated-histories -s ours main -m "chore: replace v2 with v3"` (keeps v2 history, keeps v3 files)
  3. `git checkout main && git merge --ff-only v3 && git push origin main` (no force-push)
  4. GitHub → Settings → Default branch → `main`

## Phases → files

| Phase | Plan note | Files (planned) | Gate |
|---|---|---|---|
| 01 | P3 01 - Accounts and Hosting Setup | `pyproject.toml`, `infra/aiven/topics.sh`, `infra/gcp/create_vm.sh`, `infra/gcp/bootstrap.sh`, `infra/gcp/*.service`, `infra/gcp/smoke_produce.py`, hello-world `space/` + `notes_space/` | Heartbeat VM → Aiven → Space; ZeroGPU hello from the browser |
| 02 | P3 02 - Real Datasets and Data Contracts | `data/download.py`, `data/prepare_ulb.py`, `data/prepare_elliptic.py`, `data/checks.py`, `data/DATA_CARD.md`, `config/contracts/*.yaml` | Counts match published figures; no labels in stream files |
| 03 | P3 03 - Kafka and Spark Streaming Pipeline | `stream/replayer.py`, `stream/spark_fraud.py`, `stream/common/kafka_conf.py`, `stream/health.py`, `config/constants.yaml`, `tests/test_replayer.py`, `tests/test_rules.py` | Fraud lane live; restart without duplicates |
| 04 | P3 04 - Fraud Detection Models and Rules | `models/train_fraud.py`, `models/evaluate_fraud.py`, `models/publish.py`, `explain/feature_notes.yaml` | Model beats rules; SHAP on every alert |
| 05 | P3 05 - Case Queue and Analyst Console | `space/app.py`, `space/db.py`, `space/static/`, `space/Dockerfile`, `tests/test_space.py` | Cases survive a Space restart |
| 06 | P3 06 - Live Case Notes with LLM | `notes_space/app.py`, `notes_space/prompt.md`, `notes/faithfulness.py`, `eval/notes_golden.jsonl`, `eval/run_notes_eval.py` | Golden notes grounded; CPU fallback works |
| 07 | P3 07 - AML Lane on Elliptic Graph | `stream/spark_aml.py`, `models/train_aml.py`, `models/evaluate_aml.py`, `space/static/graph.js` | AML cases with fund-flow view |
| 08 | P3 08 - Evaluation and Monitoring | `eval/evaluator.py`, `monitor/drift.py`, `Makefile` (`make eval`) | 4 scorecards + 3 live panels |
| 09 | P3 09 - Deployment Fallbacks and Abuse Controls | `scripts/record_replay.py`, `docs/replay/`, Pages workflow, rate limits | Custom domain; VM-down → replay; release to `main` |
| 10 | P3 10 - Reviewer Kit Video and README | `README.md`, diagrams, write-ups | Definition of done ticked |

## Target layout

```
p3/
├── config/        constants.yaml, contracts/
├── data/          download + prepare + checks, DATA_CARD.md (raw/ and out/ git-ignored)
├── stream/        replayer, spark_fraud, spark_aml, health
├── models/        train / evaluate / publish (artifacts go to the HF Hub)
├── explain/       feature_notes.yaml
├── notes/         faithfulness check
├── space/         console (FastAPI + static UI, Docker Space)
├── notes_space/   case-notes LLM (Gradio, ZeroGPU)
├── eval/          golden sets, evaluator, results/
├── monitor/       drift
├── infra/         aiven/, gcp/
├── docs/          runbook, integration guide, ADRs, diagrams; docs/replay/ for the GitHub Pages fallback
├── scripts/       live-service scripts you run yourself
└── tests/         unit tests + fixtures (tests/fixtures/, a few rows per contract)
```

Template files (CLAUDE.md, .claude/, CI, changelog tooling) come from `ce-portfolio-template`.

## Ground rules
- Labels never reach the scoring jobs; they live only in side tables for the evaluator.
- Every number on the page and in the README comes from the running stack or a committed scorecard.
- No secrets in the repo; `.env.example` lists the names only.
