# syntax=docker/dockerfile:1
# Build from the workspace root, so every pipeline package keeps its relative path.
FROM node:24-bookworm-slim AS frontend
WORKDIR /build/frontend
COPY barkr-qa-portal/frontend/package.json barkr-qa-portal/frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY barkr-qa-portal/frontend/angular.json barkr-qa-portal/frontend/tsconfig.json ./
COPY barkr-qa-portal/frontend/src/ ./src/
COPY barkr-qa-portal/frontend/public/ ./public/
RUN npm run build

FROM maven:3.9.11-eclipse-temurin-17 AS backend
WORKDIR /build/barkr-qa-portal/backend
COPY barkr-qa-portal/backend/pom.xml ./
RUN mvn --batch-mode --no-transfer-progress dependency:go-offline
COPY barkr-qa-portal/backend/src/main/ ./src/main/
COPY --from=frontend /build/frontend/dist/portal/browser/ ../frontend/dist/portal/browser/
# Java integration tests require the complete development workspace. Run them
# separately; this image build compiles and packages application sources only.
RUN mvn --batch-mode --no-transfer-progress -Dmaven.test.skip=true package

FROM python:3.12-slim-bookworm AS runtime
RUN apt-get update \
    && apt-get install --yes --no-install-recommends openjdk-17-jre-headless ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 portal
WORKDIR /app
COPY infra/container/requirements-runtime.txt /tmp/requirements-runtime.txt
RUN python -m pip install --no-cache-dir -r /tmp/requirements-runtime.txt
COPY --from=backend /build/barkr-qa-portal/backend/target/qa-portal-1.0.0.jar /app/portal.jar
COPY --chown=10001:10001 barkr-qa-portal/bridge/ /app/barkr-qa-portal/bridge/
COPY --chown=10001:10001 barkr-database-qa/src/ /app/barkr-database-qa/src/
COPY --chown=10001:10001 barkr-database-qa/config/ /app/barkr-database-qa/config/
COPY --chown=10001:10001 barkr-database-qa/sql/ /app/barkr-database-qa/sql/
COPY --chown=10001:10001 barkr-database-qa/main.py barkr-database-qa/pipeline.py barkr-database-qa/verified-barkr-database.sql /app/barkr-database-qa/
COPY --chown=10001:10001 sot_checker/*.py /app/sot_checker/
COPY --chown=10001:10001 sot_checker/loader/ /app/sot_checker/loader/
COPY --chown=10001:10001 sot_checker/SOT_Guidelines/ /app/sot_checker/SOT_Guidelines/
COPY --chown=10001:10001 pushing_data_to_db/*.py /app/pushing_data_to_db/
COPY --chown=10001:10001 pushing_data_to_db/loader/ /app/pushing_data_to_db/loader/
COPY infra/container/container_smoke.py /app/container_smoke.py
COPY --chmod=0755 infra/container/entrypoint.sh /app/entrypoint.sh
RUN mkdir -p /app/runtime /app/barkr-database-qa/input /app/barkr-database-qa/check \
        /app/barkr-database-qa/reports /app/barkr-database-qa/logs /app/barkr-database-qa/notifications \
    && chown 10001:10001 /app /app/runtime \
    && chown -R 10001:10001 /app/barkr-database-qa
ENV BARKR_PROJECT_DIR=/app/barkr-database-qa \
    PORTAL_BRIDGE=/app/barkr-qa-portal/bridge/qa_bridge.py \
    PORTAL_PYTHON=/usr/local/bin/python \
    PORTAL_RUNTIME_DIR=/app/runtime \
    PORTAL_HOST=0.0.0.0 \
    PORTAL_COOKIE_SECURE=true \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
RUN python /app/container_smoke.py --layout-only
EXPOSE 8080
ENTRYPOINT ["/app/entrypoint.sh"]
