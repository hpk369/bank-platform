# Local development shortcuts. Run `make help` for the list.
COMPOSE := docker compose -f docker-compose.dev.yml

.PHONY: help install test lint dev-up dev-down dev-reset dev-topics dev-logs \
	data-download data-verify data-prepare data-check data-publish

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
