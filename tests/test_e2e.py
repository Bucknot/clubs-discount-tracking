from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _bin_path(name: str) -> str:
    return str(Path(sys.executable).parent / name)


def _base_env(tmp_path: Path, **extra: str) -> dict[str, str]:
    env = os.environ.copy()
    env["CDT_DATA_DIR"] = str(tmp_path / "data")
    env["CDT_CONFIG_DIR"] = str(tmp_path / "config")
    env["CDT_DB_PATH"] = str(tmp_path / "data" / "clubs_discount.db")
    env["CDT_ENABLE_SEMANTIC_SEARCH"] = "false"
    env.update(extra)
    return env


def test_e2e_stdio_mcp_subprocess(tmp_path: Path):
    """Spawn real `cdt-serve --transport stdio`, run MCP handshake + tool calls, assert clean stdout."""
    env = _base_env(tmp_path, CDT_LOG_LEVEL="INFO")
    proc = subprocess.Popen(
        [_bin_path("cdt-serve"), "--transport", "stdio"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None

    def send(msg: dict) -> None:
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()

    def recv() -> dict:
        line = proc.stdout.readline()
        assert line, f"EOF on stdout; stderr={proc.stderr.read() if proc.stderr else ''}"
        return json.loads(line)

    try:
        # 1. MCP Initialize
        send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "e2e-test", "version": "1.0"},
                },
            }
        )
        init_resp = recv()
        assert init_resp["id"] == 1
        assert "result" in init_resp

        # 2. Initialized notification
        send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})

        # 3. tools/list
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        list_resp = recv()
        tools = {t["name"] for t in list_resp["result"]["tools"]}
        assert {"compare_merchant", "search_benefits", "manage_wallet", "get_diagnostics", "get_sync_health"} <= tools

        # 4. manage_wallet -> set priority clubs
        send(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "manage_wallet",
                    "arguments": {
                        "action": "set",
                        "club_ids": ["behatsdaa", "htzone", "bituach_yashir", "mizrahi_tefahot", "mami"],
                    },
                },
            }
        )
        wal_resp = recv()
        assert "behatsdaa" in str(wal_resp)

        # 5. compare_merchant with debug=True
        send(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "compare_merchant",
                    "arguments": {"merchant_name": "Fox", "purchase_amount_nis": 300, "debug": True},
                },
            }
        )
        cmp_resp = recv()
        payload_text = cmp_resp["result"]["content"][0]["text"]
        cmp_data = json.loads(payload_text)
        # Fresh DB without any synced issuer list: no instrument may be offered for Fox (no guessed links).
        assert cmp_data["best_deal"] is None
        assert cmp_data["total_wallet_deals"] == 0
        assert "debug_trace" in cmp_data
        assert cmp_data["debug_trace"]["total_ms"] >= 0

        # 6. get_diagnostics
        send(
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "get_diagnostics", "arguments": {}},
            }
        )
        diag_resp = recv()
        diag_data = json.loads(diag_resp["result"]["content"][0]["text"])
        assert diag_data["runtime"]["process_rss_mb"] > 0
        # Fresh DB, no sync yet: instrument links exist only when an issuer list was fetched (never from rules).
        assert diag_data["catalog_summary"]["two_hop_instrument_links"] == 0
    finally:
        proc.stdin.close()
        proc.terminate()
        proc.wait(timeout=5)

    # Confirm rotating log file was written
    log_file = tmp_path / "data" / "logs" / "clubs-discount-tracking.log"
    assert log_file.exists()
    assert "compare_merchant" in log_file.read_text(encoding="utf-8")


def test_e2e_live_http_server_metrics_and_idle_exit(tmp_path: Path):
    """Spawn real HTTP+MCP server, hit REST + /metrics + /v1/diagnostics + /mcp, verify idle auto-exit."""
    port = _free_port()
    token = "e2e-bearer-123"
    env = _base_env(tmp_path, CDT_API_TOKEN=token, CDT_LOG_FORMAT="json")
    proc = subprocess.Popen(
        [
            _bin_path("cdt-serve"),
            "--transport",
            "http",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--idle-exit-seconds",
            "2",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    base = f"http://127.0.0.1:{port}"
    hdr = {"Authorization": f"Bearer {token}"}

    try:
        # Wait for server startup
        ready = False
        for _ in range(40):
            try:
                r = httpx.get(f"{base}/healthz", timeout=1.0)
                if r.status_code == 200:
                    ready = True
                    break
            except Exception:
                time.sleep(0.15)
        assert ready, f"Server failed to start; stderr={proc.stderr.read() if proc.stderr else ''}"

        # Auth check
        assert httpx.get(f"{base}/v1/clubs", timeout=3.0).status_code == 401

        # Set wallet + compare merchant with debug trace
        assert (
            httpx.put(
                f"{base}/v1/wallet",
                headers=hdr,
                json={"club_ids": ["behatsdaa", "htzone", "bituach_yashir", "mizrahi_tefahot", "mami"]},
                timeout=3.0,
            ).status_code
            == 200
        )
        r_cmp = httpx.get(f"{base}/v1/compare", params={"merchant": "Castro", "amount": 200, "debug": "true"}, headers=hdr, timeout=3.0)
        assert r_cmp.status_code == 200
        cmp_body = r_cmp.json()
        assert cmp_body["best_deal"] is None  # no issuer list synced -> no guessed gift-card deal
        assert cmp_body["debug_trace"]["candidate_merchants"][0]["merchant_id"] == "castro"

        # Diagnostics JSON
        r_diag = httpx.get(f"{base}/v1/diagnostics", headers=hdr, timeout=3.0)
        assert r_diag.status_code == 200
        diag = r_diag.json()
        assert diag["runtime"]["process_rss_mb"] > 0
        assert diag["storage"]["db_size_mb"] > 0
        assert "compare_merchant" in diag["runtime"]["latencies"]

        # Prometheus /metrics
        r_met = httpx.get(f"{base}/metrics", headers=hdr, timeout=3.0)
        assert r_met.status_code == 200
        assert "cdt_process_rss_megabytes" in r_met.text
        assert "cdt_active_offers" in r_met.text
        assert 'cdt_http_requests_total{path="/v1/compare",status="200"}' in r_met.text

        # Streamable HTTP MCP endpoint over real TCP
        r_mcp = httpx.post(
            f"{base}/mcp",
            headers={**hdr, "Accept": "application/json, text/event-stream"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_diagnostics", "arguments": {}}},
            timeout=5.0,
        )
        assert r_mcp.status_code == 200
        assert "process_rss_mb" in r_mcp.text

        # Idle auto-exit check (watchdog checks every 10s, idle_exit=2s => should exit cleanly <= 14s)
        rc = proc.wait(timeout=15)
        assert rc in (0, -15, 143)
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=5)


def test_e2e_cli_auth_and_sync_health(tmp_path: Path):
    """Verify `cdt-auth` and `cdt-sync --health --json` CLI workflows end-to-end."""
    env = _base_env(tmp_path)

    r_init = subprocess.run([_bin_path("cdt-auth"), "init"], env=env, capture_output=True, text=True, check=True)
    assert "Vault initialized" in r_init.stdout

    cookies_file = tmp_path / "cookies.json"
    cookies_file.write_text(
        json.dumps([{"name": "sid", "value": "tok123", "domain": ".htzone.co.il"}]),
        encoding="utf-8",
    )
    r_imp = subprocess.run(
        [_bin_path("cdt-auth"), "import-cookies", "htzone", str(cookies_file)],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "Imported 1 cookies" in r_imp.stdout

    r_st = subprocess.run([_bin_path("cdt-auth"), "status"], env=env, capture_output=True, text=True, check=True)
    assert "htzone" in r_st.stdout

    r_health = subprocess.run(
        [_bin_path("cdt-sync"), "--health", "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    health_data = json.loads(r_health.stdout)
    assert "summary" in health_data
    assert "clubs" in health_data
