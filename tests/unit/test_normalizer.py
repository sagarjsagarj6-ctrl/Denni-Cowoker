from pathlib import Path

from dynamic_agents.input.envelope import make_envelope
from dynamic_agents.input.normalizer import InputNormalizer


def test_text_and_json_are_normalized(settings, tmp_path) -> None:
    path = tmp_path / "evidence.json"
    path.write_text('{"risk": "thermal"}', encoding="utf-8")
    normalized = InputNormalizer(settings).normalize(make_envelope("analyze", [str(path)]))
    assert normalized.text == "analyze"
    assert normalized.evidence[0].checksum_sha256
    assert '"risk": "thermal"' in normalized.evidence[0].extracted_text


def test_synthetic_company_pdf_extracts_testable_evidence(settings) -> None:
    sample = (
        Path(__file__).resolve().parents[2]
        / "frontend"
        / "public"
        / "synthetic-company-documents.pdf"
    )
    normalized = InputNormalizer(settings).normalize(
        make_envelope("Test the sample document.", [str(sample)])
    )

    extracted_text = normalized.evidence[0].extracted_text
    assert "70 degrees C" in extracted_text
    assert "SNS-440" in extracted_text
    assert "21 calendar days" in extracted_text


def test_grounded_web_research_becomes_citable_evidence(settings) -> None:
    normalized = InputNormalizer(settings).normalize(
        make_envelope(
            "Research the market",
            web_research={
                "answer": "Demand is growing.",
                "sources": [
                    {"title": "Market report", "url": "https://example.com/report"}
                ],
            },
        )
    )

    assert len(normalized.evidence) == 1
    assert normalized.evidence[0].source_name == "Web Search research"
    assert "Market report: https://example.com/report" in normalized.evidence[0].extracted_text
    assert normalized.evidence[0].trusted is False


def test_repeated_normalization_keeps_evidence_ids_stable(settings, tmp_path) -> None:
    path = tmp_path / "stable-evidence.txt"
    path.write_text("Approved operating limit: 80C.", encoding="utf-8")
    envelope = make_envelope("Check the operating limit.", [str(path)])

    first = InputNormalizer(settings).normalize(envelope)
    second = InputNormalizer(settings).normalize(envelope)

    assert first.evidence[0].evidence_id == second.evidence[0].evidence_id
