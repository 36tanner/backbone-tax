.PHONY: dev test test-postgres lint fmt css docker up down token

dev:            ## run the hub locally on http://localhost:8000
	uv run backbone serve

test:           ## run the test suite on SQLite
	uv run pytest -q

test-postgres:  ## run the suite on Postgres: make test-postgres PG=postgresql+asyncpg://postgres@localhost:5432/postgres
	BACKBONE_TEST_POSTGRES_URL=$(PG) uv run pytest -q

lint:
	uv run ruff check src tests examples
	uv run ruff format --check src tests examples

fmt:
	uv run ruff check --fix src tests examples
	uv run ruff format src tests examples

css:            ## rebuild the console stylesheet (needs Node)
	npm install --no-audit --no-fund
	npm run css

docker:
	docker build -t backbone-hub .

up:
	docker compose up -d --build

down:
	docker compose down

token:          ## print the console sign-in token
	uv run backbone admin-token
