export PYTHONPATH := $(CURDIR)/src$(if $(PYTHONPATH),:$(PYTHONPATH))
PYTHON ?= .venv/bin/python
VERSION := $(shell $(PYTHON) -c "import tomllib; print(tomllib.load(open('pyproject.toml', 'rb'))['project']['version'])")
GIT_SHA := $(shell git rev-parse --short=12 HEAD 2>/dev/null || echo nogit)
IMAGE ?= hotel-cancel
SOURCE ?=
LABELS = $(if $(SOURCE),--label org.opencontainers.image.source=$(SOURCE))
CONFIG ?= config/config.yaml
SNAPSHOT ?= artifacts/stage6/snapshot.json
OUTPUT ?= artifacts/stage6/batch.json
QUALITY_OUTPUT ?= docs/evidence/stage8
# Main CI keeps the reference gate; experiments may explicitly select a locked candidate.
GATE_PROFILE ?= reference
DATA_CHECK_OUTPUT ?= docs/evidence/stage4
KB_OUTPUT ?= docs/evidence/stage10/shacl

.PHONY: baseline
baseline:
	$(PYTHON) -m hotel_cancel.baseline --config "$(CONFIG)"

.PHONY: data-check
data-check:
	$(PYTHON) -m hotel_cancel.validate --config "$(CONFIG)" --output "$(DATA_CHECK_OUTPUT)"

.PHONY: policy-sensitivity
policy-sensitivity:
	$(PYTHON) -m hotel_cancel.sensitivity --config "$(CONFIG)"

.PHONY: serve nightly-batch container
serve:
	$(PYTHON) -m hotel_cancel.service

nightly-batch:
	$(PYTHON) -m hotel_cancel.batch --snapshot-file "$(SNAPSHOT)" --output "$(OUTPUT)"

container: build

.PHONY: monitoring-replay
monitoring-replay:
	$(PYTHON) -m hotel_cancel.monitor_replay

# Strict gate: the supplied Resort model currently fails calibration.
.PHONY: test quality-gate ci
test:
	$(PYTHON) -m pytest -q

quality-gate:
ifeq ($(GATE_PROFILE),reference)
	$(PYTHON) -m hotel_cancel.quality_gate --output "$(QUALITY_OUTPUT)"
else ifeq ($(GATE_PROFILE),rolling-window)
	MLFLOW_DISABLE_TELEMETRY=true MLFLOW_DISABLE_AGENT_HINT=1 $(RETRAINING_PYTHON) -m hotel_cancel.rolling_window_gate final --output "$(QUALITY_OUTPUT)"
else
	$(error Unsupported GATE_PROFILE: $(GATE_PROFILE))
endif

# Coursework verifies the expected failure; release approval stays strict.
.PHONY: coursework-verify coursework-check release-check
coursework-verify:
	$(PYTHON) -m hotel_cancel.coursework

coursework-check:
	$(MAKE) lint
	$(MAKE) test
	$(MAKE) data-check DATA_CHECK_OUTPUT=artifacts/ci/data-check
	$(MAKE) kb-check KB_OUTPUT=artifacts/ci/shacl
	$(MAKE) coursework-verify

ci:
	$(MAKE) coursework-check
	$(MAKE) quality-gate QUALITY_OUTPUT=artifacts/ci/strict-gate
	$(MAKE) build

release-check:
	$(MAKE) quality-gate QUALITY_OUTPUT=artifacts/ci/release-gate
	$(MAKE) revised-briefing-quality

TRACKING_PYTHON ?= .venv-tracking/bin/python
.PHONY: track-models
track-models:
	$(TRACKING_PYTHON) -m hotel_cancel.tracking


.PHONY: kb-check kb-ablation kb-briefing-check
kb-check:
	$(PYTHON) -m hotel_cancel.knowledge --output "$(KB_OUTPUT)"

kb-ablation:
	$(PYTHON) -m hotel_cancel.kb_ablation

kb-briefing-check:
	$(PYTHON) -m hotel_cancel.kb_briefing_eval

.PHONY: walking-audit
walking-audit:
	$(PYTHON) -m hotel_cancel.walking


.PHONY: block-audit
block-audit:
	$(PYTHON) -m hotel_cancel.blocks

.PHONY: briefing-record briefing-replay
briefing-record:
	$(PYTHON) -m hotel_cancel.briefing record

briefing-replay:
	$(PYTHON) -m hotel_cancel.briefing replay

.PHONY: briefing-quality
briefing-quality:
	$(PYTHON) -m hotel_cancel.briefing replay --require-model-pass

CALIBRATION_OUTPUT ?= docs/evidence/remediation/calibration
.PHONY: calibration-challenger revised-briefing-quality remediation-check
calibration-challenger:
	$(PYTHON) -m hotel_cancel.calibration_challenger verify --output "$(CALIBRATION_OUTPUT)"

revised-briefing-quality:
	$(PYTHON) -m hotel_cancel.briefing_revision replay

remediation-check: test calibration-challenger revised-briefing-quality

.PHONY: simulation-signoff-check coursework-release-check
simulation-signoff-check:
	$(PYTHON) scripts/record_simulation_signoff.py verify

coursework-release-check: remediation-check simulation-signoff-check

.PHONY: install lint version build publish up ci-data
install:
	$(PYTHON) -m pip install -r requirements.txt
	$(PYTHON) -m pip install --no-deps --no-build-isolation -e ".[dev]"

lint:
	$(PYTHON) -m ruff check src tests scripts/prepare_ci_data.py

version:
	@echo $(VERSION)

ci-data:
	$(PYTHON) scripts/prepare_ci_data.py

build:
	docker build --build-arg MODEL_VERSION=$(VERSION) --label org.opencontainers.image.version=$(VERSION) --label org.opencontainers.image.revision=$(GIT_SHA) $(LABELS) -t "$(IMAGE):$(VERSION)" -t "$(IMAGE):$(VERSION)-$(GIT_SHA)" .

# Publication always rechecks release quality, including when called manually.
publish: release-check
	docker push "$(IMAGE):$(VERSION)"
	docker push "$(IMAGE):$(VERSION)-$(GIT_SHA)"

up:
	MODEL_VERSION=$(VERSION) IMAGE=$(IMAGE) docker compose up -d --build

# Session 6 is opt-in and never restarts the existing demo API.
REGISTRY_COMPOSE = docker compose -f compose.yaml -f compose.registry.yaml
.PHONY: registry-db-init registry-up registry-train registry-register registry-check registry-alias registry-rollback registry-test
registry-db-init:
	$(REGISTRY_COMPOSE) up -d postgres
	$(REGISTRY_COMPOSE) exec -T postgres psql -v ON_ERROR_STOP=1 -U hotel -d hotel < mlflow/create-database.sql

registry-up: registry-db-init
	APP_VERSION=$(VERSION) $(REGISTRY_COMPOSE) up -d --build mlflow registry-api

registry-train:
	$(TRACKING_PYTHON) -m hotel_cancel.registry_training

registry-register:
	$(TRACKING_PYTHON) -m hotel_cancel.registry register --run-id "$(RUN_ID)"

registry-check:
	$(TRACKING_PYTHON) -m hotel_cancel.registry check

registry-alias:
	$(TRACKING_PYTHON) -m hotel_cancel.registry alias --hotel "$(HOTEL)" --version "$(V)"

registry-rollback: registry-alias
	$(REGISTRY_COMPOSE) restart registry-api

registry-test:
	$(TRACKING_PYTHON) -m pytest -q tests/test_registry_workflow.py tests/test_registry_integration.py

.PHONY: registry-release-check registry-verify-ubuntu
registry-release-check:
	$(MAKE) registry-check
	$(MAKE) revised-briefing-quality

registry-verify-ubuntu:
	python3 scripts/verify_session6_ubuntu.py

# Isolated Entry 2 experiment: real quality failure stays nonzero; no image publication.
RETRAINING_PYTHON ?= $(TRACKING_PYTHON)
.PHONY: retraining-gate retraining-ci
retraining-gate:
	MLFLOW_DISABLE_TELEMETRY=true MLFLOW_DISABLE_AGENT_HINT=1 $(RETRAINING_PYTHON) -m hotel_cancel.retraining_gate

retraining-ci:
	$(MAKE) lint
	$(MAKE) test
	$(MAKE) data-check DATA_CHECK_OUTPUT=artifacts/ci/retraining-data-check
	$(MAKE) retraining-gate
