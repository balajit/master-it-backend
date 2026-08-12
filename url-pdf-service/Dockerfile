# url-pdf-service Dockerfile
#
# Builds a lean image containing Python 3.13, uv, Playwright, Chromium,
# and the Comcast corporate root CA certificate so that Playwright can
# verify HTTPS connections that pass through the corporate proxy/VPN.
#
# Multi-stage build:
#   builder  — installs Python deps via uv into /app/.venv
#   runtime  — copies the venv + app code; installs Chromium system libs
#              and the corporate CA certificate

# ── Stage 1: dependency builder ───────────────────────────────────────────────
FROM python:3.13-slim AS builder

WORKDIR /app

# Install uv
RUN pip install --no-cache-dir uv

# Copy dependency manifest and install production deps only
COPY pyproject.toml .
RUN uv sync --no-dev

# Install Playwright Chromium browser into the venv
# We explicitly install it to a path we will move later
RUN uv run playwright install --with-deps chromium


# ── Stage 2: runtime ──────────────────────────────────────────────────────────
FROM python:3.13-slim AS runtime

# System libraries required by Chromium headless
RUN apt-get update && apt-get install -y --no-install-recommends \
    libnss3 \
    libatk-bridge2.0-0 \
    libdrm2 \
    libxcomposite1 \
    libxdamage1 \
    libxfixes3 \
    libxrandr2 \
    libgbm1 \
    libpango-1.0-0 \
    libasound2 \
    libatspi2.0-0 \
    libcups2 \
    libxkbcommon0 \
    libdbus-1-3 \
    fonts-liberation \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# ── Install Comcast corporate root CA certificate ─────────────────────────────
#COPY comcast-corp-root-ca.pem /usr/local/share/ca-certificates/comcast-corp-root-ca.crt
RUN update-ca-certificates

# --- FIX: Move Playwright Browsers to a shared directory ---
# Copy the venv (includes Playwright + Chromium binary) from the builder
COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /root/.cache/ms-playwright /opt/playwright

# --- FIX: Set permissions for the appuser ---
RUN useradd --create-home --shell /bin/bash appuser \
    && chown -R appuser:appuser /app \
    && chown -R appuser:appuser /opt/playwright \
    && chmod -R 755 /opt/playwright

# Copy application source
COPY app/ app/

# Activate venv for all subsequent RUN / CMD
ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1

# --- FIX: Update Path to the new location ---
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/playwright

# Point Python/httpx/requests at the updated system cert bundle
ENV SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
ENV REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt

EXPOSE 8001

# Switch to non-root user
USER appuser

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8001", "--log-level", "info"]

