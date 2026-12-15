# BUILD-PLAN: how Claude Code builds v3

This is your job description for this repo. Read it at the start of every session, together with
`CLAUDE.md` (rules), `SPEC.md` (scope) and `BUILD.md` (file map and release steps). If this file and
`SPEC.md` disagree, `SPEC.md` wins and you tell me.

---

## 1. Your job in one paragraph

Build **v3 of `hpk369/bank-platform`**: a fraud-and-AML streaming platform that replays **real public
datasets** (ULB credit-card fraud, Elliptic Bitcoin AML) through **real Kafka** (Aiven free tier) and
**real Spark Structured Streaming** (a Google Cloud VM), scores every event with rules + LightGBM,
puts alerts into **one analyst case queue** (FastAPI console on a Hugging Face Space, cases in Aiven
Postgres), and lets a visitor **generate case notes live** with an open-source LLM on a ZeroGPU Space,
followed by a **deterministic faithfulness check** on every note. It is a portfolio demo for
Customer Engineer / support-engineer roles: honest metrics, clear operations story, no shortcuts that
a reviewer would catch.

## 2. How we work

- **One block per session** (section 7). Start by reading the Status table (section 8), say which
  block you're on and what you'll do, then build.
- **Stop at the gate.** When your part of a block is done, run the tests, show me the gate checklist,
  and list the 🧑 steps I need to do. Don't start the next block until I say the gate passed.
- **🧑 steps are mine**: sign-ups, secrets, running things against live services, cloud consoles,
  pushing. Write the scripts and exact commands; I run them. Never run anything that talks to
  Aiven, Google Cloud, Kaggle or Hugging Face yourself.
- **Dependencies named in this file are approved**; add them without asking. Ask only before adding
  anything not named here, and before any design choice that isn't written here. Note design choices so I can turn them into ADRs.
- **Commit** on `v3` (or a short branch off it) with conventional commit messages. Never push.
  Use the changelog skill when a block is finished and show me the entry first.
- **Update section 8** (Status) at the end of every block in the same commit.
- If a block gets stuck, say so early and propose its **cut line** instead of working around it.
- I'm strong in Python, Spark, Kafka and SQL, less so in Linux admin: explain shell/systemd steps
  in plain words when you hand them to me.

## 3. Non-negotiables

1. **Labels never reach the scoring jobs.** Stream files and Kafka messages carry no label field.
   Labels live only in `labels/*.parquet` side tables read by the evaluator. A test enforces this.
2. **No label-as-rule.** The old v2 `DATASET_FRAUD` rule (and PaySim's `BALANCE_DRAIN`) do not exist here.
3. **Real data only, honestly described.** "Real data, replayed timing, no real customers affected."
   PCA features (`V1–V28`) are described only relatively ("lower than 99.9% of legitimate
   transactions in training"), never given invented meanings.
4. **No accusations.** Say "flagged" / "labelled illicit in the dataset". Never "is fraudulent",
   "criminal", "guilty", "laundered". Show hashes truncated.
5. **Notes are grounded.** The LLM sees only the case's evidence JSON. Every number, amount,
   percentile, ID and hash prefix in a note must appear in the evidence; every red flag cites an
   evidence ID `[E#]`. If grounding fails, fix the prompt, never loosen the checker.
6. **Measured numbers only** in the README and on the page (from the running stack or a committed
   scorecard). No throughput claims we didn't measure.
7. **No secrets in the repo.** Only variable names in `.env.example`. Tests never touch live services.
8. **No free-text input from visitors**, and nothing a visitor does persists for other visitors.

## 4. Environment (already set up by me)

| Piece | Where | Details you need |
| --- | --- | --- |
| Kafka | Aiven free tier, service `p3-kafka` | SASL_SSL, mechanism `SCRAM-SHA-256` (fallback `SCRAM-SHA-512`), user `avnadmin`, CA file. Max **5 topics × 2 partitions**, ~250 KiB/s throughput cap, no Kafka Connect, powers off after ~24 h without traffic |
| Topics (exist) | Aiven | `card-txns`, `chain-txns`, `alerts`, `case-events`, `ops-heartbeat` |
| Case store | Aiven free Postgres, service `p3-postgres` | `DATABASE_URL` (`postgres://…?sslmode=require`); small; may power off when idle |
| Workers | Google Cloud VM `p3-workers`, zone `northamerica-northeast2-a` | `e2-standard-2` (2 vCPU / 8 GB, x86_64), Ubuntu 22.04, outbound only. Paid from trial credit. Resize option: `e2-highmem-2` (16 GB) |
| Console | HF Docker Space `fincrime-console` | CPU Basic, port 7860, disk not persistent, sleeps after 48 h idle |
| Case-notes LLM | HF Gradio Space `fincrime-notes` | ZeroGPU (Gradio SDK only), called **from the visitor's browser** with `@gradio/client` |
| Data / models | HF dataset repo `fincrime-data` (private), model repo `fincrime-models` | Artifacts go here, never into git |
| Dev machine | My Mac (Apple silicon, 8 GB RAM) | uv, Java 17, Docker Desktop, pre-commit. Keep local Spark at `local[2]`, driver ≤ 2 GB |

Secrets live outside the repo (`~/secrets/p3/`, `~/.kaggle/access_token`). Env var names:
`KAFKA_BOOTSTRAP`, `KAFKA_AUTH` (`plaintext` | `sasl` | `cert`), `KAFKA_SASL_MECHANISM`,
`KAFKA_USER`, `KAFKA_PASSWORD`, `KAFKA_CA_PEM_PATH` (or `KAFKA_CA_PEM` contents on the Space),
`DATABASE_URL`, `HF_TOKEN`, `HF_DATASET_REPO`, `HF_MODEL_REPO`, `NOTES_SPACE_ID`, `KAGGLE_API_TOKEN`.

## 5. Architecture

```mermaid
flowchart LR
    subgraph GCE["Google Cloud VM p3-workers"]
        RP["stream/replayer.py"]
        SF["stream/spark_fraud.py"]
        SA["stream/spark_aml.py"]
        EV["eval/evaluator.py"]
    end
    subgraph AIV["Aiven"]
        T1[(card-txns)] --- T2[(chain-txns)] --- T3[(alerts)] --- T4[(case-events)] --- T5[(ops-heartbeat)]
        PG[("Postgres: cases, dispositions, notes")]
    end
    HUB["HF Hub: fincrime-data, fincrime-models"] --> RP & SF & SA
    RP --> T1 & T2
    T1 --> SF --> T3
    T2 --> SA --> T3
    T3 --> APP["HF Space fincrime-console<br/>FastAPI + static UI"]
    APP --> PG
    B(["Visitor browser"]) --> APP
    B -->|evidence JSON| LLM["HF Space fincrime-notes<br/>ZeroGPU"]
    B -->|note| APP
```

Local development uses `docker-compose.dev.yml` (single-node KRaft Kafka + Postgres) with
`KAFKA_AUTH=plaintext`, so nothing waits on cloud accounts.

## 6. Data contracts and splits

**Datasets**
| Lane | Dataset | Facts to assert in `data/checks.py` |
| --- | --- | --- |
| Fraud | Kaggle `mlg-ulb/creditcardfraud` (`creditcard.csv`) | 284,807 rows, 492 fraud; columns `Time`, `V1–V28`, `Amount`, `Class` |
| AML | Kaggle `ellipticco/elliptic-data-set` (features, classes, edgelist) | 203,769 txns, 234,355 edges, 49 time steps; 4,545 illicit, 42,019 licit, rest unknown |

Kaggle CLI needs `kaggle>=1.8` **and `six`** (kaggle imports it without declaring it).

**Splits (fixed, so nothing leaks)**
- ULB: sort by `Time`; first 70% train, next 10% validation, last 20% replay/test. Only the replay slice is streamed.
- Elliptic: time steps 1–34 train, 35–49 replay/test (the split of the original Elliptic paper). Only replay steps are streamed. Graph features are computed **in time order using only edges and labels revealed up to that step**.

**`card-txns` message**: `event_id`, `event_time` (replay clock), `source_time_s`, `amount`,
`v1..v28`, `replay_run_id`, `dataset="ulb-ccfraud"`. No label.
**`chain-txns` message**: `event_id` (Elliptic txId), `time_step`, `replay_run_id`,
`dataset="elliptic"`; features joined in Spark from Parquet by `event_id` (keeps messages small). No label.
**`alerts` message**: `event_id` (key), `lane`, `score`, `threshold`, `rules[]`, `drivers[3]`,
`evidence` (JSON with evidence IDs `E1..En`), `produced_at`, `scored_at`.
**Size budget**: keep replay under ~150 msg/s to stay inside the Aiven cap with headroom.

## 7. Blocks

Priorities: **P0** blocks make a complete demo on their own; **P1** blocks make it stronger.
Cut order if stuck: Block 5 (AML) first, then Block 7's custom domain, then Block 6's live
scoreboard panel. Never cut the faithfulness check or the labels rule.

### Block 0 · Skeleton + local Kafka (P0)
- `pyproject.toml` for uv, Python 3.12: ruff, mypy, pytest; deps confluent-kafka, pyspark 3.5,
  pandas, pyarrow, lightgbm, shap, fastapi, uvicorn, psycopg, pyyaml, huggingface_hub,
  kaggle>=1.8, six (approved).
- `config/constants.yaml` (topics, replay speed, thresholds as placeholders);
  `config/contracts/card-txns.yaml`, `chain-txns.yaml`, `alerts.yaml` from section 6.
- `stream/common/kafka_conf.py`: one function building client config from env for
  `KAFKA_AUTH=plaintext|sasl|cert`, for both confluent-kafka and Spark option names
  (Spark: `kafka.security.protocol=SASL_SSL`, `kafka.sasl.mechanism`, `kafka.sasl.jaas.config`
  with `ScramLoginModule`, `kafka.ssl.truststore.type=PEM`, `kafka.ssl.truststore.location`).
  Update `.env.example`.
- `docker-compose.dev.yml` (official `apache/kafka` single-node KRaft + Postgres), `Makefile` with `dev-up` / `dev-down`.
- Tests for `kafka_conf`.
- **Gate:** `make dev-up` works, `uv run pytest` passes, lint clean.

### Block 1 · Real data (P0)
- `data/download.py` (Kaggle API, sha256 into `data/manifest.json`), `data/prepare_ulb.py`,
  `data/prepare_elliptic.py` (with time-ordered graph features: in/out degree, 2-hop reach,
  hops to nearest known-illicit node within 3, share of illicit neighbours), `data/checks.py`,
  `data/DATA_CARD.md` skeleton (source, licence placeholder, citation, what's real, caveats),
  `scripts/publish_data.py` (HF dataset repo).
- Outputs: `data/out/*.parquet` (stream files, no labels), `labels/*.parquet`. All gitignored.
- Tiny fixtures in `tests/fixtures/`. **Don't run the download**; I will.
- **Gate:** `checks.py` prints PASS for every count; no label columns in stream files.
- **Cut line:** Elliptic prep stuck → continue with ULB; AML returns in Block 5.

### Block 2 · Fraud lane locally (P0) + notes Space (P0, parallel worktree)
**2A (main folder):**
- `models/train_fraud.py`: LightGBM on log(Amount), V1–V28, hour-of-day; class weights;
  isotonic calibration on validation; threshold on validation at 0.1% FPR; save model, ONNX,
  feature percentiles to `models/artifacts/`.
- `models/evaluate_fraud.py` → `eval/results/fraud_scorecard.md`: PR-AUC, recall at 0.1% FPR,
  precision at threshold, alerts per 10k — for rules-only / model-only / combined, on the replay slice.
- `stream/replayer.py`: Parquet → Kafka at event-time pace ÷ `SPEED`; loops with a new
  `replay_run_id`; heartbeat to `ops-heartbeat`.
- `stream/spark_fraud.py`: `local[2]`, `ProcessingTime("2 seconds")`, checkpoint dir from env,
  `maxOffsetsPerTrigger`; rules `HIGH_AMOUNT` (above train 99.9th pct), `BURST` (≥ N txns in a
  60 s event-time window), `MODEL_HIGH`; pandas-UDF scoring + top-3 SHAP drivers worded via
  `explain/feature_notes.yaml`; evidence JSON with IDs; write `alerts` keyed by `event_id`.
- Tests: replayer pacing, rules, evidence shape, **no label fields**. `make run-fraud-local`.

**2B (worktree `../p3-notes`, branch `v3-notes`):**
- `notes/faithfulness.py` → `{grounded, issues[]}` per section 3 rule 5, plus banned phrases. Thorough tests.
- `notes_space/app.py` (Gradio, `import spaces`, `@spaces.GPU(duration=60)`): input = evidence JSON
  only; fixed template **Summary (≤ 40 words) / Red flags with [E#] / What's unknown /
  Recommended next step**; ungated open model (Qwen3-8B or Qwen2.5-7B-Instruct), temperature 0.2,
  max 350 tokens, pinned revision; `requirements.txt`, README front-matter.
- `eval/notes_golden.jsonl` (10 fraud cases from fixtures, with must-mention / must-not-say),
  `eval/run_notes_eval.py` (gradio_client; I run it).

- **Gate:** model beats rules on PR-AUC (`fraud_scorecard.md` committed); the notes Space returns a
  note for a sample case. (The alerts-flow check moved to the Block 3 gate on the VM; Claude rehearsed
  `card-txns` → `alerts` on local Kafka in the cloud session.)
- **Cut line:** SHAP too slow → compute drivers only for rows at or above the threshold.

### Block 3 · Cloud wiring + console v1 (P0)
- `infra/aiven/README.md` (topics already exist; document them).
- `infra/gcp/create_vm.sh` (the gcloud command, for rebuilds), `infra/gcp/bootstrap.sh`
  (Ubuntu 22.04 x86_64: Java 17, uv, 4 GB swap, clone branch v3, `/data/checkpoints`,
  `/etc/p3.env` mode 600, idempotent), systemd units `p3-replayer`, `p3-spark-fraud`
  (3 GB cap per Spark job, replayer 512 MB, restart on failure).
- `space/`: FastAPI on 7860, Dockerfile, HF front-matter (`sdk: docker`, `app_port: 7860`);
  background consumer on `alerts` + `ops-heartbeat` → idempotent upsert into Postgres; routes
  `/`, `/api/cases`, `/api/cases/{id}`, `/api/health`, SSE for new cases; static black-and-white UI,
  lane badges. `scripts/deploy_space.sh`.
- Tests with fakes (no Kafka/Postgres).
- **Gate (mine, on my phone):** on the VM, alerts flow `card-txns` → `alerts` with 3 drivers each
  (`tail-alerts` PASS against Aiven); fraud cases arrive on the Space; health dot green, heartbeat < 30 s.

### Block 4 · Case page + live notes (P0)
- Case page: evidence card (score, rules, drivers, raw fields with evidence IDs); dispositions
  close / escalate / draft SAR per `session_id` cookie, never shared.
- "Generate case notes": **browser** calls `fincrime-notes` via `@gradio/client` (jsDelivr) with
  the evidence JSON from `/api/cases/{id}`; POST the note to `/api/notes/check` (faithfulness);
  show ✓ grounded or ⚠ with the claim highlighted; one automatic retry listing bad claims.
- Caps: 5 notes per session, 200/hour global (Postgres). On Space error: "Notes unavailable right
  now; the evidence above is complete." Store notes + check results.
- **Gate:** 10/10 golden fraud notes grounded; notes work from my phone in incognito.

### Block 5 · AML lane (P1)
- `models/train_aml.py` (LightGBM on Elliptic + graph features, steps 1–34, unknown excluded),
  `models/evaluate_aml.py` → `eval/results/aml_scorecard.md` incl. per-step recall for 35–49
  (show the known late-period drop, don't hide it).
- Replayer second source: one time step per 60 s to `chain-txns`, shuffled within a step (say so on the page).
- `stream/spark_aml.py`: score + rules `NEAR_ILLICIT` (≤ 2 hops), `FAN_OUT`, `FAN_IN`; evidence
  includes the 2-hop subgraph (≤ 50 nodes) with labels as known at that step; unit `p3-spark-aml`.
- Console: AML badge, `space/static/graph.js` (no heavy framework), truncated hashes.
- 5 AML golden cases.
- **Gate:** AML cases next to fraud cases with a working graph; 5/5 AML notes grounded.
- **Cut line:** stuck → stop the AML unit and ship without it.

### Block 6 · Soak review + evaluation (P1)
- Runs after I've left the pipeline running for a few hours. I bring you anything the soak review found; fix that first.
- `eval/evaluator.py` (unit `p3-evaluator`): rolling precision/recall per lane into Postgres;
  console scoreboard rules / model / combined.
- `make eval` regenerates fraud, AML, notes scorecards + `eval/results/pipeline.md`
  (msgs/s, end-to-end p50/p95 produce → case insert, lag).
- **Gate:** soak clean (or fixed), Spark restart without duplicate alerts, scorecards committed.

### Block 7 · Hardening (P1)
- Warm-up screen until Kafka + Postgres checks pass; "Stream paused" banner when the heartbeat is
  older than 30 s (queue, dispositions and notes keep working from Postgres); IP rate limit on
  `/api/*`, request size caps, CSP header; health panel (broker, lag per topic, batch duration,
  replay position, throughput vs Aiven cap). Run the `security-reviewer` subagent; fix findings.
- **Gate:** stopping the replayer shows the banner within 30 s; no open high findings.

### Block 8 · Docs (P1)
- README (pitch, live link, 60-second path, data + licences, architecture, run locally, hosting and
  why, evaluation, limits and controls, troubleshooting), `docs/runbook.md` (heartbeat stale, lag
  growing, Spark OOM, Aiven powered off, notes Space down: symptom / check / fix),
  `docs/integration-guide.md` (contracts; how a bank plugs in its own stream), ADRs 0001 real data
  only, 0002 hosting split, 0003 labels never used as rules, 0004 browser-side ZeroGPU + faithfulness
  check. Changelog. CI green.
- **Gate:** CI green on `v3`; no README placeholders except the video link.

### Block 9 · Release decision (mine)
I run the 60-second path on my phone, then decide whether to move `main` to v3 (steps in `BUILD.md`).
Never touch `main` or `Kafka-and-Spark-upgrade` yourself.

**Later (out of scope now):** GitHub Pages recorded replay, Elliptic++ wallets, drift panel, CPU
fallback model for notes, full 20 + 10 golden set, "break something" drill, video, blog posts.

## 8. Status

Update this table at the end of every block (same commit).

| Block | State | Notes |
| --- | --- | --- |
| 🧑 Accounts + tools | done | Google Cloud VM `p3-workers`; Aiven Kafka (SASL, 5 topics) + Postgres; Kaggle token; HF Spaces `fincrime-console` + `fincrime-notes`, repos `fincrime-data` + `fincrime-models`, token; Mac tools (uv, Java 17, Docker, pre-commit); `v3` pushed |
| 0 | done | `pyproject.toml` + `uv.lock` (Python 3.12), `config/` constants + 3 contracts, `stream/common/kafka_conf.py` (plaintext/sasl/cert × confluent/spark), `.env.example`, `docker-compose.dev.yml` (apache/kafka 3.9.0 KRaft + postgres 16, 5 topics × 2 partitions), `Makefile`. 61 tests pass, ruff + mypy clean. `make dev-up` and a local produce/consume round-trip verified in the cloud session |
| 1 | done | Download, prepare, checks, data card, publish. Gate passed on real data (all checks PASS); prepared files on the private HF dataset repo; `data/manifest.json` committed |
| 2A | done | `stream/fraud_scoring.py` (features, bundle, TreeSHAP drivers, rules, evidence), `models/train_fraud.py`, `models/evaluate_fraud.py`, `stream/replayer.py`, `stream/spark_fraud.py`, `stream/tail_alerts.py`, `explain/feature_notes.yaml`, `make train-fraud / eval-fraud / run-fraud-local / tail-alerts`. 145 tests pass (Spark end-to-end on Java 17), ruff + mypy clean. Rehearsed on local Kafka with synthetic data: replayer → Spark → alerts, 15/15 alerts with 3 drivers. Gate passed on your Mac: real model trained, scorecard written (commit `eval/results/fraud_scorecard.md` from the Mac); the alerts-flow check moved to Block 3 |
| 2B | done | Branch `v3-notes` (worktree `../p3-notes`): `notes/faithfulness.py` (template, citations, numbers, identifiers, rules, banned phrases; 48 tests incl. 2A evidence), `notes_space/` (Gradio ZeroGPU app, `prompt.md`, `prompt.py` validation, requirements, README front-matter), `eval/make_notes_golden.py` (10 real replay cases, no labels), `eval/run_notes_eval.py` (one retry with issues → `notes_scorecard.md`), `make notes-*` / `deploy-notes-space`. 219 tests pass. Gate passed: Space deployed, sample note returned (after the transformers 5 fix, `cf28d21`). `notes-golden`/`notes-eval` wait for real alerts from the VM |
| 3 | done (awaiting your gate run) | `scripts/publish_model.py` (Mac → private `HF_MODEL_REPO`), `scripts/fetch_artifacts.py` (VM: model + replay file, never labels), `infra/gcp/` (`create_vm.sh`, idempotent `bootstrap.sh`, `p3.env.example`, `p3-run`, units `p3-replayer` 512 MB / `p3-spark-fraud` 3 GB, restart on failure), `infra/aiven/README.md`, `space/` console (contract-checked consumer → Postgres upsert by `event_id`, `/`, `/api/cases`, `/api/cases/{id}`, `/api/health`, `/api/stream` SSE, black-and-white UI with lane badges, Dockerfile, front-matter), `scripts/build_space.py` + `deploy_space.sh`, `make publish-model / console-local / deploy-console`, CI on pushes to `v3`. 270 tests pass (Spark end-to-end on Java 17), ruff + mypy clean. `PgStore` rehearsed on a real Postgres 16 (replayed alerts make 0 new cases); UI checked in a browser at desktop and phone size. VM and Spaces not touched (yours) |
| 4 | not started | |
| 5 | not started | |
| 6 | not started | |
| 7 | not started | |
| 8 | not started | |
| 9 | — | my decision |

## 9. Decisions log

Short entries, newest last. Turn the important ones into ADRs in Block 8.

- v3 is a fresh orphan branch from `ce-portfolio-template`; v2 stays on `main` until release (resume links the repo).
- Real public datasets only (ULB, Elliptic); synthetic PaySim / IBM AML and IEEE-CIS hosting are out.
- Hosting: Aiven free Kafka + Postgres, Google Cloud `e2-standard-2` for workers (Oracle dropped: capacity, ARM, account risk), HF Spaces for console and notes.
- Aiven auth: SASL/SCRAM over SSL with the CA file (not client certificates).
- Case notes generated live; browser calls ZeroGPU so GPU time counts against the visitor; deterministic faithfulness check.
- Databricks Free Edition only for optional offline training, never streaming.
- Block 0: messages are UTF-8 JSON; replay default 100 msg/s (a ~700-byte card message at 150 msg/s is close to the 125 KiB/s inbound cap).
- Block 0: `KAFKA_AUTH=cert` kept, with new names `KAFKA_CLIENT_CERT_PATH` / `KAFKA_CLIENT_KEY_PATH`; Spark needs both to point at one combined PEM (Java PEM keystore). Spark needs `KAFKA_CA_PEM_PATH`; inline `KAFKA_CA_PEM` is confluent-kafka only.
- Block 0: `KAFKA_AUTH` defaults to `plaintext` when unset (local dev); config errors name variables, never values.
- Block 0: local Kafka has topic auto-create off and a `kafka-init` step that creates the same 5 topics × 2 partitions as Aiven.
- Block 0: contracts list `forbidden_fields` (label names); `tests/test_config.py` fails if a contract field matches one.
- Block 0: template tooling (`.claude/`, `tests/test_changelog*.py`) is excluded from ruff and mypy; it keeps its own unittest job in CI.
- Block 1: Elliptic edges only join same-step transactions, so the plan's label-based graph features (hops to nearest known-illicit, share of illicit neighbours) would need same-step test labels and break rule 1. Built only label-free ones: in/out degree, 2-hop reach (undirected, out, in). An edge is revealed at the later step of its endpoints; a node uses only edges revealed by its own step. `data.checks` fails if any edge crosses steps. Block 5's `NEAR_ILLICIT` rule and "labels as known at that step" in the subgraph need rework (e.g. near a node the model flagged in the same step).
- Block 1: ULB `event_id` = `ulb-<row number in creditcard.csv>` (traceable to source); stable sort by `Time`; split sizes computed with exact decimals (float maths moved a row).
- Block 1: ULB train/valid files hold features only; labels for training and evaluation live in `labels/ulb_labels.parquet` (`event_id`, `split`, `label`). Elliptic label side table holds `illicit` / `licit` / `unknown` strings.
- Block 1: `elliptic_features.parquet` has all 49 steps (Spark joins by `event_id`; training uses 1–34); `elliptic_replay.parquet` is only `event_id`, `time_step` for 35–49, sorted (shuffling within a step is the replayer's job in Block 5). Feature columns named `local_1..93`, `agg_1..72`.
- Block 1: test fixtures are synthetic rows shaped like the real files (no real rows in git), regenerated by `tests/fixtures/make_fixtures.py`.
- Block 1: `publish_data.py` refuses a public HF repo and refuses if `data.checks` fails, because licences for re-hosting are still open.
- Block 1: pandas treated as untyped in mypy instead of adding `pandas-stubs` (a new dependency).
- Block 2A: no ONNX export (needs unapproved `onnxmltools`/`onnx`, nothing reads it). The bundle is `fraud_model.txt` (LightGBM text) + `fraud_meta.json` (isotonic points, thresholds, rule cuts, legit quantiles); no pickles.
- Block 2A: `scikit-learn` declared directly (already installed via `shap`) for isotonic calibration and PR-AUC.
- Block 2A: drivers use LightGBM's built-in TreeSHAP (`pred_contrib=True`), top 3 by absolute contribution in log-odds; `shap` stays installed but unused for now.
- Block 2A: BURST replaced by `REPEAT_AMOUNT` (ULB has no card ID): the same amount to the cent at least N times in 60 s of dataset time, a card-testing style heuristic. N = smallest of 3,4,5,6,8,10 that fires on ≤ 0.1% of validation rows. In Spark it is `applyInPandasWithState` keyed by amount in cents, so state survives restarts via the checkpoint.
- Block 2A: `HIGH_AMOUNT` cut = 99.9th percentile of all training amounts (label-free). Hour of day is on the dataset clock (hours since the first transaction, mod 24), not local time; worded that way.
- Block 2A: `event_time` = run anchor + original offset, so event-time windows are real dataset seconds at any `SPEED`; wall pacing divides by `SPEED` and is capped at `max_msgs_per_s`. Next loop's anchor ≥ previous run's last event_time + 1 s. `produced_at` = Kafka record timestamp (no contract change).
- Block 2A: alerts fire when any rule fires (MODEL_HIGH, HIGH_AMOUNT, REPEAT_AMOUNT). Evidence items `E1..En`: score, one per fired rule, 3 drivers, amount, dataset time, dataset context. Driver field `display_name` (not `label`, which is a forbidden name). Percentile wording is a lower bound at 0.1% resolution.
- Block 2A: added `config/contracts/ops-heartbeat.yaml` (the console reads it in Block 3) and env names `FRAUD_MODEL_DIR`, `SPARK_CHECKPOINT_DIR`.
- Block 2A: pyspark 3.5 compatibility: `setuptools` added (Python 3.12 has no `distutils`; approved), `pyarrow<26` (26 breaks the stateful operator's offsets), Java 11/17 only (Java 21 breaks Arrow; the job checks and says so). Spark 3.5 reads microsecond Parquet timestamps, not nanoseconds.
- Block 2A: golden notes cases will come from real replay alerts (`eval/make_notes_golden.py`, you run it), not the synthetic fixtures.
- Block 2B: notes model `Qwen/Qwen2.5-7B-Instruct` (Apache-2.0, ungated, no thinking mode to switch off), pinned by the Space variable `NOTES_MODEL_REVISION` (the app refuses to start without it); temperature 0.2, top_p 0.9, max 350 new tokens.
- Block 2B: the Space sees only each evidence item's `id` and `text` plus `case_id` and `lane`; input is validated (version 1, ≤ 60 items, ≤ 400 chars each, ≤ 20 KB) and anything else is rejected. Open risk for Block 7: anyone can call the Space API with made-up "evidence" text, so it can still be used as a general LLM within those caps. Option: the console signs evidence (HMAC) and the Space verifies it.
- Block 2B: faithfulness numbers are compared as decimals (0.930 = 0.93, 0.93 ≠ 0.934) and signs must match; a hyphen inside "3-5" is not a minus sign. Identifiers with a digit (V14, ulb-…, hash prefixes) must appear in the evidence; 16+ hex characters is an untruncated hash. Rule names in a note must have fired. Banned: fraudulent, fraudster, "is fraud", commit*, criminal, crime, guilty, launder*, stolen, thief, scam, perpetrator, confirmed, proven, definitely. "Recommended next step" may not contain numbers (the prompt says so; the checker treats any number not in evidence as an issue).
- Block 2B: the retry sends the checker's issues (code, claim, detail) back to the Space once; the eval runner does the same as the console will.
- Block 2 gate: the local Spark run on the Mac is dropped (Mac setup cost: libomp, stale `SPARK_HOME`, Java); the alerts-flow check moves to the Block 3 gate on the VM against Aiven. Train/eval and the notes Space stay in Block 2. Open for Block 3: how the model reaches the VM (retrain there from the private HF dataset, or upload `models/artifacts/` to `HF_MODEL_REPO`).
- Block 2B: golden cases are picked without labels (2 REPEAT_AMOUNT, 2 HIGH_AMOUNT, 2 multi-rule, then highest scores) and carry must-mention (score, amount), must-cite (fired rules' evidence IDs) and must-not-say lists.
- Block 3: the model reaches the VM through the private HF model repo (`fraud/fraud_model.txt`, `fraud/fraud_meta.json`, uploaded from the Mac by `scripts/publish_model.py`, which refuses a public repo); the VM downloads it and `out/ulb_replay.parquet` with `scripts/fetch_artifacts.py`. Labels are never downloaded to the VM. Files are replaced atomically.
- Block 3: VM layout: code `/opt/p3` (branch `v3`, reset to origin on every bootstrap), system user `p3` (no login shell), data `/data/{models/fraud,out,checkpoints/fraud}`, settings `/etc/p3.env` (root, 600), Kafka CA `/etc/p3/ca.pem` (root:p3, 640). `bootstrap.sh` doubles as the deploy command: it starts the services only when `/etc/p3.env` is filled in and the CA file exists, and it never prints values. uv installer pinned to 0.11.32.
- Block 3: systemd: `Restart=on-failure`, `RestartSec=15`, no start limit (so services wait out an Aiven power-off), `ProtectSystem=full`, `PrivateTmp`, `NoNewPrivileges`. Spark driver heap 1g via the new `SPARK_DRIVER_MEMORY` (Python workers share the 3 GB cap); `--starting-offsets latest` applies only before a checkpoint exists. Replay pace `REPLAY_SPEED=20` (~10 h slice in ~30 min, ~30 msgs/s, inside the Aiven cap).
- Block 3: console Postgres schema: `cases` (one row per `event_id`; upsert; the full alert in `jsonb`; `xmax = 0` tells a new case from a re-delivery, and only new cases go to SSE) and `heartbeats` (latest per source; an older heartbeat never overwrites a newer one). The console creates the tables on start.
- Block 3: console consumer group `fincrime-console`, `auto.offset.reset=earliest`, offsets committed only after a message is stored; while Postgres is down it retries the same message (1 s doubling to 30 s) instead of skipping. Messages are untrusted input: contract fields and types, lane enum, score 0–1, rule-name pattern, 3 drivers citing existing evidence IDs, ≤ 60 evidence items of ≤ 400 chars, ≤ 64 KB, no label-like keys anywhere; rejected messages are logged by reason (no content) and committed so they can't block the queue.
- Block 3: health: `ok` = Postgres reachable + Kafka polled in the last 30 s without error + newest heartbeat ≤ 30 s old; `degraded` = Postgres up, something else not; `down` = Postgres unreachable. Without `DATABASE_URL` the console keeps cases in memory (local try-out only); without `KAFKA_BOOTSTRAP` it runs without a consumer.
- Block 3: the Space image installs only `space/requirements.txt` (FastAPI, Starlette, uvicorn, psycopg, confluent-kafka, PyYAML, pinned to `uv.lock`; a test checks the pins) and gets only `space/`, `stream/common/kafka_conf.py` and `config/` (staged by `scripts/build_space.py`). One uvicorn worker, because the consumer thread and the SSE fan-out live in that process. SSE: max 200 connections, 100 queued cases each (oldest dropped), keep-alive every 15 s.
- Block 3: new env names `SPARK_DRIVER_MEMORY`, `REPLAY_DIR`, `REPLAY_SPEED`, `CONSOLE_SPACE_ID`. CI now also runs on pushes to `v3`.
