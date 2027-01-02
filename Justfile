dev:
	cd tauri
	cargo tauri dev
hindsight-ui:
	docker compose -f hindsight-sidecar/docker-compose.debug-ui.yml up
