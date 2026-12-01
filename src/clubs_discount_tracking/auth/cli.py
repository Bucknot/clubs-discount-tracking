from __future__ import annotations

from pathlib import Path
import typer
from rich.console import Console
from rich.table import Table

from clubs_discount_tracking.auth.vault import AuthVault, VaultError
from clubs_discount_tracking.config import get_settings

app = typer.Typer(help="Manage encrypted club credentials and browser sessions for clubs-discount-tracking.")
console = Console()


def _get_vault() -> AuthVault:
    s = get_settings()
    return AuthVault(s.vault_path, s.vault_key_path, env_key=s.vault_key)


def _login_behatsdaa_api(vault: AuthVault, member_id: str | None, code: str | None, send_only: bool) -> None:
    """Request an SMS code, then take it from --code or wait for it to be typed; store the session."""
    from clubs_discount_tracking.auth.behatsdaa_login import LoginError, request_login_code, submit_login_code

    try:
        if code is None:  # step 1 (also the first half of the interactive flow)
            saved = ((vault.get_club("behatsdaa") or {}).get("credentials") or {}).get("id_number")
            member_id = (member_id or saved or typer.prompt("National ID (teudat zehut)")).strip()
            contact = request_login_code(vault, member_id)
            console.print(f"[green]A one-time code was sent[/green]{f' ({contact})' if contact else ''}.")
            if send_only:
                console.print("Now run: cdt-auth login behatsdaa --code <CODE>")
                return
            code = typer.prompt("Enter the code")
        count = submit_login_code(vault, code.strip())
    except LoginError as exc:
        console.print(f"[red]Login failed:[/red] {exc}")
        raise typer.Exit(1)
    console.print(f"[green]Authenticated behatsdaa[/green] ({count} cookies saved to the vault).")


def _login_htzone_api(vault: AuthVault, email: str | None, password: str | None) -> None:
    """Sign in to HTZone with email + password and store the session (and the credentials for nightly re-login)."""
    from clubs_discount_tracking.auth.htzone_login import LoginError, login_and_store

    saved = (vault.get_club("htzone") or {}).get("credentials") or {}
    email = email or saved.get("username") or typer.prompt("HTZone email")
    password = password or saved.get("password") or typer.prompt("HTZone password", hide_input=True)
    try:
        count = login_and_store(vault, email, password)
    except LoginError as exc:
        console.print(f"[red]Login failed:[/red] {exc}")
        raise typer.Exit(1)
    console.print(f"[green]Authenticated htzone[/green] ({count} cookies saved to the vault).")


@app.command("init")
def cmd_init() -> None:
    """Initialize encrypted vault and master key (chmod 0600)."""
    vault = _get_vault()
    path = vault.init()
    console.print(f"[green]Vault initialized at[/green] {path}")
    console.print(f"[dim]Key stored at {vault.key_path} (chmod 0600). Keep backups secure.[/dim]")


@app.command("set-creds")
def cmd_set_creds(
    club_id: str = typer.Argument(..., help="Club ID (e.g. behatsdaa, htzone, bituach_yashir, mizrahi_tefahot, mami)"),
    username: str | None = typer.Option(None, "--username", "-u", help="Email or username"),
    id_number: str | None = typer.Option(None, "--id-number", help="Israeli Teudat Zehut (9 digits)"),
    phone: str | None = typer.Option(None, "--phone", help="Mobile phone for OTP clubs"),
    ask_password: bool = typer.Option(True, "--password/--no-password", help="Prompt securely for password"),
) -> None:
    """Store encrypted login credentials for a club."""
    vault = _get_vault()
    password = typer.prompt("Password", hide_input=True) if ask_password else None
    vault.set_credentials(
        club_id,
        username=username,
        id_number=id_number,
        phone=phone,
        password=password,
    )
    console.print(f"[green]Saved encrypted credentials for[/green] [bold]{club_id}[/bold]")


@app.command("import-cookies")
def cmd_import_cookies(
    club_id: str = typer.Argument(..., help="Club ID (e.g. behatsdaa, htzone, bituach_yashir, mizrahi_tefahot, mami)"),
    cookies_file: Path = typer.Argument(..., exists=True, readable=True, help="Cookie-Editor JSON or Playwright storage_state JSON"),
) -> None:
    """Import exported desktop browser cookies into the encrypted vault (recommended for SMS-OTP/WAF clubs)."""
    vault = _get_vault()
    try:
        count = vault.import_cookies_file(club_id, cookies_file)
        console.print(f"[green]Imported {count} cookies for[/green] [bold]{club_id}[/bold]")
    except VaultError as exc:
        console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(1)


@app.command("import-chrome")
def cmd_import_chrome(
    club_id: str = typer.Argument(..., help="Club ID (e.g. behatsdaa)"),
) -> None:
    """Copy the club's cookies from your local Chrome profile (macOS) into the encrypted vault.

    Log in to the club site in Chrome first. Existing localStorage entries saved in the vault are kept.
    """
    from urllib.parse import urlparse

    from clubs_discount_tracking.auth.chrome import ChromeImportError, extract_cookies
    from clubs_discount_tracking.connectors.registry import get_auth_connector

    vault = _get_vault()
    connector = get_auth_connector(club_id, vault)
    if connector is None or not connector.login_url:
        console.print(f"[red]No authenticated connector with a login URL for club_id='{club_id}'[/red]")
        raise typer.Exit(1)
    host = urlparse(connector.login_url).hostname or ""
    domain = ".".join(host.split(".")[-3:]) if host.endswith(".org.il") or host.endswith(".co.il") else ".".join(host.split(".")[-2:])
    try:
        cookies = extract_cookies(domain)
    except ChromeImportError as exc:
        console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(1)
    if not cookies:
        console.print(f"[yellow]No Chrome cookies for {domain}. Log in to the site in Chrome first.[/yellow]")
        raise typer.Exit(1)
    previous = (vault.get_club(club_id) or {}).get("storage_state") or {}
    vault.set_storage_state(club_id, {"cookies": cookies, "origins": previous.get("origins", [])})
    console.print(f"[green]Imported {len(cookies)} cookies for[/green] [bold]{club_id}[/bold] from Chrome: {sorted({c['name'] for c in cookies})}")


@app.command("login")
def cmd_login(
    club_id: str = typer.Argument(..., help="Club ID to authenticate interactively"),
    headed: bool = typer.Option(False, "--headed", help="Show browser window (use on desktop, omit over SSH)"),
    member_id: str | None = typer.Option(None, "--id", help="National ID for API/OTP login (default: saved id_number, else prompt)"),
    code: str | None = typer.Option(None, "--code", help="One-time code from the SMS (second step; for scripts/agents)"),
    send_only: bool = typer.Option(False, "--send-only", help="Only request the SMS code, then exit (first step; for scripts/agents)"),
    email: str | None = typer.Option(None, "--email", help="HTZone account email (default: the one saved in the vault)"),
    password: str | None = typer.Option(None, "--password", help="HTZone password. Visible in shell history; omit to be prompted"),
    browser: bool = typer.Option(False, "--browser", help="Force the browser-based login even where an API login exists"),
) -> None:
    """Interactive login: API + SMS code where supported (behatsdaa), otherwise a browser flow."""
    from clubs_discount_tracking.connectors.registry import get_auth_connector

    vault = _get_vault()
    if club_id.lower() == "htzone" and not browser:
        _login_htzone_api(vault, email, password)
        return
    if club_id.lower() == "behatsdaa" and not browser:
        _login_behatsdaa_api(vault, member_id, code, send_only)
        return
    connector = get_auth_connector(club_id, vault)
    if connector is None:
        console.print(f"[red]No authenticated connector registered for club_id='{club_id}'[/red]")
        raise typer.Exit(1)

    ok, msg = connector.interactive_login(headed=headed)
    if ok:
        console.print(f"[green]Authenticated {club_id}:[/green] {msg}")
    else:
        console.print(f"[yellow]Authentication incomplete for {club_id}:[/yellow] {msg}")
        raise typer.Exit(1)


@app.command("remove")
def cmd_remove(club_id: str = typer.Argument(..., help="Club ID to remove from vault")) -> None:
    """Remove stored credentials and session cookies for a club."""
    vault = _get_vault()
    if vault.remove_club(club_id):
        console.print(f"[green]Removed {club_id} from vault.[/green]")
    else:
        console.print(f"[yellow]{club_id} was not present in vault.[/yellow]")


@app.command("status")
def cmd_status() -> None:
    """Display configured authenticated clubs without revealing secrets."""
    vault = _get_vault()
    rows = vault.list_status()
    table = Table(title="cdt-auth Vault Status")
    table.add_column("Club ID", style="cyan")
    table.add_column("Credentials")
    table.add_column("Session Cookies")
    table.add_column("Session Updated")
    for r in rows:
        table.add_row(
            r["club_id"],
            "yes" if r["has_credentials"] else "no",
            f"{r['cookie_count']} cookies" if r["has_session_cookies"] else "none",
            r["session_updated_at"] or "-",
        )
    console.print(table)


if __name__ == "__main__":
    app()
