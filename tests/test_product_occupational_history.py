"""Approved occupational participation is the boundary for history and export."""

import json
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from sqlite3 import Connection

import pytest

from blastbridge.models.training_tempo import ParticipationRole
from blastbridge.product import store
from blastbridge.product.models import IntakeSource
from blastbridge.product.occupational_history import (
    HistoryFilters,
    OccupationalHistory,
    ReportingPeriod,
    build_person_history,
    filter_history,
    history_json,
    trailing_period,
)
from blastbridge.product.seed import DEMO_EVENTS, DEMO_PEOPLE, DEMO_SOURCE_DRAFTS


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[Connection]:
    connection = store.connect(tmp_path / "history.sqlite")
    store.init_db(connection)
    store.seed_people(connection, DEMO_PEOPLE)
    store.seed_demo_events(connection, DEMO_EVENTS)
    store.seed_demo_drafts(connection, DEMO_SOURCE_DRAFTS)
    yield connection
    connection.close()


@pytest.mark.parametrize(
    ("end", "months", "start"),
    [
        (date(2026, 1, 1), 6, date(2025, 8, 1)),
        (date(2024, 2, 29), 12, date(2023, 3, 1)),
        (date(2026, 12, 31), 24, date(2025, 1, 1)),
    ],
)
def test_trailing_period(end: date, months: int, start: date) -> None:
    assert trailing_period(end, months) == ReportingPeriod(start=start, end=end, months=months)


def test_invalid_trailing_period() -> None:
    with pytest.raises(ValueError, match="months must be"):
        trailing_period(date(2026, 10, 20), 3)


def test_history_exclusions_and_unknown_count(conn: Connection) -> None:
    store.reject_event(conn, "EVT-DEMO-S1", 1)
    end = date(2026, 10, 20)
    period = trailing_period(end, 6)
    history = build_person_history(conn, "FIC-001", period=period, generated_on=end)
    assert history.excluded.drafts == 1
    assert history.excluded.rejected == 1
    assert history.excluded.records_outside_period == 2
    event_ids = {record.event_id for record in history.records}
    assert event_ids.isdisjoint({"EVT-DEMO-S1", "EVT-DEMO-S2"})
    assert history.records[-1].event_id == "EVT-DEMO-C3"
    assert history.records[-1].physical_event_count is None
    assert history.records[-1].count_known is False
    assert history.summary.known_count_records == 3
    assert history.summary.unknown_count_records == 1
    assert history.summary.known_launches_total == 26
    assert history.summary.all_recorded_first_date == date(2025, 10, 7)
    assert {item.code: item.event_ids for item in history.missing_information} == {
        "unknown_activity_count": ("EVT-DEMO-C3",),
        "months_without_records": (),
        "pending_drafts": ("EVT-DEMO-S2",),
    }


def test_month_coverage_and_json_round_trip(conn: Connection) -> None:
    period = ReportingPeriod(start=date(2026, 5, 5), end=date(2026, 10, 20), months=6)
    generated_on = date(2026, 10, 21)
    history = build_person_history(conn, "FIC-004", period=period, generated_on=generated_on)
    assert len(history.months) == 6
    assert history.months[0].start == period.start
    assert history.months[-1].end == period.end
    assert [month.month for month in history.months if month.partial] == ["2026-05", "2026-10"]
    assert history.months[1].state == "no_records_available"
    assert history.months[1].records == history.months[1].event_days == 0
    encoded = history_json(history)
    rebuilt = build_person_history(conn, "FIC-004", period=period, generated_on=generated_on)
    assert history_json(rebuilt) == encoded
    assert json.loads(encoded)["schema"] == "blastbridge.occupational-history"
    parsed = json.loads(encoded)
    assert parsed["schema_version"] == "1.1"
    assert "filters" not in parsed
    legacy = history.model_copy(update={"schema_version": "1.0"})
    assert {**json.loads(history_json(legacy)), "schema_version": "1.1"} == parsed
    assert OccupationalHistory.model_validate_json(encoded) == history


def test_unknown_filter_recomputes_summary_and_coverage(conn: Connection) -> None:
    end = date(2026, 10, 20)
    period = trailing_period(end, 12)
    history = build_person_history(conn, "FIC-010", period=period, generated_on=end)
    filtered = filter_history(history, HistoryFilters(activity_count="unknown"))
    assert len(history.records) > len(filtered.records) > 0
    assert all(record.physical_event_count is None for record in filtered.records)
    assert filtered.summary.approved_events == filtered.summary.unknown_count_records
    assert filtered.summary.known_count_records == 0
    assert filtered.summary.known_launches_total is None
    assert sum(month.records for month in filtered.months) == len(filtered.records)
    assert filtered.summary.last_record_date == filtered.records[-1].event_date
    assert json.loads(history_json(filtered))["filters"] == {"activity_count": "unknown"}
    assert filter_history(history, HistoryFilters()) is history


def test_filter_combines_weapon_role_and_source(conn: Connection) -> None:
    end = date(2026, 10, 20)
    period = trailing_period(end, 12)
    history = build_person_history(conn, "FIC-009", period=period, generated_on=end)
    filters = HistoryFilters(
        weapon_system_id="m270-mlrs",
        participation_role=ParticipationRole.SECTION_CHIEF,
        record_source="manual",
        activity_count="known",
    )
    filtered = filter_history(history, filters)
    assert tuple(record.event_id for record in filtered.records) == ("EVT-DEMO-04",)
    assert filtered.summary.weapon_systems == {"M270 MLRS": 1}
    assert filtered.summary.known_launches_total == 2
    assert json.loads(history_json(filtered))["filters"]["weapon_name"] == "M270 MLRS"


def test_imported_records_share_the_summary_and_filter_key(conn: Connection) -> None:
    draft = dict(DEMO_EVENTS)["EVT-DEMO-04"].model_copy(update={"event_date": date(2026, 7, 29)})
    event_id = store.save_draft(conn, draft, intake_source=IntakeSource.IMPORT)
    assert store.approve_event(conn, event_id, 1)
    end = date(2026, 10, 20)
    period = trailing_period(end, 12)
    history = build_person_history(conn, "FIC-009", period=period, generated_on=end)
    filtered = filter_history(history, HistoryFilters(record_source="imported"))
    assert filtered.summary.sources == {"imported": 1}
    assert history.summary.sources["imported"] == 1
    assert [entry.event_id for entry in filtered.records] == [event_id]
