# Local development shortcuts. Run `make help` for the list.
COMPOSE := docker compose -f docker-compose.dev.yml

.PHONY: help install test lint dev-up dev-down dev-reset dev-topics dev-logs

help:
	@echo "install    uv sync (Python 3.12 + all deps)"
	@echo "test       uv run pytest"
	@echo "lint       ruff check, ruff format --check, mypy"
	@echo "dev-up     start local Kafka (KRaft) + Postgres, create the 5 topics, wait until healthy"
	@echo "dev-topics list the local topics"
	@echo "dev-logs   follow the local stack's logs"
	@echo "dev-down   stop the local stack (keeps data)"
	@echo "dev-reset  stop the local stack and delete its data"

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
