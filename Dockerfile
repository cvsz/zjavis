# JARVIS Application Dockerfile
# Multi-stage build: build dependencies are isolated from the runtime image
# to reduce attack surface and image size. A virtualenv is used so the
# runtime image contains a self-contained, readable Python environment.
FROM python:3.14-alpine AS builder

WORKDIR /app

# Install build dependencies for compiling any wheel that requires them
RUN apk add --no-cache gcc musl-dev libffi-dev openssl-dev cargo make

COPY requirements.txt ./
# Install all dependencies into a dedicated virtualenv
RUN python -m venv /opt/venv && \
    /opt/venv/bin/pip install --no-cache-dir --upgrade pip && \
    /opt/venv/bin/pip install --no-cache-dir -r requirements.txt

FROM python:3.14-alpine AS runtime

LABEL maintainer="maintainers@example.com"
LABEL description="JARVIS Personal AI Operating System core platform"

WORKDIR /app

# Copy the virtualenv from the build stage (readable by all users)
COPY --from=builder /opt/venv /opt/venv

# Copy application source, migrations, and alembic config
COPY src/ /app/src/
COPY alembic/ /app/alembic/
COPY alembic.ini ./

# Create a secure non-root user and set permissions
RUN adduser -D -u 1000 appuser && \
    chown -R appuser:appuser /app

USER appuser

ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app/src
ENV PATH=/opt/venv/bin:$PATH
ENV VIRTUAL_ENV=/opt/venv

# Default command: run the JARVIS API server
CMD ["python3", "-m", "jarvis"]
