.PHONY: install test lint up down logs compare

install:
	uv venv --python 3.12 && uv pip install -e ".[dev]" && npm --prefix frontend ci

test:
	pytest -q
	npm --prefix frontend test

lint:
	ruff check src tests scripts && ruff format --check src tests scripts
	npm --prefix frontend run typecheck

up:           ## agents, supervisor and UI: http://localhost:3000
	docker compose up -d --build

down:
	docker compose down -v

logs:
	docker compose logs -f supervisor

compare:      ## both supervisors over the scenarios (needs the agents running: `make up`)
	AGENT_URLS=http://localhost:9101,http://localhost:9102,http://localhost:9103,http://localhost:9104 swarm compare
