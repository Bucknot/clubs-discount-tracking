#!/usr/bin/env bash
# Single nightly entry point.
#   ./nightly.sh [--request] [--auth-only] [CODE]
#     CODE         Behatsdaa one-time code (6 digits, from the email "כניסה חד פעמית לאתר בהצדעה"); submitted before the sync.
#     --request    if the Behatsdaa session turned out to be expired and no code was given, ask Behatsdaa to send a new code
#                  (SMS + email). The JSON then has "behatsdaa_code_requested": true -> read the email, run  ./nightly.sh --auth-only CODE
#     --auth-only  skip the public clubs (all 18 public connectors); only the login clubs (Behatsdaa, HTZone + any other login club with a stored session)
#   HTZone re-logs in by itself from HTZONE_USER/HTZONE_PASSWORD (env, never stored) when its session lapsed.
# stdout: ONE JSON line. Human logs: state/logs/. Exit: 0 ok | 1 error | 3 session expired | 4 blocked
set -uo pipefail
DIR=/workspace/mcp-servers/clubs-discount-tracking
cd "$DIR"
REQ=0; CODE=""
for a in "$@"; do
  case "$a" in
    --request) REQ=1 ;;
    --auth-only) export CDT_AUTH_ONLY=1 ;;
    [0-9][0-9][0-9][0-9][0-9][0-9]) CODE="$a" ;;
    *) echo '{"error":"bad argument"}'; exit 1 ;;
  esac
done
export CDT_BEHATSDAA_MAX_SECONDS="${CDT_BEHATSDAA_MAX_SECONDS:-1500}"
export CDT_BEHATSDAA_MAX_LEAVES="${CDT_BEHATSDAA_MAX_LEAVES:-900}"
T0=$(date +%s); T0ISO=$(date +%Y-%m-%dT%H:%M:%S)
LOG="$DIR/state/logs/nightly-$(date +%Y%m%d).log"
SUBMIT_RC=""; REQUESTED=false
if [ -n "$CODE" ]; then
  ./login.sh behatsdaa submit "$CODE" >> "$LOG" 2>&1; SUBMIT_RC=$?
fi
timeout -k 60 3300 ./refresh_auth.sh >> "$LOG" 2>&1; RC=$?
[ "$RC" = 124 ] && RC=1
if [ "$RC" = 3 ] && [ "$REQ" = 1 ] && [ -z "$CODE" ] && grep -q '"behatsdaa": "expired"' state/last-auth-sync.json 2>/dev/null; then
  if ./login.sh behatsdaa request >> "$LOG" 2>&1; then REQUESTED=true; fi
fi
DUR=$(( $(date +%s) - T0 ))
"$DIR/.venv/bin/python" - "$RC" "$DUR" "$REQUESTED" "${SUBMIT_RC:-}" "$T0ISO" <<'PY'
import json, sys
rc, dur, req, sub = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3] == "true", sys.argv[4]
try:
    d = json.load(open("state/last-auth-sync.json"))
except Exception:
    d = {"problems": {}, "results": []}
res = {r["connector_id"]: r for r in d["results"]}
def club(name, cid):
    p = d["problems"].get(name)
    r = res.get(cid)
    st = p or ("ok" if r and r["status"] == "success" else ("not_run" if not r else r["status"]))
    return {"status": st, "offers": r.get("fetched_offers") if r else None, "sync_status": r["status"] if r else None}
out = {"exit": rc, "seconds": dur, "finished": d.get("finished"),
       "behatsdaa": club("behatsdaa", "behatsdaa_auth"), "htzone": club("htzone", "htzone_auth"),
       "public": {k: v.get("fetched_offers") if v["status"] == "success" else v["status"] for k, v in res.items() if not k.endswith("_auth")},
       "other_login": {k: (v.get("fetched_offers") if v["status"] == "success" else v["status"]) for k, v in res.items() if k.endswith("_auth") and k not in ("behatsdaa_auth", "htzone_auth")},
       "behatsdaa_code_requested": req}
if sub not in ("", "0"): out["behatsdaa_submit_failed"] = True
if (d.get("finished") or "") < sys.argv[5]:
    out["summary_stale"] = True  # refresh did not write a new summary (e.g. another refresh holds the lock)
print(json.dumps(out, ensure_ascii=False))
PY
exit $RC
