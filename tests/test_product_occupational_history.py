"""Approved occupational participation is the boundary for history and export."""

import json
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from sqlite3 import Connection

import pytest

from blastbridge.product import store
from blastbridge.product.occupational_history import (
    OccupationalHistory,
    ReportingPeriod,
    build_person_history,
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
    assert json.loads(encoded)["schema_version"] == "1.0"
    assert OccupationalHistory.model_validate_json(encoded) == history
