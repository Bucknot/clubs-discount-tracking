#!/usr/bin/env bash
# stdio MCP launcher for clubs-discount-tracking (public data only; no browser-cookie/keychain auth)
set -euo pipefail
DIR=/workspace/mcp-servers/clubs-discount-tracking
. "$DIR/state/env.sh"
export HF_HUB_DISABLE_PROGRESS_BARS=1 TQDM_DISABLE=1 HF_HUB_OFFLINE=1 PYTHONUNBUFFERED=1
cd "$DIR"
exec "$DIR/.venv/bin/cdt-serve" --transport stdio
