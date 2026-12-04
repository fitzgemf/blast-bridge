"""Structural regression checks for the dependency-free PDF export."""

import re
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest

from blastbridge.product import store
from blastbridge.product.occupational_history import (
    HistoryFilters,
    OccupationalHistory,
    build_person_history,
    filter_history,
    trailing_period,
)
from blastbridge.product.report_pdf import (
    _TABLE_LABELS,
    _TABLE_WIDTHS,
    _wrap,
    render_history_pdf,
)
from blastbridge.product.seed import DEMO_EVENTS, DEMO_PEOPLE

_REPLACEMENT_NOTE = (
    b"Some characters could not be shown in this PDF; the JSON export contains the original text."
)


def test_filtered_pdf_states_the_active_filters(history: OccupationalHistory) -> None:
    filtered = filter_history(history, HistoryFilters(activity_count="unknown"))
    pdf = render_history_pdf(filtered)
    assert b"Filters: Activity count: Unknown" in pdf
    assert b"Matching approved records in period" in pdf
    assert b"Known launches: Not available" in pdf


@pytest.fixture
def history(tmp_path: Path) -> OccupationalHistory:
    with closing(store.connect(tmp_path / "report.sqlite")) as conn:
        store.init_db(conn)
        store.seed_people(conn, DEMO_PEOPLE)
        store.seed_demo_events(conn, DEMO_EVENTS)
        end = date(2026, 10, 20)
        return build_person_history(
            conn, "FIC-001", period=trailing_period(end, 12), generated_on=date(2026, 10, 21)
        )


def test_pdf_structure_and_content(history: OccupationalHistory) -> None:
    pdf = render_history_pdf(history)
    assert pdf == render_history_pdf(history)
    assert pdf.startswith(b"%PDF-1.4\n")
    assert pdf.endswith(b"%%EOF\n")
    startxref = int(pdf.split(b"startxref\n")[-1].splitlines()[0])
    marker, section, free_entry, *entries = pdf[startxref:].split(b"trailer\n")[0].splitlines()
    assert marker == b"xref"
    assert section == f"0 {len(entries) + 1}".encode("ascii")
    assert free_entry == b"0000000000 65535 f "
    for number, entry in enumerate(entries, 1):
        offset, generation, flag = entry.split()
        assert (generation, flag) == (b"00000", b"n")
        assert pdf[int(offset) :].startswith(f"{number} 0 obj\n".encode("ascii"))
    assert b"/MediaBox [0 0 612 792]" in pdf
    assert b"/WinAnsiEncoding" in pdf
    assert b"Occupational History Report" in pdf
    assert b"Report generated: 2026-10-21" in pdf
    assert rb"Records through: 2026-10-20 \(analysis date\)" in pdf
    assert b"Reporting period: 2025-11-01 to 2026-10-20" in pdf
    assert b"All approved records through 2026-10-20: 2025-10-07 \x96 2026-10-13" in pdf
    assert b"not service coverage" in pdf
    assert b"Unknown" in pdf
    assert b"EVT-DEMO-C3" in pdf
    assert b"Exposure is not injury." in pdf
    assert b"blastbridge.occupational-history v1.1" in pdf
    assert _REPLACEMENT_NOTE not in pdf


def test_pdf_escapes_text_and_replaces_unsupported_characters(history: OccupationalHistory) -> None:
    person = history.person.model_copy(update={"display_name": "Renée (ALPHA) \\ 雪"})
    pdf = render_history_pdf(history.model_copy(update={"person": person}))
    assert rb"Ren" + bytes([0xE9]) + rb"e \(ALPHA\) \\ ?" in pdf
    assert "雪".encode() not in pdf
    assert pdf.count(_REPLACEMENT_NOTE) == 1


def test_pdf_paginates_and_numbers_all_pages(history: OccupationalHistory) -> None:
    record = history.records[0]
    records = tuple(
        record.model_copy(
            update={
                "event_id": f"EVT-LONG-{index:03d}",
                "evidence_refs": (f"EVT-LONG-{index:03d}", "A" * 120),
            }
        )
        for index in range(80)
    )
    pdf = render_history_pdf(history.model_copy(update={"records": records}))
    footers = re.findall(rb"FIC-001 \xb7 Page (\d+) of (\d+)", pdf)
    pages = len(footers)
    assert pages > 1
    assert footers == [(str(i).encode(), str(pages).encode()) for i in range(1, pages + 1)]
    assert pdf.count(b"/Type /Page ") == pages


def test_history_table_keeps_crew_names_and_values_whole():
    assert sum(_TABLE_WIDTHS) == 528
    widths = dict(zip(_TABLE_LABELS, _TABLE_WIDTHS, strict=True))
    assert _wrap("Launcher 3", widths["Crew"] - 5, 8) == ["Launcher 3"]
    assert _wrap("M142 HIMARS", widths["Weapon"] - 5, 8) == ["M142 HIMARS"]
    assert _wrap("Unknown", widths["Count"] - 5, 8) == ["Unknown"]
