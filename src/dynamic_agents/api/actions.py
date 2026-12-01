"""Small, deterministic operations that turn user input into downloadable files."""

from __future__ import annotations

import csv
import io
import math
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from dynamic_agents.config.settings import Settings

MAX_OPERATION_BYTES = 10 * 1024 * 1024
MAX_CSV_ROWS = 20_000
MAX_CSV_COLUMNS = 100
MAX_EXTRACTED_CHARS = 500_000


def run_file_action(action: str, file_path: str, cfg: Settings) -> dict[str, str]:
    """Run a supported operation only on a file previously uploaded to this app."""
    upload_root = (cfg.ensure_data_dir() / "uploads").resolve()
    candidate = Path(file_path).expanduser()
    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail="The uploaded file could not be found.") from exc
    if not resolved.is_relative_to(upload_root) or not resolved.is_file():
        raise HTTPException(status_code=403, detail="Choose a file uploaded in this workspace.")
    if resolved.stat().st_size > min(cfg.max_file_size_bytes, MAX_OPERATION_BYTES):
        raise HTTPException(status_code=413, detail="This operation supports files up to 10 MB.")

    if action == "csv_workbook":
        if resolved.suffix.lower() != ".csv":
            raise HTTPException(status_code=415, detail="Attach a CSV file to build an Excel summary.")
        return _csv_workbook(resolved, cfg)
    if action == "extract_text":
        if resolved.suffix.lower() not in {".pdf", ".docx", ".txt"}:
            raise HTTPException(status_code=415, detail="Text extraction supports PDF, DOCX, and TXT files.")
        return _extract_text(resolved, cfg)
    raise HTTPException(status_code=422, detail="Choose a supported file operation.")


def create_task_tracker(notes: str, cfg: Settings) -> dict[str, str]:
    """Split notes into a lightweight CSV tracker with one task per line/sentence."""
    cleaned_notes = notes.strip()
    if not cleaned_notes:
        raise HTTPException(status_code=422, detail="Enter a few tasks or notes first.")
    if len(cleaned_notes) > 50_000:
        raise HTTPException(status_code=413, detail="Task notes must be under 50,000 characters.")

    items: list[str] = []
    for line in cleaned_notes.splitlines():
        line = line.strip()
        if not line:
            continue
        pieces = [line] if re.match(r"^[-*•]|^\d+[.)]\s", line) else re.split(r"(?<=[.!?])\s+", line)
        for item in pieces:
            task = re.sub(r"^(?:[-*•]\s*|\d+[.)]\s*)", "", item).strip()
            if task and not task.endswith(":"):
                items.append(task)
            if len(items) > 100:
                raise HTTPException(status_code=413, detail="Task tracker is limited to 100 items.")
    if not items:
        raise HTTPException(status_code=422, detail="No task lines were found in those notes.")

    artifact_id = uuid4().hex
    output_dir = cfg.ensure_data_dir() / "artifacts"
    output_dir.mkdir(parents=True, exist_ok=True)
    filename = f"task-tracker-{artifact_id[:8]}.csv"
    output_path = output_dir / f"{artifact_id}.csv"
    with output_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Task ID", "Task", "Status", "Priority", "Owner", "Due date"])
        for index, task in enumerate(items, start=1):
            safe_task = f"'{task}" if task.lstrip().startswith(("=", "+", "-", "@")) else task
            writer.writerow([f"TASK-{index:03d}", safe_task, "Not started", "Normal", "", ""])

    return {
        "artifact_id": artifact_id,
        "filename": filename,
        "message": f"Created a task tracker with {len(items)} items.",
    }


def get_artifact_path(artifact_id: str, cfg: Settings) -> Path:
    """Resolve a generated artifact by its opaque identifier."""
    if not re.fullmatch(r"[0-9a-f]{32}", artifact_id):
        raise HTTPException(status_code=404, detail="Artifact not found.")
    artifact_root = (cfg.ensure_data_dir() / "artifacts").resolve()
    for suffix in (".csv", ".txt", ".xlsx"):
        candidate = artifact_root / f"{artifact_id}{suffix}"
        if candidate.is_file() and candidate.resolve().is_relative_to(artifact_root):
            return candidate
    raise HTTPException(status_code=404, detail="Artifact not found.")


def _csv_workbook(source: Path, cfg: Settings) -> dict[str, str]:
    try:
        content = source.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=415, detail="CSV files must use UTF-8 encoding.") from exc
    try:
        rows = list(csv.reader(io.StringIO(content, newline=""), strict=True))
    except csv.Error as exc:
        raise HTTPException(status_code=400, detail="The CSV file could not be parsed.") from exc
    if not rows or not any(cell.strip() for cell in rows[0]):
        raise HTTPException(status_code=400, detail="The CSV file needs a header row and data.")
    if len(rows) - 1 > MAX_CSV_ROWS:
        raise HTTPException(status_code=413, detail="CSV summary is limited to 20,000 data rows.")
    width = max(len(row) for row in rows)
    if width > MAX_CSV_COLUMNS:
        raise HTTPException(status_code=413, detail="CSV summary is limited to 100 columns.")

    headers = [cell.strip() or f"Column {index + 1}" for index, cell in enumerate(rows[0])]
    body = [row + [""] * (width - len(row)) for row in rows[1:] if any(cell.strip() for cell in row)]
    headers.extend(f"Column {index + 1}" for index in range(len(headers), width))
    data = [row[:width] for row in body]

    numeric: list[tuple[int, str, list[float]]] = []
    for column in range(width):
        values: list[float] = []
        valid = True
        for row in data:
            raw = row[column].strip()
            if not raw:
                continue
            try:
                value = float(raw.replace(",", ""))
            except ValueError:
                valid = False
                break
            if not math.isfinite(value):
                valid = False
                break
            values.append(value)
        if valid and values:
            numeric.append((column, headers[column], values))

    workbook = Workbook()
    summary = workbook.active
    summary.title = "Summary"
    summary.append(["CSV Summary"])
    summary["A1"].font = Font(size=18, bold=True, color="FFFFFF")
    summary["A1"].fill = PatternFill("solid", fgColor="245B78")
    summary.append(["Source file", source.name])
    summary.append(["Data rows", len(data)])
    summary.append(["Columns", width])
    summary.append([])
    summary.append(["Numeric column", "Sum", "Average", "Minimum", "Maximum"])
    for cell in summary[6]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="147D92")
    for _, name, values in numeric:
        summary.append([name, sum(values), sum(values) / len(values), min(values), max(values)])
    summary.freeze_panes = "A7"
    summary.column_dimensions["A"].width = 28
    for column in range(2, 6):
        summary.column_dimensions[get_column_letter(column)].width = 16

    if numeric:
        chart = BarChart()
        chart.type = "bar"
        chart.style = 10
        chart.title = "Sum by numeric column"
        chart.y_axis.title = "Column"
        chart.x_axis.title = "Sum"
        chart.add_data(Reference(summary, min_col=2, min_row=6, max_row=6 + len(numeric)), titles_from_data=True)
        chart.set_categories(Reference(summary, min_col=1, min_row=7, max_row=6 + len(numeric)))
        chart.height = 7
        chart.width = 15
        summary.add_chart(chart, "G3")

    data_sheet = workbook.create_sheet("Data")
    data_sheet.append(headers)
    for row in data:
        output_row = []
        for index, raw in enumerate(row):
            value = raw.strip()
            if not value:
                output_row.append(None)
            else:
                numeric_column = next((entry for entry in numeric if entry[0] == index), None)
                if numeric_column:
                    output_row.append(float(value.replace(",", "")))
                else:
                    output_row.append(f"'{value}" if value.startswith(("=", "+", "-", "@")) else value)
        data_sheet.append(output_row)
    data_sheet.freeze_panes = "A2"
    data_sheet.auto_filter.ref = data_sheet.dimensions
    for cell in data_sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="245B78")
    for index, header in enumerate(headers, start=1):
        data_sheet.column_dimensions[get_column_letter(index)].width = min(max(len(header) + 3, 12), 36)

    artifact_id = uuid4().hex
    output_dir = cfg.ensure_data_dir() / "artifacts"
    output_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{source.stem[:50]}-summary.xlsx"
    workbook.save(output_dir / f"{artifact_id}.xlsx")
    return {
        "artifact_id": artifact_id,
        "filename": filename,
        "message": f"Built an Excel workbook with {len(data)} data rows, summary statistics, and a chart when numeric columns were available.",
    }


def _extract_text(source: Path, cfg: Settings) -> dict[str, str]:
    suffix = source.suffix.lower()
    if suffix == ".txt":
        text = source.read_text(encoding="utf-8-sig", errors="replace")
    elif suffix == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise HTTPException(status_code=503, detail="Install the web dependencies to extract PDF text.") from exc
        try:
            reader = PdfReader(str(source))
            if len(reader.pages) > 200:
                raise HTTPException(status_code=413, detail="PDF extraction is limited to 200 pages.")
            text = "\n\n".join(page.extract_text() or "" for page in reader.pages)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=400, detail="The PDF could not be read.") from exc
    else:
        try:
            with zipfile.ZipFile(source) as document:
                document_xml = document.open("word/document.xml")
                xml_bytes = document_xml.read(MAX_EXTRACTED_CHARS * 8 + 1)
                document_xml.close()
            if len(xml_bytes) > MAX_EXTRACTED_CHARS * 8:
                raise HTTPException(status_code=413, detail="DOCX document content is too large to extract.")
            if b"<!DOCTYPE" in xml_bytes.upper() or b"<!ENTITY" in xml_bytes.upper():
                raise HTTPException(status_code=400, detail="The DOCX contains unsupported XML declarations.")
            root = ET.fromstring(xml_bytes)
            namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
            paragraphs = []
            for paragraph in root.iter(f"{namespace}p"):
                parts = []
                for node in paragraph.iter():
                    if node.tag == f"{namespace}t" and node.text:
                        parts.append(node.text)
                    elif node.tag == f"{namespace}tab":
                        parts.append("\t")
                    elif node.tag == f"{namespace}br":
                        parts.append("\n")
                paragraph_text = "".join(parts).strip()
                if paragraph_text:
                    paragraphs.append(paragraph_text)
            text = "\n\n".join(paragraphs)
        except Exception as exc:
            if isinstance(exc, HTTPException):
                raise
            raise HTTPException(status_code=400, detail="The DOCX file could not be read.") from exc

    text = text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="No selectable text was found in this file.")
    if len(text) > MAX_EXTRACTED_CHARS:
        text = text[:MAX_EXTRACTED_CHARS] + "\n\n[Text truncated at the 500,000-character operation limit.]"

    artifact_id = uuid4().hex
    output_dir = cfg.ensure_data_dir() / "artifacts"
    output_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{source.stem[:50]}-extracted.txt"
    (output_dir / f"{artifact_id}.txt").write_bytes((text + "\n").encode("utf-8"))
    return {
        "artifact_id": artifact_id,
        "filename": filename,
        "message": f"Extracted {len(text):,} characters of text from {source.name}.",
    }
