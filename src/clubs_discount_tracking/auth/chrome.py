"""Read a club's cookies from the user's local Chrome profile (macOS).

Chrome encrypts cookie values with a key held in the login Keychain ("Chrome Safe Storage");
macOS asks the user to approve that access. Only cookies for the requested domain are read
and nothing is printed except cookie names.
"""
from __future__ import annotations

import glob
import hashlib
import os
import shutil
import sqlite3
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

CHROME_DIR = Path.home() / "Library" / "Application Support" / "Google" / "Chrome"
_SAMESITE = {0: "None", 1: "Lax", 2: "Strict"}


class ChromeImportError(Exception):
    pass


def _safe_storage_key() -> bytes:
    res = subprocess.run(
        ["security", "find-generic-password", "-w", "-s", "Chrome Safe Storage", "-a", "Chrome"],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise ChromeImportError(f"Keychain access to 'Chrome Safe Storage' failed: {res.stderr.strip() or 'denied'}")
    return PBKDF2HMAC(hashes.SHA1(), 16, b"saltysalt", 1003).derive(res.stdout.strip().encode())  # Chrome's fixed KDF (read-only use)


def _decrypt(key: bytes, host: str, encrypted: bytes) -> str:
    if encrypted[:3] not in (b"v10", b"v11"):
        return encrypted.decode("utf-8", "ignore")
    dec = Cipher(algorithms.AES(key), modes.CBC(b" " * 16)).decryptor()  # decrypt-only; Chrome's format fixes the IV
    plain = dec.update(encrypted[3:]) + dec.finalize()
    plain = plain[: -plain[-1]]
    if plain[:32] == hashlib.sha256(host.encode()).digest():  # Chrome >= 130 prepends a host hash
        plain = plain[32:]
    return plain.decode("utf-8", "ignore")


def extract_cookies(domain: str, *, chrome_dir: Path = CHROME_DIR) -> list[dict[str, Any]]:
    """Cookies for `domain` (and subdomains) from the Chrome profile that holds the most of them."""
    dbs = glob.glob(str(chrome_dir / "*" / "Network" / "Cookies")) + glob.glob(str(chrome_dir / "*" / "Cookies"))
    if not dbs:
        raise ChromeImportError(f"No Chrome cookie database found under {chrome_dir}")
    key = _safe_storage_key()
    best: list[tuple] = []
    for db in dbs:
        fd, tmp = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            shutil.copy(db, tmp)  # Chrome keeps the live DB locked
            conn = sqlite3.connect(tmp)
            try:
                rows = conn.execute(
                    "SELECT host_key, name, encrypted_value, value, path, is_secure, is_httponly, expires_utc, samesite "
                    "FROM cookies WHERE host_key LIKE ?",
                    (f"%{domain}",),
                ).fetchall()
            finally:
                conn.close()
        finally:
            Path(tmp).unlink(missing_ok=True)
        if len(rows) > len(best):
            best = rows
    cookies: list[dict[str, Any]] = []
    for host, name, enc, val, path, secure, httponly, expires, samesite in best:
        cookie: dict[str, Any] = {
            "name": name,
            "value": val or _decrypt(key, host, enc),
            "domain": host,
            "path": path,
            "secure": bool(secure),
            "httpOnly": bool(httponly),
            "sameSite": _SAMESITE.get(samesite, "Lax"),
        }
        if expires:
            cookie["expires"] = expires / 1e6 - 11644473600  # WebKit epoch -> unix
        cookies.append(cookie)
    return cookies
