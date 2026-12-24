.PHONY: demo verify check lint typecheck test web

PYTHON ?= python3

# Readable report on the bundled sample data. No install and no network needed.
demo:
	$(PYTHON) run_selector.py --input data/sample_markets.json --explain

# Prove the README claims: sockets blocked, site-packages hidden (-S), and the
# result is byte-identical to the committed data/selection_output.json.
verify:
	$(PYTHON) -S scripts/no_network.py run_selector.py --input data/sample_markets.json
	git diff --exit-code -- data/selection_output.json
	@echo "OK: no network, standard library only, output matches the committed file."

# Everything CI runs. Needs: pip install -e . pytest ruff mypy
check: lint typecheck verify test

lint:
	ruff check .

typecheck:
	mypy

test:
	pytest tests -q --strict-markers

web:
	polyclaw web --host 127.0.0.1 --port 8000
