PY ?= python3
KN ?= ./bin/kn

.PHONY: install postgres index demo test doctor selftest clean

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

clean:
	rm -rf .venv bin docs-index.log .docs-index.lock
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
