#!/usr/bin/env bash
# Authenticated nightly refresh (Behatsdaa + HTZone logged in, plus public clubs).
# Exit: 0 ok | 1 error | 3 session expired (re-login needed) | 4 blocked by site. Logs: state/logs/
set -uo pipefail
DIR=/workspace/mcp-servers/clubs-discount-tracking
. "$DIR/state/env.sh"
export HF_HUB_DISABLE_PROGRESS_BARS=1 TQDM_DISABLE=1 HF_HUB_OFFLINE=1 PYTHONUNBUFFERED=1
mkdir -p "$DIR/state/logs"
cd "$DIR"
"$DIR/.venv/bin/python" "$DIR/refresh_auth.py" 2>> "$DIR/state/logs/refresh_auth-stderr.log"
rc=$?
echo "refresh_auth exit=$rc" >> "$DIR/state/logs/refresh_auth-stderr.log"
exit $rc
