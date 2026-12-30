# The dashboard. A failing dashboard check stops the build.
FROM node:22.24.0-slim AS pages
WORKDIR /app/dashboard
COPY dashboard/package.json dashboard/package-lock.json ./
RUN npm ci --no-fund --no-audit
COPY dashboard .
RUN npm run check && npm run build

FROM python:3.13.18-slim AS server
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 HOST=0.0.0.0
WORKDIR /app
COPY requirements.lock .
RUN pip install -r requirements.lock
COPY alembic.ini .
COPY migrations ./migrations
COPY signalbox ./signalbox
COPY --from=pages /app/signalbox/dist ./signalbox/dist
# Run as a user with no special rights
RUN useradd --uid 10001 signalbox
USER signalbox
EXPOSE 8080
CMD ["python", "-m", "signalbox"]

# The same server plus the test tools. Built only by: docker compose run --rm test
FROM server AS test
USER root
COPY requirements-dev.txt .
RUN pip install -r requirements-dev.txt
COPY pytest.ini ruff.toml ./
COPY scripts ./scripts
COPY release_check ./release_check
COPY tests ./tests
USER signalbox
CMD ["pytest", "-q"]
