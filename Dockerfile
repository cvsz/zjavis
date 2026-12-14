# JARVIS Application Dockerfile
# Multi-stage build: build dependencies are isolated from the runtime image
# to reduce attack surface and image size.
FROM python:3.14-alpine AS builder

WORKDIR /app

# Install build dependencies for compiling any wheel that requires it
RUN apk add --no-cache gcc musl-dev libffi-dev openssl-dev cargo make

COPY requirements.txt ./
RUN pip install --no-cache-dir --user -r requirements.txt

FROM python:3.14-alpine AS runtime

LABEL maintainer="maintainers@example.com"
LABEL description="JARVIS Personal AI Operating System core platform"

WORKDIR /app

# Copy installed packages from the build stage (runtime image has no build tools)
COPY --from=builder /root/.local /root/.local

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
ENV PATH=/root/.local/bin:$PATH

# Default command: run the JARVIS API server
CMD ["python3", "-m", "jarvis"]
