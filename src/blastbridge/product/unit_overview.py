"""Summarize recorded activity and existing assessment signals for a roster scope."""

import sqlite3
from collections.abc import Mapping, Sequence
from datetime import date

from . import store
from .evidence import SharedEventCandidate, participants, possible_shared_events
from .followup import FollowUpState
from .models import EventStatus, ProductModel, TrainingEvent
from .occupational_history import (
    LIMITATIONS,
    CoverageState,
    MonthWindow,
    ReportingPeriod,
    build_person_history,
    month_windows,
)
from .patterns import PatternStatus
from .readiness import ReadinessAssessment, ReadinessStatus


class UnitMetrics(ProductModel):
    personnel: int
    approved_events: int
    distinct_event_days: int
    elevated_pattern: int
    insufficient_history: int
    unknown_count_records: int
    pending_drafts: int
    possible_shared_events: int


class MonthActivity(MonthWindow):
    approved_events: int
    event_days: int
    participations: int
    unknown_count_events: int
    state: CoverageState


class Finding(ProductModel):
    code: str
    title: str
    count: int
    detail: str
    person_ids: tuple[str, ...] = ()
    event_ids: tuple[str, ...] = ()


class PersonnelRow(ProductModel):
    person_id: str
    name: str
    callsign: str
    section: str
    home_position: str
    approved_events: int
    distinct_event_days: int
    last_record_date: date | None
    unknown_count_records: int
    pattern_status: PatternStatus | None
    followup_state: FollowUpState | None
    readiness: ReadinessStatus | None


class UnitOverview(ProductModel):
    scope_label: str
    person_ids: tuple[str, ...]
    metrics: UnitMetrics
    activity: tuple[MonthActivity, ...]
    findings: tuple[Finding, ...]
    shared_candidates: tuple[SharedEventCandidate, ...]
    personnel: tuple[PersonnelRow, ...]
    limitations: tuple[str, ...] = LIMITATIONS


def sections(conn: sqlite3.Connection) -> list[str]:
    """List roster sections in name order."""
    return sorted({person.section for person in store.list_people(conn)})


def period_shared_events(
    sources: Sequence[TrainingEvent],
    period: ReportingPeriod,
    scope: set[str] | None,
) -> list[SharedEventCandidate]:
    """Find possible shared events within the reporting period and roster scope."""
    current = [
        source for source in sources if period.start <= source.draft.event_date <= period.end
    ]
    current_ids = {source.event_id for source in current}
    relevant_ids = {
        source.event_id for source in current if scope is None or participants(source) & scope
    }
    # A reconstruction can resolve two in-period sources even when dated outside the period.
    return [
        candidate
        for candidate in possible_shared_events(sources)
        if current_ids.issuperset(candidate.source_ids)
        and relevant_ids.intersection(candidate.source_ids)
    ]


def _month_activity(
    window: MonthWindow,
    event_dates: Mapping[str, date],
    event_people: Mapping[str, set[str]],
    unknown_ids: set[str],
) -> MonthActivity:
    ids = {event_id for event_id, day in event_dates.items() if window.start <= day <= window.end}
    return MonthActivity(
        month=window.month,
        start=window.start,
        end=window.end,
        partial=window.partial,
        approved_events=len(ids),
        event_days=len({event_dates[event_id] for event_id in ids}),
        participations=sum(len(event_people[event_id]) for event_id in ids),
        unknown_count_events=len(ids & unknown_ids),
        state="records_available" if ids else "no_records_available",
    )


def _personnel_rows(
    conn: sqlite3.Connection,
    person_ids: tuple[str, ...],
    period: ReportingPeriod,
    assessments: Mapping[str, ReadinessAssessment],
) -> tuple[PersonnelRow, ...]:
    rows = []
    for person_id in person_ids:
        history = build_person_history(conn, person_id, period=period, generated_on=period.end)
        person, summary = history.person, history.summary
        assessment = assessments.get(person_id)
        pattern = assessment.ml_pattern if assessment else None
        rows.append(
            PersonnelRow(
                person_id=person_id,
                name=person.display_name,
                callsign=person.callsign,
                section=person.section,
                home_position=person.home_position,
                approved_events=summary.approved_events,
                distinct_event_days=summary.distinct_event_days,
                last_record_date=summary.last_record_date,
                unknown_count_records=summary.unknown_count_records,
                pattern_status=pattern.status if pattern else None,
                followup_state=assessment.symptom_followup_status if assessment else None,
                readiness=assessment.overall_readiness_status if assessment else None,
            )
        )
    return tuple(sorted(rows, key=lambda row: (row.section, row.name, row.person_id)))


def build_unit_overview(
    conn: sqlite3.Connection,
    *,
    period: ReportingPeriod,
    assessments: Mapping[str, ReadinessAssessment],
    section: str | None = None,
) -> UnitOverview:
    """Summarize approved activity and surface unresolved records for human review."""
    person_ids = tuple(
        sorted(
            person.person_id
            for person in store.list_people(conn)
            if section is None or person.section == section
        )
    )
    scope = set(person_ids)
    drafts = store.list_events(conn, EventStatus.DRAFT, limit=-1)
    approved = store.list_events(conn, EventStatus.APPROVED, limit=-1)
    sources = [*drafts, *approved]
    event_people = {event.event_id: participants(event) & scope for event in sources}
    recorded = [
        event
        for event in approved
        if event_people[event.event_id] and period.start <= event.draft.event_date <= period.end
    ]
    event_dates = {event.event_id: event.draft.event_date for event in recorded}
    unknown_ids = {event.event_id for event in recorded if event.draft.unknown_crew_count}
    unknown_people = {
        member.person_id
        for event in recorded
        for crew in event.draft.crews
        if crew.physical_event_count is None
        for member in crew.members
        if member.person_id in scope
    }
    missing_location_ids = {
        event.event_id for event in recorded if event.draft.location_unit is None
    }
    pending_ids = {
        event.event_id for event in drafts if section is None or event_people[event.event_id]
    }
    candidate_scope = scope if section is not None else None
    candidates = tuple(period_shared_events(sources, period, candidate_scope))
    shared_ids = {event_id for candidate in candidates for event_id in candidate.source_ids}

    personnel = _personnel_rows(conn, person_ids, period, assessments)
    insufficient_ids = tuple(
        sorted(
            row.person_id
            for row in personnel
            if row.pattern_status in (None, PatternStatus.PATTERN_NOT_AVAILABLE)
        )
    )
    activity = tuple(
        _month_activity(window, event_dates, event_people, unknown_ids)
        for window in month_windows(period)
    )
    empty_months = [month.label for month in activity if not month.approved_events]

    def affected_people(event_ids: set[str]) -> tuple[str, ...]:
        return tuple(sorted({person_id for key in event_ids for person_id in event_people[key]}))

    return UnitOverview(
        scope_label=section if section is not None else "All personnel",
        person_ids=person_ids,
        metrics=UnitMetrics(
            personnel=len(person_ids),
            approved_events=len(event_dates),
            distinct_event_days=len(set(event_dates.values())),
            elevated_pattern=sum(
                row.pattern_status is PatternStatus.ATYPICAL_ELEVATED_ACTIVITY for row in personnel
            ),
            insufficient_history=len(insufficient_ids),
            unknown_count_records=len(unknown_ids),
            pending_drafts=len(pending_ids),
            possible_shared_events=len(candidates),
        ),
        activity=activity,
        shared_candidates=candidates,
        findings=(
            Finding(
                code="unknown_activity_count",
                title="Unknown activity count",
                count=len(unknown_ids),
                detail="Approved events with an Unknown crew count.",
                person_ids=tuple(sorted(unknown_people)),
                event_ids=tuple(sorted(unknown_ids)),
            ),
            Finding(
                code="location_not_recorded",
                title="Location not recorded",
                count=len(missing_location_ids),
                detail="Approved events without a recorded location.",
                person_ids=affected_people(missing_location_ids),
                event_ids=tuple(sorted(missing_location_ids)),
            ),
            Finding(
                code="possible_shared_event",
                title="Possible shared event",
                count=len(candidates),
                detail="Source pairs that may describe the same training event.",
                person_ids=affected_people(shared_ids),
                event_ids=tuple(sorted(shared_ids)),
            ),
            Finding(
                code="pending_drafts",
                title="Pending drafts",
                count=len(pending_ids),
                detail="Currently pending (any date). Drafts awaiting human review.",
                person_ids=affected_people(pending_ids),
                event_ids=tuple(sorted(pending_ids)),
            ),
            Finding(
                code="insufficient_history",
                title="Insufficient history",
                count=len(insufficient_ids),
                detail="Personnel without an available occupational pattern comparison.",
                person_ids=insufficient_ids,
            ),
            Finding(
                code="months_without_records",
                title="Months without records",
                count=len(empty_months),
                detail=(
                    f"No approved records available for {', '.join(empty_months)}."
                    if empty_months
                    else "Approved records are available in every reporting month."
                ),
            ),
        ),
        personnel=personnel,
    )
