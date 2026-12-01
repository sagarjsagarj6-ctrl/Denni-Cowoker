import csv
import io
import zipfile

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from dynamic_agents.api.app import create_app
from dynamic_agents.api.dependencies import settings as settings_dependency


def _client(settings):
    app = create_app()
    app.dependency_overrides[settings_dependency] = lambda: settings
    return TestClient(app)


def _uploaded_path(settings, name: str, content: bytes):
    upload_dir = settings.ensure_data_dir() / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    path = upload_dir / name
    path.write_bytes(content)
    return str(path)


def test_csv_workbook_action_builds_summary_chart_and_download(settings):
    path = _uploaded_path(
        settings,
        "monthly.csv",
        b"Month,Revenue,Cost\nJanuary,100,60\nFebruary,120,70\n",
    )
    client = _client(settings)

    response = client.post(
        "/v1/actions/run",
        json={"action": "csv_workbook", "file_path": path},
    )

    assert response.status_code == 200
    result = response.json()
    assert "2 data rows" in result["message"]
    assert result["filename"] == "monthly-summary.xlsx"
    download = client.get(result["download_url"])
    assert download.status_code == 200
    assert "monthly-summary.xlsx" in download.headers["content-disposition"]

    workbook = load_workbook(io.BytesIO(download.content))
    assert workbook["Summary"]["A7"].value == "Revenue"
    assert workbook["Summary"]["B7"].value == 220
    assert workbook["Summary"]._charts
    assert workbook["Data"]["B2"].value == 100


def test_text_extraction_returns_downloadable_text(settings):
    path = _uploaded_path(settings, "notes.txt", b"First paragraph.\nSecond paragraph.")
    client = _client(settings)

    response = client.post(
        "/v1/actions/run",
        json={"action": "extract_text", "file_path": path},
    )

    assert response.status_code == 200
    result = response.json()
    download = client.get(result["download_url"])
    assert download.status_code == 200
    assert download.content.decode("utf-8").strip() == "First paragraph.\nSecond paragraph."
    assert "notes-extracted.txt" in download.headers["content-disposition"]


def test_docx_extraction_works_without_optional_document_package(settings):
    document = io.BytesIO()
    document_xml = (
        b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        b"<w:body><w:p><w:r><w:t>Word paragraph</w:t></w:r></w:p></w:body></w:document>"
    )
    with zipfile.ZipFile(document, "w") as archive:
        archive.writestr("word/document.xml", document_xml)
    path = _uploaded_path(settings, "notes.docx", document.getvalue())

    response = _client(settings).post(
        "/v1/actions/run",
        json={"action": "extract_text", "file_path": path},
    )

    assert response.status_code == 200
    download = _client(settings).get(response.json()["download_url"])
    assert download.status_code == 200
    assert download.content.decode("utf-8").strip() == "Word paragraph"


def test_task_tracker_turns_notes_into_csv(settings):
    client = _client(settings)
    response = client.post(
        "/v1/actions/run",
        json={"action": "task_tracker", "text": "Confirm owner.\n- Review access\n3) Send update"},
    )

    assert response.status_code == 200
    result = response.json()
    assert "3 items" in result["message"]
    download = client.get(result["download_url"])
    rows = list(csv.reader(io.StringIO(download.content.decode("utf-8-sig"))))
    assert rows[0][:4] == ["Task ID", "Task", "Status", "Priority"]
    assert [row[1] for row in rows[1:]] == ["Confirm owner.", "Review access", "Send update"]


def test_file_actions_reject_paths_outside_upload_directory(settings, tmp_path):
    outside_file = tmp_path / "private.txt"
    outside_file.write_text("not an uploaded file", encoding="utf-8")
    response = _client(settings).post(
        "/v1/actions/run",
        json={"action": "extract_text", "file_path": str(outside_file)},
    )

    assert response.status_code == 403


def test_artifact_download_rejects_invalid_ids(settings):
    response = _client(settings).get("/v1/artifacts/../../private.txt")
    assert response.status_code == 404
