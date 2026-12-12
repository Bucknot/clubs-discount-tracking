#!/usr/bin/env bash
# Box-side login helper. Credentials are read from environment variables only (never printed).
set -euo pipefail
DIR=/workspace/mcp-servers/clubs-discount-tracking
. "$DIR/state/env.sh"
export HF_HUB_DISABLE_PROGRESS_BARS=1 TQDM_DISABLE=1
cd "$DIR"
exec "$DIR/.venv/bin/python" "$DIR/login.py" "$@"
