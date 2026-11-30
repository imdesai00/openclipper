.PHONY: env up down logs ps test lint backup restore restore-test

env: ## create .env with generated secrets (never overwrites)
	@bash scripts/make-env.sh

up: env ## build and start everything, wait until healthy
	docker compose up -d --build --wait

down:
	docker compose down

logs:
	docker compose logs -f --tail=100

ps:
	docker compose ps

test:
	cd backend && uv run pytest -q
	cd frontend && npm test

lint:
	cd backend && uv run ruff check app tests migrations && uv run ruff format --check app tests migrations && uv run mypy
	cd frontend && npm run lint

backup: ## back up the database and media into ./backups (see docs/ADMIN_GUIDE.md)
	@bash scripts/backup.sh $(if $(NO_MEDIA),--no-media) $(if $(FORCE),--force)

restore: ## replace the data with a backup: make restore BACKUP=backups/openclipper-... YES=1
	@bash scripts/restore.sh "$(BACKUP)" $(if $(YES),--yes)

restore-test: ## destroys the data of a running stack and proves a backup brings it back (use a test stack!)
	@python3 scripts/restore_test.py
