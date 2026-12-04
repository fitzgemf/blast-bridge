"""CSV preview and draft-only, idempotent persistence."""

from contextlib import closing
from datetime import date
from pathlib import Path

import pytest

from blastbridge.data.catalog import load_weapon_catalog
from blastbridge.product import store
from blastbridge.product.external_import import HEADER, commit_import, parse_import
from blastbridge.product.models import EventStatus, IntakeSource
from blastbridge.product.seed import DEMO_EVENTS, DEMO_PEOPLE

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "docs/demo/sample-external-training-records.csv"
TODAY = date(2026, 11, 15)


@pytest.fixture(scope="module")
def catalog():
    return load_weapon_catalog(ROOT / "data/reference/weapons.json")


@pytest.fixture
def conn(tmp_path):
    with closing(store.connect(tmp_path / "import.sqlite")) as connection:
        store.init_db(connection)
        store.seed_people(connection, DEMO_PEOPLE)
        store.seed_demo_events(connection, DEMO_EVENTS)
        yield connection


def test_sample_previews_related_records_and_only_commits_ready_drafts(conn, catalog):
    approved = store.list_events(conn, EventStatus.APPROVED, limit=-1)
    preview = parse_import(
        SAMPLE.read_bytes(),
        SAMPLE.name,
        people=DEMO_PEOPLE,
        catalog=catalog,
        existing=approved,
        today=TODAY,
    )
    first, conflict, unknown, invalid = preview.records
    assert preview.rows_received == 10 and not preview.file_findings
    assert [record.status for record in preview.records] == [
        "ready",
        "ready",
        "ready",
        "needs_attention",
    ]
    assert first.related[0][:2] == ("EVT-DEMO-03", EventStatus.APPROVED)
    assert conflict.related[0][:2] == ("EVT-DEMO-06", EventStatus.APPROVED)
    assert unknown.draft is not None and unknown.draft.crews[0].physical_event_count is None
    assert not unknown.related and unknown.unknown_fields == ("Launcher 2 activity count",)
    assert [(item.code, item.row) for item in invalid.findings] == [("unresolved_participant", 11)]

    first_commit = commit_import(conn, preview)
    assert [result[1] for result in first_commit] == ["created"] * 3
    assert len(store.list_events(conn, EventStatus.APPROVED, limit=-1)) == len(approved)
    imported = store.list_events(conn, EventStatus.DRAFT, limit=-1)
    assert len(imported) == 3
    assert all(event.intake_source is IntakeSource.IMPORT for event in imported)
    replay = commit_import(conn, preview)
    assert replay == tuple((key, "already_imported", event_id) for key, _, event_id in first_commit)
    ref = store.get_event(conn, first_commit[0][2]).external_ref
    assert ref is not None and ref.rows == (2, 3, 4) and ref.file_sha256 == preview.file_sha256
    refreshed = parse_import(
        SAMPLE.read_bytes(),
        SAMPLE.name,
        people=DEMO_PEOPLE,
        catalog=catalog,
        existing=[*approved, *imported],
        today=TODAY,
        conn=conn,
    )
    assert refreshed.records[0].existing_event_id == first_commit[0][2]
    assert commit_import(conn, refreshed) == ()


def test_preview_detects_rejected_import_even_without_evidence_sources(conn, catalog):
    options = {
        "people": DEMO_PEOPLE,
        "catalog": catalog,
        "existing": (),
        "today": TODAY,
        "conn": conn,
    }
    data = SAMPLE.read_bytes()
    initial = parse_import(data, SAMPLE.name, **options)
    _, _, event_id = commit_import(conn, initial)[0]
    store.reject_event(conn, event_id, 1)

    refreshed = parse_import(data, SAMPLE.name, **options)
    assert refreshed.records[0].status == "already_imported"
    assert refreshed.records[0].existing_event_id == event_id


@pytest.mark.parametrize("failure", ["future date", "invalid provenance"])
def test_commit_continues_after_record_failure(conn, catalog, failure):
    preview = parse_import(
        SAMPLE.read_bytes(),
        SAMPLE.name,
        people=DEMO_PEOPLE,
        catalog=catalog,
        existing=(),
        today=TODAY,
    )
    first = preview.records[0]
    assert first.draft is not None
    if failure == "future date":
        future = first.draft.model_copy(update={"event_date": date.max})
        bad = first.model_copy(update={"draft": future})
        expected_message = "event date cannot be in the future"
    else:
        bad = first.model_copy(update={"source_system": ""})
        expected_message = "source_system"
    edited_preview = preview.model_copy(update={"records": (bad, *preview.records[1:])})
    results = commit_import(conn, edited_preview)
    assert [outcome for _, outcome, _ in results] == ["failed", "created", "created"]
    assert expected_message in results[0][2]
    assert len(store.list_events(conn, EventStatus.DRAFT)) == 2


@pytest.mark.parametrize(
    ("column", "value", "code"),
    [
        ("weapon", "HIMARS", "unresolved_weapon"),
        ("participant", "Pyke", "unresolved_participant"),
        ("position", "invalid", "invalid_position"),
        ("event_type", "invalid", "invalid_event_type"),
        ("training_context", "invalid", "invalid_context"),
        ("physical_event_count", "0", "invalid_count"),
        ("physical_event_count", "3.5", "invalid_count"),
        ("event_date", "2026-11-16", "future_date"),
        ("event_date", "20261112", "invalid_date"),
    ],
)
def test_row_findings(catalog, column, value, code):
    row = [
        "Range",
        "R1",
        "2026-11-12",
        "m142-himars",
        "weapon_firing",
        "annual training",
        "",
        "Launcher 1",
        "Unknown",
        "FIC-001",
        "Launcher chief",
    ]
    row[HEADER.index(column)] = value
    data = (",".join(HEADER) + "\n" + ",".join(row) + "\n").encode()
    parsed = parse_import(
        data, "records.csv", people=DEMO_PEOPLE, catalog=catalog, existing=(), today=TODAY
    )
    record = parsed.records[0]
    assert record.draft is None and record.status == "needs_attention"
    assert [(finding.code, finding.row, finding.field) for finding in record.findings] == [
        (code, 2, column)
    ]


def test_conflicting_rows_and_bom(catalog):
    lines = [
        ",".join(HEADER),
        "Range,R1,2026-11-12,M142 HIMARS,weapon firing,annual training,,L1,Unknown,KESTREL,chief",
        "Range,R1,2026-11-13,M142 HIMARS,weapon firing,annual training,,L1,5,PIKE,gunner",
    ]
    data = ("\n".join(lines) + "\n").encode("utf-8-sig")
    parsed = parse_import(
        data, "records.csv", people=DEMO_PEOPLE, catalog=catalog, existing=(), today=TODAY
    )
    assert [(item.code, item.row) for item in parsed.records[0].findings] == [
        ("conflicting_event_field", 3),
        ("conflicting_crew_count", 3),
    ]


@pytest.mark.parametrize(
    ("data", "code"),
    [(b"wrong,header\n", "invalid_header"), (b"\xff", "invalid_encoding")],
)
def test_file_findings(catalog, data, code):
    parsed = parse_import(
        data, "records.csv", people=DEMO_PEOPLE, catalog=catalog, existing=(), today=TODAY
    )
    assert not parsed.records
    assert [item.code for item in parsed.file_findings] == [code]
