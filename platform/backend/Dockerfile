# syntax=docker/dockerfile:1.7
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ARG SOURCE_COMMIT=unknown
LABEL org.opencontainers.image.source="https://github.com/mehtama1234/world-models-os" \
      org.opencontainers.image.revision="${SOURCE_COMMIT}" \
      org.opencontainers.image.title="WorldOS API"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/opt/worldos/platform/backend \
    WORLDOS_ENVIRONMENT=production \
    DATABASE_URL=sqlite:////tmp/worldos.db

WORKDIR /opt/worldos

COPY platform/backend/requirements-prod.lock /opt/worldos/platform/backend/requirements-prod.lock
COPY platform/backend/app /opt/worldos/platform/backend/app
COPY platform/backend/scripts/production_entrypoint.py /opt/worldos/platform/backend/scripts/production_entrypoint.py
COPY vision /opt/worldos/vision
COPY papers /opt/worldos/papers

RUN chmod -R a+rX /opt/worldos/platform/backend/app /opt/worldos/platform/backend/scripts /opt/worldos/vision /opt/worldos/papers

RUN --mount=type=secret,id=pip_ca,required=false \
    if [ -f /run/secrets/pip_ca ]; then \
      PIP_CERT=/run/secrets/pip_ca python -m pip install --no-cache-dir --require-hashes -r /opt/worldos/platform/backend/requirements-prod.lock; \
    else \
      python -m pip install --no-cache-dir --require-hashes -r /opt/worldos/platform/backend/requirements-prod.lock; \
    fi \
    && python -m pip uninstall --yes pip \
    && useradd --system --uid 10001 --create-home worldos

USER 10001:10001
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/ready', timeout=2)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
