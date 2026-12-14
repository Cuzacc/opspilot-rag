SHELL := /bin/bash

APP_DIR    := app/rag-api
CHART_DIR  := deploy/helm/opspilot
PYTHON     ?= python3
IMAGE      ?= opspilot-rag
TAG        ?= local
BASE_URL   ?= http://localhost:8000
KIND_NAME  ?= opspilot
NAMESPACE  ?= opspilot

.DEFAULT_GOAL := help

.PHONY: help up down logs install test lint fmt validate docker-build helm-lint loadtest \
        loadtest-docker prom-check tf-fmt tf-validate kind-up kind-deploy kind-down

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

up: ## Start rag-api, redis, prometheus, grafana (docker compose)
	docker compose up -d --build
	@echo "Chat UI:    http://localhost:8000"
	@echo "Prometheus: http://localhost:9090"
	@echo "Grafana:    http://localhost:3000 (admin / admin)"

down: ## Stop the local stack and remove volumes
	docker compose down -v

logs: ## Tail rag-api logs
	docker compose logs -f rag-api

install: ## Install dev dependencies into the current Python env
	cd $(APP_DIR) && $(PYTHON) -m pip install -r requirements-dev.txt

test: ## Run unit & API tests
	cd $(APP_DIR) && $(PYTHON) -m pytest --cov=app --cov-report=term-missing

lint: ## Ruff lint + format check
	cd $(APP_DIR) && $(PYTHON) -m ruff check . && $(PYTHON) -m ruff format --check .

fmt: ## Auto-format with ruff
	cd $(APP_DIR) && $(PYTHON) -m ruff check --fix . && $(PYTHON) -m ruff format .

validate: ## Validate all YAML/JSON configs
	$(PYTHON) scripts/validate_configs.py

docker-build: ## Build the rag-api image
	docker build -t $(IMAGE):$(TAG) $(APP_DIR)

helm-lint: ## Lint and render the Helm chart
	helm lint $(CHART_DIR)
	helm template opspilot $(CHART_DIR) --set serviceMonitor.enabled=true > /dev/null && echo "helm template OK"

loadtest: ## Run k6 load test (needs k6 installed and the stack running)
	k6 run -e BASE_URL=$(BASE_URL) tests/load/k6-chat-load.js

loadtest-docker: ## Run k6 in a container on the Compose network (no local k6 needed)
	docker run --rm -i --network opspilot_default -e BASE_URL=http://rag-api:8000 grafana/k6 run - < tests/load/k6-chat-load.js

prom-check: ## Validate Prometheus config and alert rules with promtool
	docker run --rm --entrypoint promtool -v "$(CURDIR)/deploy/observability:/etc/prometheus:ro" prom/prometheus:v2.55.1 check config /etc/prometheus/prometheus.yml

tf-fmt: ## Terraform format check
	terraform -chdir=infra/terraform fmt -check -recursive

tf-validate: ## Terraform init (no backend) + validate
	terraform -chdir=infra/terraform init -backend=false -input=false
	terraform -chdir=infra/terraform validate

kind-up: ## Create a local kind cluster
	kind create cluster --config deploy/kind/kind-config.yaml

kind-deploy: docker-build ## Load image into kind and install the chart
	kind load docker-image $(IMAGE):$(TAG) --name $(KIND_NAME)
	helm upgrade --install opspilot $(CHART_DIR) -n $(NAMESPACE) --create-namespace \
	  --set image.repository=$(IMAGE) --set image.tag=$(TAG) --set image.pullPolicy=Never
	kubectl -n $(NAMESPACE) rollout status deploy/opspilot --timeout=120s
	@echo "Run: kubectl -n $(NAMESPACE) port-forward svc/opspilot 8000:80"

kind-down: ## Delete the kind cluster
	kind delete cluster --name $(KIND_NAME)
