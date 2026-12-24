"""Typer CLI for the lean Sarkari Saaf recruitment parser."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from parser.config import REPO_ROOT, load_config, resolve_path
from parser.draft import (
    DraftStatus,
    draft_to_job_yaml,
    export_draft_yaml,
    get_draft,
    init_db,
    list_drafts,
    set_draft_status,
)
from parser.pipeline import run_pipeline

app = typer.Typer(help="Lean recruitment notification parser")
console = Console()


def _get_session_factory(config_path: Path | None = None):
    config = load_config(config_path)
    db_path = resolve_path(config.get("paths", {}).get("db_path", "data/drafts.db"))
    return init_db(db_path)


@app.command()
def run(
    limit: Annotated[int, typer.Option(help="Max PDFs to process")] = 10,
    config: Annotated[Path | None, typer.Option(help="Path to config.yaml")] = None,
    inbox: Annotated[
        bool, typer.Option(help="Process already-downloaded PDFs from parser/inbox")
    ] = False,
    pdf_dir: Annotated[
        Path | None, typer.Option(help="Process PDFs from a specific local directory")
    ] = None,
    reprocess: Annotated[
        bool, typer.Option(help="Reprocess PDFs already in drafts.db")
    ] = False,
) -> None:
    """Fetch new PDFs (or read local inbox), extract, and create drafts."""
    summary = asyncio.run(
        run_pipeline(
            config_path=config,
            limit=limit,
            pdf_dir=pdf_dir,
            from_inbox=inbox,
            reprocess=reprocess,
            on_progress=console.print,
        )
    )
    console.print(
        f"[bold]Done:[/bold] processed={summary.processed}, "
        f"skipped={summary.skipped}, failed={summary.failed}"
    )


@app.command(name="list")
def list_cmd(
    status: Annotated[
        str, typer.Option(help="Filter: pending|approved|rejected|published|all")
    ] = "pending",
    config: Annotated[Path | None, typer.Option(help="Path to config.yaml")] = None,
) -> None:
    """List drafts in the review queue."""
    Session = _get_session_factory(config)
    filter_status = None if status.lower() == "all" else DraftStatus(status.lower())
    with Session() as session:
        drafts = list_drafts(session, filter_status)

    table = Table("ID", "Exam Name", "Org", "Start", "Last", "Confidence", "Status")
    for d in drafts:
        table.add_row(
            str(d.id),
            d.exam_name or "-",
            d.organization or "-",
            d.start_date or "-",
            d.last_date or "-",
            f"{d.confidence:.2f}",
            d.status.value,
        )
    console.print(table)


@app.command()
def show(
    draft_id: int,
    config: Annotated[Path | None, typer.Option(help="Path to config.yaml")] = None,
) -> None:
    """Show full extracted details and YAML preview for a draft."""
    Session = _get_session_factory(config)
    with Session() as session:
        draft = get_draft(session, draft_id)
        if not draft:
            console.print(f"[red]Draft {draft_id} not found[/red]")
            raise typer.Exit(code=1)
        payload = {
            "id": draft.id,
            "status": draft.status.value,
            "pdf_hash": draft.pdf_hash,
            "source_url": draft.source_url,
            "confidence": draft.confidence,
            "job_preview": draft_to_job_yaml(draft),
        }
    console.print_json(json.dumps(payload, ensure_ascii=False))


@app.command()
def approve(
    draft_id: int,
    config: Annotated[Path | None, typer.Option(help="Path to config.yaml")] = None,
) -> None:
    """Approve a draft for export."""
    Session = _get_session_factory(config)
    with Session() as session:
        draft = set_draft_status(session, draft_id, DraftStatus.APPROVED)
    if not draft:
        console.print(f"[red]Draft {draft_id} not found[/red]")
        raise typer.Exit(code=1)
    console.print(f"[green]Approved draft {draft_id}[/green]")


@app.command()
def reject(
    draft_id: int,
    config: Annotated[Path | None, typer.Option(help="Path to config.yaml")] = None,
) -> None:
    """Reject a draft."""
    Session = _get_session_factory(config)
    with Session() as session:
        draft = set_draft_status(session, draft_id, DraftStatus.REJECTED)
    if not draft:
        console.print(f"[red]Draft {draft_id} not found[/red]")
        raise typer.Exit(code=1)
    console.print(f"[red]Rejected draft {draft_id}[/red]")


@app.command()
def export(
    draft_id: int,
    out: Annotated[Path, typer.Option(help="Output directory")] = REPO_ROOT
    / "src"
    / "content"
    / "jobs",
    force: Annotated[bool, typer.Option(help="Export even if draft is not approved")] = False,
    config: Annotated[Path | None, typer.Option(help="Path to config.yaml")] = None,
) -> None:
    """Export an approved draft to website YAML format."""
    Session = _get_session_factory(config)
    with Session() as session:
        draft = get_draft(session, draft_id)
        if not draft:
            console.print(f"[red]Draft {draft_id} not found[/red]")
            raise typer.Exit(code=1)
        if draft.status != DraftStatus.APPROVED and not force:
            console.print(
                f"[yellow]Draft {draft_id} has status '{draft.status.value}'. "
                "Approve it first or pass --force.[/yellow]"
            )
            raise typer.Exit(code=1)
        out_path = export_draft_yaml(draft, out)
        set_draft_status(session, draft_id, DraftStatus.PUBLISHED)
    console.print(f"[green]Exported draft {draft_id} -> {out_path}[/green]")


@app.command()
def gui(
    host: Annotated[str, typer.Option(help="Host interface to bind")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Port to listen on")] = 8765,
    no_browser: Annotated[
        bool, typer.Option("--no-browser", help="Do not automatically open the browser")
    ] = False,
    config: Annotated[Path | None, typer.Option(help="Path to config.yaml")] = None,
) -> None:
    """Launch the local web GUI for running the parser and reviewing drafts."""
    from parser.gui import serve_gui

    serve_gui(host=host, port=port, open_browser=not no_browser, config_path=config)
