.PHONY: private private-rules-only private-down verify-offline setup run mcp test eval-dev eval-milestone ui samples schemas
setup:
	uv sync --locked
run:
	uv run --locked pharos-api
mcp:
	uv run --locked python -m pharos.server
test:
	uv run --locked python -m pytest -q
eval-dev:
	uv run --locked python -m pharos.evaluate --set dev
eval-milestone:
	uv run --locked python -m pharos.evaluate --set milestone
ui:
	cd ui && npm ci && npm run build
schemas:
	uv run --locked python scripts/export_schemas.py
samples:
	uv run --locked python scripts/make_samples.py && uv run --locked python scripts/make_samples_milestone.py
private:
	bash scripts/deploy_private.sh
private-rules-only:
	bash scripts/deploy_private.sh --rules-only
private-down:
	bash scripts/deploy_private.sh --down
verify-offline:
	uv run --locked python scripts/verify_offline.py
