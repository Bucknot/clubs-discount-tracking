"""DISABLED on this host.

The original module read browser cookies via the macOS Keychain. Reading browser cookies or
keychains is not permitted in this deployment, so this stub refuses every call.
"""
from __future__ import annotations

from typing import Any


class ChromeImportError(Exception):
    pass


def extract_cookies(domain: str, **_: Any) -> list[dict[str, Any]]:
    raise ChromeImportError("Browser-cookie import is disabled in this deployment.")
