# Pinned by tag and digest: the build is reproducible byte for byte on the base layer.
FROM python:3.13.14-slim-bookworm@sha256:67a1e1f215ccda113cfc024e8639049257e88f273898f595b61476d128d387e8

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src

WORKDIR /app

# dependencies first so code edits do not invalidate the layer; every version is pinned
COPY requirements.txt .
# --no-deps: anything missing from the lockfile fails the build instead of resolving unpinned
RUN pip install --only-binary=:all: --no-deps -r requirements.txt && pip check

COPY pyproject.toml ./
COPY src ./src
COPY tests ./tests
COPY examples ./examples

RUN useradd --create-home --uid 10001 auditor && chown -R auditor /app
USER auditor

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=150s CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health').status==200 else 1)"

# generate sample traffic -> audit -> evaluate + benchmark -> verify ledger -> serve the dashboard
CMD ["python", "-m", "callaudit", "run", "--host", "0.0.0.0", "--port", "8000"]
