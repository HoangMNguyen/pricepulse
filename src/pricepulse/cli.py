"""Developer CLI: the same service functions the Lambdas call, runnable locally."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import typer

app = typer.Typer(no_args_is_help=True, add_completion=False)


@app.callback()
def _setup(verbose: bool = typer.Option(False, "--verbose", "-v")) -> None:
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO, format="%(message)s")


@app.command()
def scrape(
    source: str = typer.Option(..., help="retailer code (a key of pricepulse.sources.SOURCES)"),
) -> None:
    """Fetch a retailer and store the raw payload; prints the raw object key."""
    from pricepulse.services.ingest import run_scrape

    typer.echo(run_scrape(source))


@app.command()
def process(key: str = typer.Option(..., help="raw object key from `scrape`")) -> None:
    """Load a raw payload into Postgres, compute alerts; prints the ProcessResult as JSON."""
    from pricepulse.services.ingest import run_process

    typer.echo(json.dumps(run_process(key).to_dict(), indent=2))


@app.command()
def run(
    source: str = typer.Option(..., help="retailer code (a key of pricepulse.sources.SOURCES)"),
) -> None:
    """scrape + process in one go."""
    from pricepulse.services.ingest import run_process, run_scrape

    typer.echo(json.dumps(run_process(run_scrape(source)).to_dict(), indent=2))


@app.command()
def notify(
    key_json: Path = typer.Option(..., exists=True, help="file with a ProcessResult JSON"),
    dry_run: bool = typer.Option(False, "--dry-run", help="print digests instead of sending"),
) -> None:
    """Build per-recipient digests from a ProcessResult and send them via SES."""
    from pricepulse.config import get_settings
    from pricepulse.services.digest import build_digests
    from pricepulse.services.ingest import ProcessResult
    from pricepulse.services.mail import render_text
    from pricepulse.services.notify import run_notify

    settings = get_settings()
    result = ProcessResult.from_dict(json.loads(key_json.read_text()))
    if dry_run:
        digests = build_digests(result, settings.alert_recipients)
        for to, digest in digests.items():
            typer.echo(f"--- to: {to}\n{render_text(digest)}")
        typer.echo(f"{len(digests)} digest(s) (dry run)")
        return
    typer.echo(f"sent {run_notify(result, settings)} email(s)")


@app.command()
def migrate() -> None:
    """alembic upgrade head."""
    from pricepulse.services.migrate import upgrade_head

    upgrade_head()


@app.command()
def serve(port: int = 8000) -> None:
    """Run the API + dashboard with uvicorn (dev only)."""
    import uvicorn

    uvicorn.run("pricepulse.api.app:create_app", factory=True, reload=True, port=port)


if __name__ == "__main__":
    app()
