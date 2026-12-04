"""Unit documentation exports reuse the dashboard snapshot."""

import json
from contextlib import closing
from datetime import date

import pytest

from blastbridge.product import store
from blastbridge.product.evidence import prepare_correction, to_draft
from blastbridge.product.models import ExternalRef, IntakeSource
from blastbridge.product.occupational_history import trailing_period
from blastbridge.product.report_pdf import render_unit_report_pdf
from blastbridge.product.seed import DEMO_EVENTS, DEMO_PEOPLE, DEMO_SOURCE_DRAFTS
from blastbridge.product.unit_overview import build_unit_overview
from blastbridge.product.unit_report import build_unit_report, unit_report_json

END = date(2026, 10, 20)
GENERATED = date(2026, 10, 21)
PERIOD = trailing_period(END, 12)


@pytest.fixture
def conn(tmp_path):
    with closing(store.connect(tmp_path / "unit.sqlite")) as connection:
        store.init_db(connection)
        store.seed_people(connection, DEMO_PEOPLE)
        store.seed_demo_events(connection, DEMO_EVENTS)
        store.seed_demo_drafts(connection, DEMO_SOURCE_DRAFTS)
        yield connection


def test_report_matches_overview_and_excludes_personnel_assessment_fields(conn):
    overview = build_unit_overview(conn, period=PERIOD, assessments={}, section="3rd Section")
    report = build_unit_report(overview, conn=conn, generated_on=GENERATED)
    assert report.metrics == overview.metrics
    assert report.findings == overview.findings
    assert report.activity == overview.activity
    assert report.period == PERIOD and report.analysis_date == END
    assert report.scope_label == overview.scope_label
    assert any(month.state == "no_records_available" for month in report.activity)
    data = unit_report_json(report)
    decoded = json.loads(data)
    assert decoded["schema"] == "blastbridge.unit-documentation-quality"
    assert decoded["schema_version"] == "1.0"
    assert data == unit_report_json(build_unit_report(overview, conn=conn, generated_on=GENERATED))
    for row in decoded["personnel"]:
        assert row["insufficient_history"] is True
        assert {"followup_state", "pattern_status", "readiness"}.isdisjoint(row)


def test_report_includes_approved_corrections_in_scope(conn):
    original = store.get_event(conn, "EVT-DEMO-03")
    crew = original.draft.crews[-1].model_copy(update={"physical_event_count": 10})
    supplement = original.draft.model_copy(update={"crews": (crew,)})
    ref = ExternalRef(
        source_system="Range Control",
        external_record_id="R-3",
        file_name="sample.csv",
        file_sha256="0" * 64,
        rows=(2, 3, 4),
    )
    supplement_id = store.save_draft(
        conn, supplement, intake_source=IntakeSource.IMPORT, external_ref=ref
    )
    draft = to_draft(prepare_correction(original, store.get_event(conn, supplement_id)))
    event_id = store.save_correction_draft(
        conn,
        original_id=original.event_id,
        supplement_id=supplement_id,
        supplement_revision=1,
        draft=draft,
    )
    assert store.approve_event(conn, event_id, 1)
    overview = build_unit_overview(conn, period=PERIOD, assessments={}, section="3rd Section")
    report = build_unit_report(overview, conn=conn, generated_on=GENERATED)
    (correction,) = report.corrections
    assert correction.correction_id == event_id
    assert correction.original_id == original.event_id
    assert correction.supplement_id == supplement_id
    assert correction.external_ref == ref
    assert [(item.field, item.before, item.after) for item in correction.changes] == [
        ("count:Launcher 3", None, 10)
    ]


def test_unit_pdf_paginates_and_is_deterministic(conn):
    overview = build_unit_overview(conn, period=PERIOD, assessments={})
    report = build_unit_report(overview, conn=conn, generated_on=GENERATED)
    report = report.model_copy(update={"personnel": report.personnel * 8})
    pdf = render_unit_report_pdf(report)
    assert pdf == render_unit_report_pdf(report)
    assert pdf.startswith(b"%PDF-1.4")
    assert pdf.endswith(b"%%EOF\n")
    pages = pdf.count(b"/Type /Page ")
    assert pages > 1
    assert f"Page 1 of {pages}".encode() in pdf
    assert f"Page {pages} of {pages}".encode() in pdf
    assert b"No records available" in pdf
