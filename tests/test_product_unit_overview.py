"""Unit totals deduplicate events while personnel rows match approved histories."""

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from sqlite3 import Connection

import pytest

from blastbridge.product import store
from blastbridge.product.followup import FollowUpState
from blastbridge.product.occupational_history import build_person_history, trailing_period
from blastbridge.product.patterns import PatternResult, PatternStatus
from blastbridge.product.readiness import ReadinessAssessment, ReadinessStatus
from blastbridge.product.seed import DEMO_EVENTS, DEMO_PEOPLE, DEMO_SOURCE_DRAFTS
from blastbridge.product.unit_overview import build_unit_overview, sections

AS_OF = date(2026, 10, 20)
PERIOD = trailing_period(AS_OF, 6)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[Connection]:
    connection = store.connect(tmp_path / "overview.sqlite")
    store.init_db(connection)
    store.seed_people(connection, DEMO_PEOPLE)
    store.seed_demo_events(connection, DEMO_EVENTS)
    store.seed_demo_drafts(connection, DEMO_SOURCE_DRAFTS)
    yield connection
    connection.close()


def test_personnel_matches_individual_history(conn: Connection) -> None:
    overview = build_unit_overview(conn, period=PERIOD, assessments={})
    assert overview.person_ids == tuple(person.person_id for person in DEMO_PEOPLE)
    assert len(overview.personnel) == len(DEMO_PEOPLE)
    assert [(row.section, row.name) for row in overview.personnel] == sorted(
        (person.section, person.display_name) for person in DEMO_PEOPLE
    )
    for row in overview.personnel:
        history = build_person_history(conn, row.person_id, period=PERIOD, generated_on=AS_OF)
        summary = history.summary
        assert row.approved_events == summary.approved_events
        assert row.distinct_event_days == summary.distinct_event_days
        assert row.last_record_date == summary.last_record_date
        assert row.unknown_count_records == summary.unknown_count_records
    assert sum(month.participations for month in overview.activity) == sum(
        row.approved_events for row in overview.personnel
    )


def test_section_scope_and_stable_findings(conn: Connection) -> None:
    assert sections(conn) == ["1st Section", "2nd Section", "3rd Section"]
    whole = build_unit_overview(conn, period=PERIOD, assessments={})
    third = build_unit_overview(conn, period=PERIOD, assessments={}, section="3rd Section")
    assert third.person_ids == ("FIC-009", "FIC-010", "FIC-011", "FIC-012")
    assert third.metrics.personnel == 4
    assert third.metrics.approved_events == third.metrics.distinct_event_days == 6
    assert whole.metrics.approved_events == 8
    assert third.metrics.pending_drafts == third.metrics.possible_shared_events == 0
    assert whole.metrics.pending_drafts == 2
    assert whole.metrics.possible_shared_events == 1
    assert [finding.code for finding in whole.findings] == [
        "unknown_activity_count",
        "location_not_recorded",
        "possible_shared_event",
        "pending_drafts",
        "insufficient_history",
        "months_without_records",
    ]
    assert whole.findings[0].event_ids == ("EVT-DEMO-03", "EVT-DEMO-06", "EVT-DEMO-C3")
    assert whole.findings[1].count == 0
    assert whole.findings[2].event_ids == ("EVT-DEMO-S1", "EVT-DEMO-S2")
    assert [finding.code for finding in third.findings] == [item.code for item in whole.findings]


def _assessment(
    person_id: str, pattern_status: PatternStatus, readiness: ReadinessStatus
) -> ReadinessAssessment:
    return ReadinessAssessment(
        person_id=person_id,
        analysis_as_of=AS_OF,
        ml_pattern=PatternResult(
            status=pattern_status,
            score=None,
            threshold=None,
            analysis_as_of=AS_OF,
            comparisons=(),
            differing=(),
            anomalous=pattern_status is PatternStatus.ATYPICAL_ELEVATED_ACTIVITY,
            elevated_features=(),
        ),
        symptom_followup_status=FollowUpState.URGENT_EVALUATION_RECOMMENDED,
        urgent_status=True,
        data_quality_notes=(),
        overall_readiness_status=readiness,
        evidence_lines=(),
    )


def test_review_priority_tracks_occupational_pattern(conn: Connection) -> None:
    assessments = {
        "FIC-001": _assessment(
            "FIC-001", PatternStatus.ATYPICAL_ELEVATED_ACTIVITY, ReadinessStatus.URGENT_EVALUATION
        ),
        "FIC-002": _assessment(
            "FIC-002", PatternStatus.TYPICAL_RECORDED_PATTERN, ReadinessStatus.REVIEW_PRIORITY
        ),
        "FIC-003": _assessment(
            "FIC-003", PatternStatus.PATTERN_NOT_AVAILABLE, ReadinessStatus.URGENT_EVALUATION
        ),
    }
    overview = build_unit_overview(conn, period=PERIOD, assessments=assessments)
    assert overview.metrics.review_priority == 1
    assert overview.metrics.insufficient_history == len(DEMO_PEOPLE) - 2
