FROM python:3.12-slim

# System deps: git (worktree ops), curl (healthcheck)
RUN apt-get update && apt-get install -y --no-install-recommends \
    git curl ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml README.md ./
COPY light_hermes ./light_hermes
RUN pip install --no-cache-dir -e .

# Non-root user
RUN useradd -m hermes && chown -R hermes /app
USER hermes

VOLUME ["/data"]
ENV LIGHT_HERMES_DB=/data/state.db

HEALTHCHECK --interval=30s --timeout=3s --retries=3 \
  CMD python -c "import sqlite3; sqlite3.connect('/data/state.db').execute('SELECT 1').fetchone()" || exit 1

ENTRYPOINT ["light-hermes"]
CMD ["step", "--agent-id", "default", "--db", "/data/state.db"]
