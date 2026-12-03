PY ?= python3
KN ?= ./bin/kn

.PHONY: bootstrap install postgres index demo test doctor selftest code-graph ocr clean

bootstrap:
	./scripts/bootstrap.sh

install:
	./scripts/install.sh

postgres:
	docker compose -f compose/postgres.yml up -d

index:
	$(KN) docs index

demo:
	$(KN) docs index --root sample-kb
	$(KN) docs status
	$(KN) status

test:
	$(PY) -m unittest discover -s tests -v

doctor:
	$(KN) doctor

selftest:
	./scripts/selftest.sh

code-graph:
	./scripts/code-graph.sh

ocr:
	./scripts/ocr.sh

clean:
	rm -rf .venv bin docs-index.log .docs-index.lock
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
