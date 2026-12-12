#!/usr/bin/env bash
# Refresh public club data (no logins). Takes ~5 min. Safe to run from cron/routine.
set -euo pipefail
DIR=/workspace/mcp-servers/clubs-discount-tracking
. "$DIR/state/env.sh"
export HF_HUB_DISABLE_PROGRESS_BARS=1 TQDM_DISABLE=1
cd "$DIR"
exec "$DIR/.venv/bin/cdt-sync" --clubs "$CDT_SYNC_CONNECTORS" --no-auth --json > "$DIR/state/last-sync.json" 2>> "$DIR/state/sync.log"
