# JARVIS glibc Linux amd64 application image. Both stages use the same
# verified official Python platform manifest; wheel bytes are hash locked.
FROM python:3.14.11-slim-trixie@sha256:8548aabd3961a19911cca28aabb3791b9301a018a99af27e5105b49db1b15b12 AS builder

ARG TARGETOS
ARG TARGETARCH
WORKDIR /app

COPY requirements-py314-linux-x86_64.hashes.txt ./
RUN test "$TARGETOS" = linux && test "$TARGETARCH" = amd64 && \
    python -m venv /opt/venv && \
    /opt/venv/bin/python -c "from importlib.metadata import version; raise SystemExit(version('pip') != '26.3')" && \
    /opt/venv/bin/python -m pip --isolated install --disable-pip-version-check \
      --no-cache-dir --only-binary=:all: --no-deps --require-hashes \
      --index-url https://pypi.org/simple -r requirements-py314-linux-x86_64.hashes.txt && \
    /opt/venv/bin/python -m pip check

FROM python:3.14.11-slim-trixie@sha256:8548aabd3961a19911cca28aabb3791b9301a018a99af27e5105b49db1b15b12 AS runtime

LABEL maintainer="maintainers@example.com"
LABEL description="JARVIS Personal AI Operating System core platform"

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY src/ /app/src/
COPY alembic/ /app/alembic/
COPY alembic.ini ./

RUN useradd --create-home --uid 1000 --shell /usr/sbin/nologin appuser && \
    chown -R appuser:appuser /app

USER appuser

ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app/src
ENV PATH=/opt/venv/bin:$PATH
ENV VIRTUAL_ENV=/opt/venv

CMD ["python3", "-m", "jarvis"]
