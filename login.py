#!/usr/bin/env python3
"""Box-side login helper for clubs-discount-tracking (NOT an MCP tool).

  login.sh behatsdaa request          # env BEHATSDAA_ID  -> the site sends an SMS code to the member's phone
  login.sh behatsdaa submit [CODE]    # CODE as argument or env BEHATSDAA_CODE
  login.sh htzone [--save-credentials]  # env HTZONE_USER (email), HTZONE_PASSWORD
  login.sh credentials <club_id>      # generic login-only clubs: env CDT_<CLUB>_USER / CDT_<CLUB>_ID / CDT_<CLUB>_PHONE / CDT_<CLUB>_PASSWORD
                                      #   (e.g. CDT_BITUACH_YASHIR_ID) are stored in the vault; nothing is printed
  login.sh clubs                      # list every club the code supports and how it logs in
  login.sh status                     # which sessions exist, their age and cookie expiry (no secrets)

Credentials come ONLY from environment variables and are never printed or logged. Sessions are stored in the
local vault (state/config/vault.enc, Fernet-encrypted, chmod 600). Passwords are NOT saved unless
--save-credentials is given.
"""
from __future__ import annotations

import os
import stat
import sys
import time
from datetime import datetime, timezone

from clubs_discount_tracking.auth.behatsdaa_login import PENDING_TTL_SECONDS, BehatsdaaOtpLogin, LoginError as BhError
from clubs_discount_tracking.auth.htzone_login import HTZoneLogin, LoginError as HtError
from clubs_discount_tracking.auth.vault import AuthVault
from clubs_discount_tracking.config import get_settings


def _vault() -> AuthVault:
    s = get_settings()
    s.config_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(s.config_dir, 0o700)
    return AuthVault(s.vault_path, s.vault_key_path, env_key=s.vault_key)


def _harden() -> None:
    s = get_settings()
    for p in (s.vault_path, s.vault_key_path):
        if p.exists():
            os.chmod(p, stat.S_IRUSR | stat.S_IWUSR)


def _need(name: str) -> str:
    v = os.environ.get(name, "").strip()
    if not v:
        print(f"ERROR: environment variable {name} is not set", file=sys.stderr)
        sys.exit(2)
    return v


def behatsdaa_request() -> int:
    member_id = _need("BEHATSDAA_ID")
    vault = _vault()
    try:
        with BehatsdaaOtpLogin(member_id) as login:
            contact = login.send_code()
            pending = {
                "member_id": login.member_id,
                "at": time.time(),
                "cookies": [
                    {"name": c.name, "value": c.value, "domain": c.domain, "path": c.path or "/"} for c in login.client.cookies.jar
                ],
            }
    except BhError as exc:
        print(f"Behatsdaa refused the code request: {exc}", file=sys.stderr)
        return 1
    vault.set_credentials("behatsdaa", extra={"pending_login": pending})
    _harden()
    print(f"OK: SMS code requested (sent to: {contact or 'the phone number on the member record'}). "
          f"Valid ~{PENDING_TTL_SECONDS // 60} minutes. Next: login.sh behatsdaa submit <code>")
    return 0


def behatsdaa_submit(code: str | None) -> int:
    code = (code or os.environ.get("BEHATSDAA_CODE", "")).strip()
    if not code:
        print("ERROR: pass the code as an argument or set BEHATSDAA_CODE", file=sys.stderr)
        return 2
    vault = _vault()
    creds = (vault.get_club("behatsdaa") or {}).get("credentials") or {}
    pending = creds.get("pending_login")
    if not pending or time.time() - float(pending.get("at", 0)) > PENDING_TTL_SECONDS:
        print("ERROR: no recent code request. Run: login.sh behatsdaa request", file=sys.stderr)
        return 1
    try:
        with BehatsdaaOtpLogin(pending["member_id"]) as login:
            for c in pending["cookies"]:
                login.client.cookies.set(c["name"], c["value"], domain=c["domain"], path=c["path"])
            state = login.verify_code(code)
    except BhError as exc:
        print(f"Behatsdaa rejected the code: {exc}", file=sys.stderr)
        return 1
    vault.set_credentials("behatsdaa", extra={"pending_login": None})  # the national ID is not kept
    vault.set_storage_state("behatsdaa", state)
    _harden()
    tok = next((c for c in state["cookies"] if c["name"] == "AccessToken"), {})
    exp = tok.get("expires")
    when = datetime.fromtimestamp(exp, timezone.utc).isoformat() if exp and exp > 0 else "session cookie (no fixed expiry)"
    print(f"OK: Behatsdaa session stored ({len(state['cookies'])} cookies). AccessToken expiry: {when}")
    return 0


def htzone_login(save: bool) -> int:
    user = _need("HTZONE_USER")
    password = _need("HTZONE_PASSWORD")
    vault = _vault()
    try:
        with HTZoneLogin(user, password) as login:
            state = login.login()
    except HtError as exc:
        print(f"HTZone login failed: {exc}", file=sys.stderr)
        return 1
    if save:
        vault.set_credentials("htzone", username=user, password=password)
    vault.set_storage_state("htzone", state)
    _harden()
    exp = next((c for c in state["cookies"] if c["name"] == "htz_session_exp"), None)
    print(f"OK: HTZone session stored ({len(state['cookies'])} cookies); credentials saved: {save}; "
          f"htz_session_exp cookie present: {bool(exp)}")
    return 0


def credentials(club_id: str) -> int:
    """Store credentials for a login-only club from env vars (never printed). The generic adapters use them for a form login;
    OTP-only clubs (e.g. bituach_yashir: national ID + SMS code) still need an interactive/OTP step."""
    from clubs_discount_tracking.connectors.registry import AUTH_CONNECTOR_CLASSES
    known = {c.club_id for c in AUTH_CONNECTOR_CLASSES}
    cid = club_id.strip().lower()
    if cid not in known or cid in ("behatsdaa", "htzone"):
        print(f"ERROR: unknown/other-flow club '{club_id}'. Generic login-only clubs: {', '.join(sorted(known - {'behatsdaa', 'htzone'}))}", file=sys.stderr)
        return 2
    pre = "CDT_" + cid.upper() + "_"
    vals = {k: os.environ.get(pre + k.upper(), "").strip() for k in ("user", "id", "phone", "password")}
    if not any(vals.values()):
        print(f"ERROR: set at least one of {pre}USER, {pre}ID, {pre}PHONE, {pre}PASSWORD", file=sys.stderr)
        return 2
    _vault().set_credentials(cid, username=vals["user"] or None, id_number=vals["id"] or None,
                             phone=vals["phone"] or None, password=vals["password"] or None)
    _harden()
    print(f"OK: stored credential fields for {cid}: {', '.join(k for k, v in vals.items() if v)}")
    return 0


def clubs_table() -> int:
    from clubs_discount_tracking.connectors.registry import AUTH_CONNECTOR_CLASSES, PUBLIC_CONNECTOR_CLASSES
    vault = _vault()
    have = {r["club_id"] for r in vault.list_status()}
    print("PUBLIC (always in the nightly run):")
    for c in PUBLIC_CONNECTOR_CLASSES:
        print(f"  {c.connector_id:22s} club={c.club_id}")
    print("LOGIN (run when a session/credentials exist in the vault):")
    for c in AUTH_CONNECTOR_CLASSES:
        print(f"  {c.connector_id:22s} club={c.club_id:14s} login_url={getattr(c, 'login_url', '')}  vault={'yes' if c.club_id in have else 'no'}")
    return 0


def status() -> int:
    vault = _vault()
    rows = vault.list_status()
    if not rows:
        print("vault empty: no club sessions stored")
        return 0
    for r in rows:
        club = vault.get_club(r["club_id"]) or {}
        cookies = (club.get("storage_state") or {}).get("cookies", [])
        exps = [c.get("expires") for c in cookies if c.get("expires") and c["expires"] > 0]
        soonest = datetime.fromtimestamp(min(exps), timezone.utc).isoformat() if exps else "n/a"
        print(f"{r['club_id']}: cookies={r['cookie_count']} session_updated={r['session_updated_at']} "
              f"earliest_cookie_expiry={soonest} password_saved={bool((club.get('credentials') or {}).get('password'))}")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "behatsdaa" and argv[1] == "request":
        return behatsdaa_request()
    if len(argv) >= 2 and argv[0] == "behatsdaa" and argv[1] == "submit":
        return behatsdaa_submit(argv[2] if len(argv) > 2 else None)
    if argv and argv[0] == "htzone":
        return htzone_login("--save-credentials" in argv[1:])
    if len(argv) >= 2 and argv[0] == "credentials":
        return credentials(argv[1])
    if argv and argv[0] == "clubs":
        return clubs_table()
    if argv and argv[0] == "status":
        return status()
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
