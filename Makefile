# Local development shortcuts. Run `make help` for the list.
COMPOSE := docker compose -f docker-compose.dev.yml
LOCAL_KAFKA := KAFKA_BOOTSTRAP=localhost:9092 KAFKA_AUTH=plaintext
SPEED ?= 20

.PHONY: help install test lint dev-up dev-down dev-reset dev-topics dev-logs \
	data-download data-verify data-prepare data-check data-publish \
	train-fraud eval-fraud run-fraud-local tail-alerts \
	notes-golden notes-sample notes-eval deploy-notes-space \
	publish-model console-local deploy-console

help:
	@echo "install    uv sync (Python 3.12 + all deps)"
	@echo "test       uv run pytest"
	@echo "lint       ruff check, ruff format --check, mypy"
	@echo "dev-up     start local Kafka (KRaft) + Postgres, create the 5 topics, wait until healthy"
	@echo "dev-topics list the local topics"
	@echo "dev-logs   follow the local stack's logs"
	@echo "dev-down   stop the local stack (keeps data)"
	@echo "dev-reset  stop the local stack and delete its data"
	@echo "data-download  download ULB + Elliptic from Kaggle into data/raw, write data/manifest.json"
	@echo "data-verify    re-hash data/raw against data/manifest.json"
	@echo "data-prepare   build data/out/*.parquet (no labels) and labels/*.parquet"
	@echo "data-check     PASS/FAIL against the published counts and the no-labels rule"
	@echo "data-publish   upload prepared files to the private HF dataset repo (needs .env)"
	@echo "train-fraud    train the fraud model into models/artifacts/"
	@echo "eval-fraud     write eval/results/fraud_scorecard.md (rules / model / combined)"
	@echo "run-fraud-local  replayer (SPEED=$(SPEED)) + Spark fraud job against the local stack (Java 17)"
	@echo "tail-alerts    read 20 alerts from local Kafka and check each (3 drivers, no labels)"
	@echo "notes-golden   build eval/notes_golden.jsonl: 10 real replay cases (after train-fraud)"
	@echo "deploy-notes-space  upload notes_space/ to the HF Space NOTES_SPACE_ID (needs .env)"
	@echo "notes-sample   one note for tests/fixtures/evidence_fraud.json from the Space, checked"
	@echo "notes-eval     golden cases through the Space -> eval/results/notes_scorecard.md"
	@echo "publish-model  upload models/artifacts to the private HF model repo (needs .env)"
	@echo "console-local  run the console on :7860 against the local stack (make dev-up first)"
	@echo "deploy-console upload the console to the HF Space CONSOLE_SPACE_ID (needs .env)"

install:
	uv sync

test:
	uv run pytest

lint:
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy .

dev-up:
	$(COMPOSE) up -d --wait kafka postgres
	$(COMPOSE) run --rm kafka-init

dev-topics:
	$(COMPOSE) exec kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --describe

dev-logs:
	$(COMPOSE) logs -f

dev-down:
	$(COMPOSE) down

dev-reset:
	$(COMPOSE) down -v

data-download:
	uv run python -m data.download

data-verify:
	uv run python -m data.download --verify

data-prepare:
	uv run python -m data.prepare_ulb
	uv run python -m data.prepare_elliptic

data-check:
	uv run python -m data.checks

data-publish:
	uv run --env-file .env python scripts/publish_data.py

train-fraud:
	uv run python -m models.train_fraud

eval-fraud:
	uv run python -m models.evaluate_fraud

# Replayer in the background (log in logs/replayer.log), Spark in the foreground; Ctrl-C stops both.
run-fraud-local:
	@test -f models/artifacts/fraud_meta.json || { echo "No model yet: run make train-fraud"; exit 1; }
	@mkdir -p logs
	$(LOCAL_KAFKA) uv run python -m stream.replayer --speed $(SPEED) > logs/replayer.log 2>&1 & \
	  pid=$$!; trap 'kill $$pid 2>/dev/null' EXIT INT TERM; \
	  $(LOCAL_KAFKA) uv run python -m stream.spark_fraud --starting-offsets earliest --checkpoint checkpoints/fraud-local

tail-alerts:
	$(LOCAL_KAFKA) uv run python -m stream.tail_alerts --count 20 --from-beginning

notes-golden:
	uv run python -m eval.make_notes_golden

deploy-notes-space:
	uv run --env-file .env sh -c 'hf upload "$$NOTES_SPACE_ID" notes_space . --repo-type space --commit-message "Deploy notes Space from bank-platform v3"'

notes-sample:
	uv run --env-file .env python -m eval.run_notes_eval --evidence tests/fixtures/evidence_fraud.json

notes-eval:
	uv run --env-file .env python -m eval.run_notes_eval

publish-model:
	uv run --env-file .env python scripts/publish_model.py

console-local:
	$(LOCAL_KAFKA) DATABASE_URL=postgresql://p3:p3-local-only@localhost:5432/p3 \
		uv run uvicorn space.app:app --port 7860

deploy-console:
	uv run --env-file .env bash scripts/deploy_space.sh
