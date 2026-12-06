.PHONY: install dev migrate test lint format api-types app release

install:
	cd backend && uv sync
	cd frontend && bun install

migrate:
	cd backend && uv run alembic upgrade head

# Runs backend (:8100) and frontend (:5273) together; Ctrl-C stops both. Ports 8000 is the
# desktop app's (the one agents and other devices use), so both can run at once.
dev: migrate
	@trap 'kill $$(jobs -p) 2>/dev/null' EXIT INT TERM; \
	(cd backend && ARGOS_PORT=8100 exec uv run uvicorn argos.main:app --reload --reload-dir src --host 127.0.0.1 --port 8100) & \
	(cd frontend && exec bun run dev) & \
	wait

test:
	cd backend && uv run pytest -q
	cd frontend && bun run test

lint:
	cd backend && uv run ruff check . && uv run ruff format --check . && uv run pyright
	cd frontend && bun run lint && bun run typecheck

format:
	cd backend && uv run ruff check --fix . && uv run ruff format .
	cd frontend && bun run format

# Regenerates frontend/src/api-types.ts from the FastAPI OpenAPI schema.
api-types:
	cd backend && uv run python -c "import json; from argos.main import app; print(json.dumps(app.openapi()))" > ../frontend/openapi.json
	cd frontend && bunx openapi-typescript openapi.json --default-non-nullable false -o src/api-types.ts && rm openapi.json

# The desktop app (Tauri shell, PyInstaller server) and its release flow are rebuilt in a
# later AI OS phase (docs/ai-os-plan.md); desktop/ does not exist on this branch yet.
# v0.3's recipes are on `main`.
app release:
	@echo "make $@: 데스크톱 앱(Tauri 셸)은 이후 단계에서 다시 만듭니다. desktop/ 폴더가 아직 없어요 (v0.3 방식은 main 브랜치 참고)." >&2
	@exit 1
