from __future__ import annotations

import logging
import os
import socket
import typer
import uvicorn

from clubs_discount_tracking.config import get_settings
from clubs_discount_tracking.observability import setup_logging
from clubs_discount_tracking.server.api import create_app
from clubs_discount_tracking.server.mcp_server import ServiceRuntime, create_mcp_server

app = typer.Typer(help="Serve clubs-discount-tracking via stdio MCP (for OpenClaw) or HTTP REST + Streamable HTTP MCP.")


@app.callback(invoke_without_command=True)
def main(
    transport: str = typer.Option("stdio", "--transport", "-t", help="'stdio' (zero idle RAM for OpenClaw) or 'http'"),
    host: str | None = typer.Option(None, "--host", help="Bind host for HTTP mode"),
    port: int | None = typer.Option(None, "--port", help="Bind port for HTTP mode"),
    idle_exit_seconds: int | None = typer.Option(
        None, "--idle-exit-seconds", help="Auto-exit after N idle seconds (use with systemd socket activation)"
    ),
    systemd_socket: bool = typer.Option(False, "--systemd-socket", help="Accept pre-opened socket from systemd LISTEN_FDS"),
) -> None:
    settings = get_settings()
    setup_logging(
        log_dir=settings.log_dir,
        level=settings.log_level,
        json_format=settings.log_json,
        stderr_enabled=True,  # Always stderr + rotating file; NEVER stdout (safe for stdio MCP)
    )
    if idle_exit_seconds is not None:
        settings.idle_exit_seconds = idle_exit_seconds

    if transport == "stdio":
        runtime = ServiceRuntime(settings=settings)
        try:
            mcp = create_mcp_server(runtime)
            mcp.run(transport="stdio")
        finally:
            runtime.close()
        return

    if transport == "http":
        runtime = ServiceRuntime(settings=settings)
        fastapi_app = create_app(runtime=runtime)
        bind_host = host or settings.host
        bind_port = port or settings.port

        if systemd_socket and int(os.environ.get("LISTEN_FDS", "0")) >= 1:
            # systemd passes first listening socket at file descriptor 3
            sock = socket.fromfd(3, socket.AF_INET, socket.SOCK_STREAM)
            config = uvicorn.Config(fastapi_app, log_level="warning")
            server = uvicorn.Server(config)
            try:
                server.run(sockets=[sock])
            finally:
                runtime.close()
            return

        try:
            uvicorn.run(fastapi_app, host=bind_host, port=bind_port, log_level="warning")
        finally:
            runtime.close()
        return

    raise typer.BadParameter("transport must be 'stdio' or 'http'")


if __name__ == "__main__":
    app()
