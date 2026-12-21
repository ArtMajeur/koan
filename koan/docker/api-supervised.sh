#!/bin/sh
# Supervisor launcher for the REST API.
#
# In the Docker image supervisord starts every process directly, so the
# config-driven launcher (pid_manager.start_all, i.e. `make start`) never runs
# and `api.enabled: true` alone starts nothing. This program closes that gap.
#
# Same gate as the config-driven path (pid_manager._is_api_enabled):
#   - api.enabled must be true in config.yaml, and
#   - on Railway a token must be set (KOAN_API_TOKEN or api.token), see
#     railway.api_allowed.
# When the gate is closed the program stays alive with `sleep infinity`, so
# supervisord does not treat the missing API as a crash loop. Opening the gate
# later needs `supervisorctl restart api` or a redeploy.
#
# Bind address and port come from the `api:` block (default 127.0.0.1:8420).
# To reach the API from outside the container (a Railway domain), set
# `api.host: "0.0.0.0"`.

if ! python3 -c "import sys; from app.railway import api_allowed; from app.config import is_api_enabled; sys.exit(0 if api_allowed() and is_api_enabled() else 1)"; then
    echo "[api] disabled: api.enabled is not true, or no token is set on Railway"
    exec sleep infinity
fi

echo "[api] starting REST API (host and port from the api: config block)"
exec /app/koan/docker/supervised-run.sh python3 app/api/server.py
