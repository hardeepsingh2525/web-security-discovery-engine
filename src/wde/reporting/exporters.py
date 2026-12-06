"""Report exporters (plan.md §14): JSON canonical + CSV/HTML/XLSX projections.

JSON is the canonical form for every report (§14). CSV/HTML/XLSX apply to the
tabular ``rows`` projection; nested ``sections`` stay in the JSON canonical
form (documented limitation — the API/business-logic inventories are JSON-only
beyond their flat observation projections).
"""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any

from wde.errors import WdeError

SUPPORTED_FORMATS = ("json", "csv", "html", "xlsx")


def export_report(report: dict, out_path: Path, *, fmt: str = "json") -> Path:
    """Write ``report`` to ``out_path`` in ``fmt``; returns the written path."""
    fmt = fmt.lower()
    if fmt not in SUPPORTED_FORMATS:
        raise WdeError(f"unsupported export format: {fmt} (supported: {SUPPORTED_FORMATS})")
    if fmt == "json":
        import json

        content = json.dumps(report, indent=2, default=str)
        out_path.write_text(content, encoding="utf-8")
        return out_path

    rows = report.get("rows") or []
    if not rows:
        # a report with no tabular rows still exports its meta as one row
        rows = [dict(report.get("meta") or {}, section="no tabular rows")]

    if fmt == "csv":
        _write_csv(rows, out_path)
    elif fmt == "html":
        _write_html(report, rows, out_path)
    elif fmt == "xlsx":
        _write_xlsx(report, rows, out_path)
    return out_path


def _write_csv(rows: list[dict], out_path: Path) -> None:
    keys: list[str] = []
    for row in rows:
        for key in row:
            if key not in keys:
                keys.append(key)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=keys, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: _flatten(row.get(k)) for k in keys})
    out_path.write_text(buffer.getvalue(), encoding="utf-8")


def _write_html(report: dict, rows: list[dict], out_path: Path) -> None:
    keys: list[str] = []
    for row in rows:
        for key in row:
            if key not in keys:
                keys.append(key)
    import html as html_mod

    parts = [
        "<!DOCTYPE html><html><head><meta charset='utf-8'>",
        f"<title>{html_mod.escape(str(report.get('report', 'report')))}</title>",
        "<style>body{font-family:sans-serif;margin:24px}table{border-collapse:collapse}"
        "td,th{border:1px solid #ccc;padding:6px 10px}th{background:#eee}</style></head><body>",
        f"<h1>{html_mod.escape(str(report.get('report', 'report')))}</h1>",
        f"<p>engagement {html_mod.escape(str(report.get('engagement_id', '')))} "
        f"— {len(rows)} rows</p>",
        "<table><tr>",
    ]
    for key in keys:
        parts.append(f"<th>{html_mod.escape(key)}</th>")
    parts.append("</tr>")
    for row in rows:
        parts.append("<tr>")
        for key in keys:
            parts.append(f"<td>{html_mod.escape(str(row.get(key, '')))}</td>")
        parts.append("</tr>")
    parts.append("</table></body></html>")
    out_path.write_text("\n".join(parts), encoding="utf-8")


def _write_xlsx(report: dict, rows: list[dict], out_path: Path) -> None:
    from openpyxl import Workbook

    workbook = Workbook()
    meta_sheet = workbook.active
    meta_sheet.title = "meta"
    meta_sheet.append(["report", str(report.get("report", ""))])
    meta_sheet.append(["engagement_id", str(report.get("engagement_id", ""))])
    meta_sheet.append(["generated_at", str(report.get("generated_at", ""))])
    for key, value in (report.get("meta") or {}).items():
        meta_sheet.append([str(key), str(value)])

    keys: list[str] = []
    for row in rows:
        for key in row:
            if key not in keys:
                keys.append(key)
    sheet = workbook.create_sheet("rows")
    sheet.append(keys)
    for row in rows:
        sheet.append([_flatten(row.get(k)) for k in keys])
    workbook.save(out_path)


def _flatten(value: Any) -> Any:
    import json as _json

    if isinstance(value, (dict, list)):
        return _json.dumps(value, default=str)
    return value
