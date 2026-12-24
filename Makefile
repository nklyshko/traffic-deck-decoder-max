TRAFFICDECK_BIN ?= trafficdeck

.PHONY: install-editable test help
.DEFAULT_GOAL := help

install-editable: ## Install this checkout editable into the running TrafficDeck gateway
	"$(TRAFFICDECK_BIN)" decoders install --editable .

test: ## Run decoder tests
	uv run --locked --group dev python -m pytest

help:
	@printf '%s\n' 'make install-editable Install this checkout editable into a running TrafficDeck' 'make test             Run tests' 'Override executable: make install-editable TRAFFICDECK_BIN=/path/to/trafficdeck'
