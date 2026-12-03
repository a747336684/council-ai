"""Full-conversation debug export (Local Edition).

Dumps everything the app recorded for a conversation — every run, every SSE
event (stage changes, per-agent start/complete/fail with reasons), every task
node, and every artifact with its full content — into a machine-readable JSON
bundle plus a human-readable Markdown transcript.

This is what you hand back for troubleshooting: it captures the actual prompts'
results (candidate answers, critic/judge/audit reports) and the exact failure
reasons, without needing the live process.

Usage:
- Automatic: when `settings.debug_export` is on (default), every run writes a
  fresh bundle for its conversation to `settings.export_dir` on completion,
  failure, or cancellation.
- Manual (latest conversation):   python -m app.debug.export
- Manual (specific run):          python -m app.debug.export --run <run_id>
- Manual (specific conversation): python -m app.debug.export --conversation <id>
- HTTP:                           GET /api/runs/{run_id}/export

All functions are best-effort and never raise into a live run.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.config import APP_VERSION, settings
from app.db import chat_store as store
from app.db import run_store
from app.db.database import get_connection


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# --------------------------------------------------------------------------- #
# Bundle building (pure reads)
# --------------------------------------------------------------------------- #

def build_run_bundle(conn: sqlite3.Connection, run_id: str) -> dict[str, Any] | None:
    """Everything recorded for a single run."""
    run = store.get_run(conn, run_id)
    if run is None:
        return None
    events = [wire for _, wire in store.list_events_after(conn, run_id, 0)]
    return {
        "run": run,
        "task_nodes": run_store.list_task_nodes(conn, run_id),
        "artifacts": run_store.list_artifacts(conn, run_id),
        "events": events,
    }


def _conversation_row(conn: sqlite3.Connection, conversation_id: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
    ).fetchone()
    if row is None:
        return {"id": conversation_id, "title": "", "created_at": None}
    return {k: row[k] for k in row.keys()}


def _run_ids_for_conversation(conn: sqlite3.Connection, conversation_id: str) -> list[str]:
    rows = conn.execute(
        "SELECT id FROM runs WHERE conversation_id = ? "
        "ORDER BY created_at ASC, rowid ASC",
        (conversation_id,),
    ).fetchall()
    return [r["id"] for r in rows]


def build_conversation_bundle(
    conn: sqlite3.Connection, conversation_id: str
) -> dict[str, Any]:
    """Full conversation: metadata + every run bundle, oldest first."""
    run_ids = _run_ids_for_conversation(conn, conversation_id)
    runs = [b for rid in run_ids if (b := build_run_bundle(conn, rid)) is not None]
    return {
        "schema": "council-ai.conversation-export/1.0",
        "app_version": APP_VERSION,
        "exported_at": _now_iso(),
        "conversation": _conversation_row(conn, conversation_id),
        "runs": runs,
    }


# --------------------------------------------------------------------------- #
# Markdown rendering
# --------------------------------------------------------------------------- #

def _fence(text: str | None, lang: str = "") -> str:
    body = (text or "").rstrip()
    if not body:
        return "_(empty)_"
    # Avoid breaking out of the fence if the content itself has backticks.
    fence = "```"
    while fence in body:
        fence += "`"
    return f"{fence}{lang}\n{body}\n{fence}"


def _event_line(ev: dict[str, Any]) -> str:
    data = ev.get("data") or {}
    etype = ev.get("type", "?")
    keys = ("stage", "role", "name", "model", "type", "status", "chars",
            "error", "reason", "rounds", "complexity")
    bits = []
    for k in keys:
        if k in data and data[k] not in (None, "", []):
            val = str(data[k])
            if len(val) > 200:
                val = val[:200] + "…"
            bits.append(f"{k}={val}")
    suffix = f" — {', '.join(bits)}" if bits else ""
    return f"- `{ev.get('ts', '')}` **{etype}**{suffix}"


def _render_run(bundle: dict[str, Any], index: int) -> list[str]:
    run = bundle["run"]
    out: list[str] = []
    out.append(f"## Run {index}: `{run['id']}`")
    out.append("")
    out.append(
        f"- **mode**: {run['mode']}  ·  **status**: {run['status']}  ·  "
        f"**created**: {run['created_at']}"
    )
    out.append(f"- **selected agents**: {', '.join(run.get('selected_agents') or []) or '—'}")
    out.append("")
    out.append("### User query")
    out.append(_fence(run.get("user_query")))
    out.append("")
    out.append("### Final answer")
    out.append(_fence(run.get("final_answer"), "markdown"))
    out.append("")

    nodes = bundle.get("task_nodes") or []
    out.append(f"### Task nodes ({len(nodes)})")
    if nodes:
        out.append("| node id | role | model | status | prompt |")
        out.append("| --- | --- | --- | --- | --- |")
        for n in nodes:
            out.append(
                f"| `{n['id']}` | {n['role']} | {n.get('assigned_model') or '—'} "
                f"| {n['status']} | {n.get('prompt_version') or '—'} |"
            )
    else:
        out.append("_(none)_")
    out.append("")

    arts = bundle.get("artifacts") or []
    out.append(f"### Artifacts ({len(arts)})")
    out.append("")
    for a in arts:
        conf = a.get("confidence")
        conf_s = f"{conf:.2f}" if isinstance(conf, (int, float)) else "—"
        out.append(
            f"#### `{a['type']}` · {a['author_role']} · {a.get('model') or '—'} "
            f"· confidence={conf_s}"
        )
        out.append(f"task: `{a.get('task_id') or '—'}`")
        out.append(_fence(a.get("content")))
        out.append("")

    events = bundle.get("events") or []
    out.append(f"### Event timeline ({len(events)})")
    for ev in events:
        out.append(_event_line(ev))
    out.append("")
    return out


def render_markdown(bundle: dict[str, Any]) -> str:
    conv = bundle.get("conversation") or {}
    lines: list[str] = []
    lines.append(f"# Conversation export — `{conv.get('id', '?')}`")
    lines.append("")
    lines.append(
        f"- **title**: {conv.get('title') or '—'}\n"
        f"- **app version**: {bundle.get('app_version')}\n"
        f"- **exported at**: {bundle.get('exported_at')}\n"
        f"- **runs**: {len(bundle.get('runs') or [])}"
    )
    lines.append("")
    for i, run_bundle in enumerate(bundle.get("runs") or [], start=1):
        lines.append("---")
        lines.extend(_render_run(run_bundle, i))
    return "\n".join(lines).rstrip() + "\n"


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #

def _export_dir() -> Path:
    d = Path(getattr(settings, "export_dir", "./data/exports"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def _write_bundle(bundle: dict[str, Any], *, slug: str) -> tuple[Path, Path]:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    stem = f"conversation-{slug}-{ts}"
    out_dir = _export_dir()
    json_path = out_dir / f"{stem}.json"
    md_path = out_dir / f"{stem}.md"
    json_path.write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    md_path.write_text(render_markdown(bundle), encoding="utf-8")
    return json_path, md_path


def export_conversation(conversation_id: str) -> tuple[Path, Path]:
    conn = get_connection()
    try:
        bundle = build_conversation_bundle(conn, conversation_id)
    finally:
        conn.close()
    return _write_bundle(bundle, slug=conversation_id[:8] or "conv")


def export_run(run_id: str) -> tuple[Path, Path] | None:
    """Export the whole conversation that a run belongs to."""
    conn = get_connection()
    try:
        run = store.get_run(conn, run_id)
        if run is None:
            return None
        bundle = build_conversation_bundle(conn, run["conversation_id"])
    finally:
        conn.close()
    return _write_bundle(bundle, slug=run["conversation_id"][:8] or "conv")


def export_latest() -> tuple[Path, Path] | None:
    conn = get_connection()
    try:
        run = store.get_latest_run(conn)
        if run is None:
            return None
        bundle = build_conversation_bundle(conn, run["conversation_id"])
    finally:
        conn.close()
    return _write_bundle(bundle, slug=run["conversation_id"][:8] or "conv")


def auto_export_run(run_id: str) -> None:
    """Best-effort auto-export hook. Never raises into a live run."""
    if not getattr(settings, "debug_export", True):
        return
    try:
        export_run(run_id)
    except Exception:  # noqa: BLE001 - debug export must never break a run
        pass


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def _main(argv: list[str]) -> int:
    run_id = conv_id = None
    if "--run" in argv:
        run_id = argv[argv.index("--run") + 1]
    elif "--conversation" in argv:
        conv_id = argv[argv.index("--conversation") + 1]

    if run_id:
        paths = export_run(run_id)
    elif conv_id:
        paths = export_conversation(conv_id)
    else:
        paths = export_latest()

    if paths is None:
        print("Nothing to export (no matching run/conversation found).")
        return 1
    json_path, md_path = paths
    print(f"Exported:\n  {json_path}\n  {md_path}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    import sys

    raise SystemExit(_main(sys.argv[1:]))
