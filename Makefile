TRAFFICDECK_BIN ?= trafficdeck
PYTHON ?= python3

.PHONY: install install-activate test help
.DEFAULT_GOAL := help

install: ## Install into existing TrafficDeck; activate on next gateway launch
	TRAFFICDECK_BIN="$(TRAFFICDECK_BIN)" PYTHON="$(PYTHON)" bash scripts/install.sh --no-activate

install-activate: ## Install and restart the matching running decoder host
	TRAFFICDECK_BIN="$(TRAFFICDECK_BIN)" PYTHON="$(PYTHON)" bash scripts/install.sh --activate

test: ## Run decoder and installer tests
	uv run --locked --group dev python -m pytest

help:
	@printf '%s\n' 'make install          Install MAX into an already installed TrafficDeck' 'make install-activate Install and activate (interrupts active decoder sessions)' 'make test             Run tests' 'Override executable: make install TRAFFICDECK_BIN=/path/to/trafficdeck'
