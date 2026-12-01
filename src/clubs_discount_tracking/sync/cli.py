from __future__ import annotations

import json
import logging
import typer
from rich.console import Console
from rich.table import Table

from clubs_discount_tracking.config import get_settings
from clubs_discount_tracking.db.connection import init_db
from clubs_discount_tracking.observability import setup_logging
from clubs_discount_tracking.search.engine import SearchEngine
from clubs_discount_tracking.sync.pipeline import run_sync

app = typer.Typer(help="Run nightly or targeted club catalog synchronization for clubs-discount-tracking.")
console = Console()


@app.callback(invoke_without_command=True)
def main(
    clubs: str | None = typer.Option(
        None, "--clubs", "-c", help="Comma-separated connector or club IDs (e.g. hvr_public,yoter,mami_public,paisplus)"
    ),
    no_auth: bool = typer.Option(False, "--no-auth", help="Skip authenticated Tier 3 connectors"),
    skip_embeddings: bool = typer.Option(False, "--skip-embeddings", help="Skip local ONNX embedding pass"),
    force: bool = typer.Option(False, "--force", help="Bypass regression quarantine guard"),
    max_pages: int | None = typer.Option(None, "--max-pages", help="Limit crawled pages per club"),
    health: bool = typer.Option(False, "--health", help="Show current database & source health without syncing"),
    as_json: bool = typer.Option(False, "--json", help="Emit JSON output"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose logging"),
) -> None:
    settings = get_settings()
    setup_logging(
        log_dir=settings.log_dir,
        level="INFO" if verbose else settings.log_level,
        json_format=settings.log_json,
        stderr_enabled=not as_json,
    )
    conn = init_db(settings.resolved_db_path)

    try:
        if health:
            engine = SearchEngine(conn, embedder=None, stale_after_hours=settings.stale_after_hours)
            report = engine.get_sync_health()
            if as_json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
                return
            s = report["summary"]
            console.print(
                f"[bold]DB:[/bold] {settings.resolved_db_path} | "
                f"Active offers: [green]{s['active_offers']}[/green] | "
                f"Merchants: [cyan]{s['canonical_merchants']}[/cyan] | "
                f"Two-hop links: [magenta]{s['two_hop_instrument_links']}[/magenta] | "
                f"Embedded: [blue]{s['embedded_offers']}[/blue]"
            )
            table = Table(title="Club Sync Health")
            table.add_column("Club")
            table.add_column("Auth Mode")
            table.add_column("Offers", justify="right")
            table.add_column("Two-Hop", justify="right")
            table.add_column("Last Status")
            table.add_column("Last Sync")
            for c in report["clubs"]:
                ls = c.get("last_sync") or {}
                table.add_row(
                    c["id"],
                    c["auth_mode"],
                    str(c["active_offers"]),
                    str(c["instrument_merchants"]),
                    ls.get("status", "-"),
                    ls.get("finished_at", "-"),
                )
            console.print(table)
            return

        filter_ids = [x.strip() for x in clubs.split(",") if x.strip()] if clubs else None
        summary = run_sync(
            conn,
            settings,
            connector_ids=filter_ids,
            include_auth=not no_auth,
            skip_embeddings=skip_embeddings,
            force=force,
            max_pages=max_pages,
        )
        if as_json:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return

        table = Table(title="cdt-sync Run Summary")
        table.add_column("Connector", style="cyan")
        table.add_column("Club")
        table.add_column("Status")
        table.add_column("Offers", justify="right")
        table.add_column("Two-Hop", justify="right")
        table.add_column("Added/Upd/Off", justify="right")
        for r in summary["results"]:
            st = r["status"]
            color = "green" if st == "success" else ("yellow" if st in ("quarantined", "auth_expired") else "red")
            table.add_row(
                r["connector_id"],
                r["club_id"],
                f"[{color}]{st}[/{color}]",
                str(r.get("fetched_offers", 0)),
                str(r.get("instrument_merchants", 0)),
                f"{r.get('added', 0)}/{r.get('updated', 0)}/{r.get('deactivated', 0)}",
            )
        console.print(table)
        console.print(f"[dim]New embeddings computed: {summary['embedded_new_offers']}[/dim]")
    finally:
        conn.close()


if __name__ == "__main__":
    app()
