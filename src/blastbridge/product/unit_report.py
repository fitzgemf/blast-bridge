"""Export the dashboard's documentation figures with approved correction evidence."""

import json
import sqlite3
from datetime import date
from typing import Final, Literal

from pydantic import ConfigDict, Field

from . import store
from .evidence import evidence_display, participants
from .models import EventStatus, ExternalRef, ProductModel
from .occupational_history import LIMITATIONS, ReportingPeriod
from .unit_overview import Finding, MonthActivity, UnitOverview

SCHEMA: Final = "blastbridge.unit-documentation-quality"
SCHEMA_VERSION: Final = "1.0"

_REPORT_LIMITATIONS = (
    *LIMITATIONS,
    "Counts come from approved records only. Drafts and rejected records are excluded.",
    "The bundled demo uses fictional personnel and training records.",
    "This report does not assign a composite score.",
)


class DocumentationPerson(ProductModel):
    name: str
    person_id: str
    section: str
    role: str
    approved_events: int
    distinct_event_days: int
    last_record_date: date | None
    unknown_count_records: int
    insufficient_history: bool


class DocumentationMetrics(ProductModel):
    personnel: int
    approved_events: int
    distinct_event_days: int
    insufficient_history: int
    unknown_count_records: int
    pending_drafts: int
    possible_shared_events: int


class DocumentationChange(ProductModel):
    field: str
    label: str
    before: object
    after: object
    before_text: str
    after_text: str


class DocumentationCorrection(ProductModel):
    correction_id: str
    original_id: str
    supplement_id: str
    external_ref: ExternalRef | None
    changes: tuple[DocumentationChange, ...]


class UnitDocumentationReport(ProductModel):
    model_config = ConfigDict(serialize_by_alias=True)

    schema_id: Literal["blastbridge.unit-documentation-quality"] = Field(SCHEMA, alias="schema")
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    unit: str
    scope_label: str
    period: ReportingPeriod
    analysis_date: date
    generated_on: date
    metrics: DocumentationMetrics
    activity: tuple[MonthActivity, ...]
    findings: tuple[Finding, ...]
    personnel: tuple[DocumentationPerson, ...]
    corrections: tuple[DocumentationCorrection, ...]
    limitations: tuple[str, ...] = _REPORT_LIMITATIONS


def _corrections(
    conn: sqlite3.Connection, period: ReportingPeriod, scope: set[str]
) -> tuple[DocumentationCorrection, ...]:
    corrections = []
    versions = [
        *store.list_events(conn, EventStatus.APPROVED, limit=-1),
        *store.list_events(conn, EventStatus.SUPERSEDED, limit=-1),
    ]
    for event in versions:
        if (
            event.amends is None
            or not period.start <= event.draft.event_date <= period.end
            or not participants(event) & scope
        ):
            continue
        supplement_id = next(
            source for source in event.reconstructed_from or () if source != event.amends
        )
        history = store.record_history(conn, event.event_id)
        chain = {entry.event_id: entry for entry in history.entries}
        weapon_names = {event.draft.weapon_system_id: event.draft.weapon_name}
        index = next(
            i for i, entry in enumerate(history.entries) if entry.event_id == event.event_id
        )
        correction = DocumentationCorrection(
            correction_id=event.event_id,
            original_id=event.amends,
            supplement_id=supplement_id,
            external_ref=chain[supplement_id].external_ref,
            changes=tuple(
                DocumentationChange(
                    field=change.field,
                    label=change.label,
                    before=change.before,
                    after=change.after,
                    before_text=evidence_display(change.field, change.before, weapon_names),
                    after_text=evidence_display(change.field, change.after, weapon_names),
                )
                for change in chain[event.event_id].changes
            ),
        )
        corrections.append((history.entries[0].event_id, index, correction))
    return tuple(item[2] for item in sorted(corrections, key=lambda item: (item[0], item[1])))


def build_unit_report(
    overview: UnitOverview, *, conn: sqlite3.Connection, generated_on: date
) -> UnitDocumentationReport:
    """Reuse dashboard totals, adding roster context and captured correction changes."""
    period = ReportingPeriod(
        start=overview.activity[0].start,
        end=overview.activity[-1].end,
        months=len(overview.activity),
    )
    scope = set(overview.person_ids)
    units = {person.unit for person in store.list_people(conn) if person.person_id in scope}
    insufficient_ids = {
        person_id
        for finding in overview.findings
        if finding.code == "insufficient_history"
        for person_id in finding.person_ids
    }
    return UnitDocumentationReport(
        unit=", ".join(sorted(units)) or "No unit recorded",
        scope_label=overview.scope_label,
        period=period,
        analysis_date=period.end,
        generated_on=generated_on,
        metrics=DocumentationMetrics.model_validate(
            overview.metrics.model_dump(exclude={"elevated_pattern"})
        ),
        activity=overview.activity,
        findings=overview.findings,
        personnel=tuple(
            DocumentationPerson(
                name=row.name,
                person_id=row.person_id,
                section=row.section,
                role=row.home_position,
                approved_events=row.approved_events,
                distinct_event_days=row.distinct_event_days,
                last_record_date=row.last_record_date,
                unknown_count_records=row.unknown_count_records,
                insufficient_history=row.person_id in insufficient_ids,
            )
            for row in overview.personnel
        ),
        corrections=_corrections(conn, period, scope),
    )


def unit_report_json(report: UnitDocumentationReport) -> str:
    data = report.model_dump(mode="json")
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
