from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from clubs_discount_tracking.models import utc_now_iso


class VaultError(RuntimeError):
    pass


class AuthVault:
    """
    Fernet-encrypted local vault storing per-club credentials and Playwright
    `storage_state` sessions (cookies + localStorage).
    Files are strictly enforced to chmod 0600.
    """

    def __init__(self, vault_path: Path, key_path: Path, env_key: str | None = None) -> None:
        self.vault_path = vault_path
        self.key_path = key_path
        self._env_key = env_key

    def _get_or_create_key(self, create: bool = False) -> bytes:
        if self._env_key:
            return self._env_key.encode("utf-8")
        if self.key_path.exists():
            return self.key_path.read_bytes().strip()
        if not create:
            raise VaultError(
                f"Vault key not found at {self.key_path}. Run `cdt-auth init` or set CDT_VAULT_KEY."
            )
        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        key = Fernet.generate_key()
        self.key_path.write_bytes(key)
        os.chmod(self.key_path, stat.S_IRUSR | stat.S_IWUSR)
        return key

    def init(self) -> Path:
        key = self._get_or_create_key(create=True)
        if not self.vault_path.exists():
            self._save_dict({"clubs": {}}, key)
        return self.vault_path

    def _load_dict(self) -> dict[str, Any]:
        if not self.vault_path.exists():
            return {"clubs": {}}
        key = self._get_or_create_key(create=False)
        try:
            raw = Fernet(key).decrypt(self.vault_path.read_bytes())
            data = json.loads(raw.decode("utf-8"))
            if "clubs" not in data:
                data["clubs"] = {}
            return data
        except InvalidToken as exc:
            raise VaultError("Failed to decrypt vault: invalid CDT_VAULT_KEY or corrupted vault.enc") from exc

    def _save_dict(self, data: dict[str, Any], key: bytes | None = None) -> None:
        k = key or self._get_or_create_key(create=True)
        self.vault_path.parent.mkdir(parents=True, exist_ok=True)
        # ASCII-escaped on purpose: site data (localStorage) may hold lone surrogates that UTF-8 cannot encode
        token = Fernet(k).encrypt(json.dumps(data).encode("utf-8"))
        tmp = self.vault_path.with_suffix(".enc.tmp")
        tmp.write_bytes(token)
        os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
        tmp.replace(self.vault_path)

    def get_club(self, club_id: str) -> dict[str, Any] | None:
        if not self.vault_path.exists():
            return None
        return self._load_dict()["clubs"].get(club_id.lower())

    def set_credentials(
        self,
        club_id: str,
        *,
        username: str | None = None,
        id_number: str | None = None,
        phone: str | None = None,
        password: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        data = self._load_dict()
        cid = club_id.lower()
        entry = data["clubs"].get(cid, {})
        creds = entry.get("credentials", {})
        if username is not None:
            creds["username"] = username
        if id_number is not None:
            creds["id_number"] = id_number
        if phone is not None:
            creds["phone"] = phone
        if password is not None:
            creds["password"] = password
        if extra:
            creds.update(extra)
        entry["credentials"] = creds
        entry["updated_at"] = utc_now_iso()
        data["clubs"][cid] = entry
        self._save_dict(data)

    def set_storage_state(self, club_id: str, storage_state: dict[str, Any]) -> None:
        data = self._load_dict()
        cid = club_id.lower()
        entry = data["clubs"].get(cid, {})
        entry["storage_state"] = storage_state
        entry["session_updated_at"] = utc_now_iso()
        entry["updated_at"] = utc_now_iso()
        data["clubs"][cid] = entry
        self._save_dict(data)

    def import_cookies_file(self, club_id: str, cookies_path: Path) -> int:
        """
        Import either:
          - A Playwright storage_state JSON (`{"cookies": [...], "origins": [...]}`), OR
          - A browser Cookie-Editor / EditThisCookie JSON array (`[{"name":..., "value":..., "domain":...}]`)
        """
        raw = json.loads(cookies_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and "cookies" in raw:
            state = raw
        elif isinstance(raw, list):
            pw_cookies = []
            for c in raw:
                if not isinstance(c, dict) or not c.get("name") or not c.get("domain"):
                    continue
                same_site = str(c.get("sameSite") or "Lax").capitalize()
                if same_site not in ("Strict", "Lax", "None"):
                    same_site = "Lax"
                cookie_obj: dict[str, Any] = {
                    "name": c["name"],
                    "value": str(c.get("value", "")),
                    "domain": c["domain"],
                    "path": c.get("path", "/"),
                    "httpOnly": bool(c.get("httpOnly", False)),
                    "secure": bool(c.get("secure", True)),
                    "sameSite": same_site,
                }
                exp = c.get("expirationDate") or c.get("expires")
                if exp is not None:
                    try:
                        cookie_obj["expires"] = float(exp)
                    except (ValueError, TypeError):
                        pass
                pw_cookies.append(cookie_obj)
            state = {"cookies": pw_cookies, "origins": []}
        else:
            raise VaultError("Unsupported cookies JSON format. Expected Playwright storage_state or cookie list.")

        self.set_storage_state(club_id, state)
        return len(state.get("cookies", []))

    def remove_club(self, club_id: str) -> bool:
        data = self._load_dict()
        existed = club_id.lower() in data["clubs"]
        data["clubs"].pop(club_id.lower(), None)
        if existed:
            self._save_dict(data)
        return existed

    def list_status(self) -> list[dict[str, Any]]:
        if not self.vault_path.exists():
            return []
        clubs = self._load_dict()["clubs"]
        out: list[dict[str, Any]] = []
        for cid, entry in sorted(clubs.items()):
            state = entry.get("storage_state") or {}
            creds = entry.get("credentials") or {}
            out.append(
                {
                    "club_id": cid,
                    "has_credentials": bool(creds),
                    "has_session_cookies": bool(state.get("cookies")),
                    "cookie_count": len(state.get("cookies", [])),
                    "session_updated_at": entry.get("session_updated_at"),
                    "updated_at": entry.get("updated_at"),
                }
            )
        return out
