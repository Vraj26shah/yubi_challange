IMAGE ?= callaudit:1.0.0
PY    ?= python

.PHONY: run test evaluate docker-test stress local serve clean

run:            ## build and run end to end in Docker, dashboard on :8000
	docker build -t $(IMAGE) .
	docker run --rm -p 8000:8000 $(IMAGE)

docker-test:    ## run the test suite inside the pinned image
	docker build -t $(IMAGE) .
	docker run --rm $(IMAGE) python -m pytest tests

stress:         ## 100,000 calls (one day) through ingest, ledger and dashboard reads, in Docker
	docker build -t $(IMAGE) .
	docker run --rm $(IMAGE) python -m callaudit stress

local:          ## same pipeline without Docker (needs Python 3.12/3.13 and requirements.txt)
	$(PY) -m src.callaudit run

test:
	$(PY) -m pytest tests

evaluate:
	$(PY) -m src.callaudit evaluate

serve:
	$(PY) -m src.callaudit serve

clean:
	rm -rf data/out data/sample reports .pytest_cache .hypothesis
