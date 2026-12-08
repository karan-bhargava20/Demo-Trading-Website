#!/bin/sh
set -eu

if [ "${APP_ENV:-}" = "staging" ] && [ "${PHASE0_BINANCE_PROBE:-0}" = "1" ]; then
    /app/.venv/bin/python -m app.probe_binance || echo "Phase 0 Binance connectivity check failed"
fi

exec /app/.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-10000}"
