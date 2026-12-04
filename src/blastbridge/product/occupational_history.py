"""Aggregate approved occupational records for the person view and exports."""

import json
import sqlite3
from calendar import monthrange
from collections import Counter
from collections.abc import Iterator
from datetime import date
from typing import Final, Literal

from pydantic import ConfigDict, Field

from blastbridge.models.training_tempo import ParticipationRole

from . import store
from .evidence import participants
from .models import (
    EventStatus,
    HistoryEntry,
    IntakeSource,
    ProductModel,
    TrainingEvent,
    provenance_text,
)

SCHEMA: Final = "blastbridge.occupational-history"
SCHEMA_VERSION: Final = "1.1"

type CoverageState = Literal["records_available", "no_records_available"]

LIMITATIONS = (
    "Exposure is not injury.",
    "Unknown counts are never zero.",
    "Absence of records is not absence of training.",
    "First and last record dates do not establish service coverage.",
    "Counts measure recorded physical launches only and do not measure dose, pressure, or risk.",
)
_MONTH_ABBREVIATIONS = tuple("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())


class ReportingPeriod(ProductModel):
    start: date
    end: date
    months: int


def trailing_period(end: date, months: int) -> ReportingPeriod:
    """Include the analysis date and the preceding calendar months."""
    if months not in (6, 12, 24):
        raise ValueError("months must be 6, 12, or 24")
    year, month = divmod(end.year * 12 + end.month - months, 12)
    return ReportingPeriod(start=date(year, month + 1, 1), end=end, months=months)


class MonthWindow(ProductModel):
    month: str
    start: date
    end: date
    partial: bool

    @property
    def label(self) -> str:
        return f"{_MONTH_ABBREVIATIONS[self.start.month - 1]} {self.start.year}"


def month_windows(period: ReportingPeriod) -> Iterator[MonthWindow]:
    """Yield calendar months clipped to the inclusive reporting dates."""
    first = period.start.replace(day=1)
    while first <= period.end:
        last = first.replace(day=monthrange(first.year, first.month)[1])
        start, end = max(first, period.start), min(last, period.end)
        yield MonthWindow(
            month=f"{first.year:04d}-{first.month:02d}",
            start=start,
            end=end,
            partial=start != first or end != last,
        )
        if last >= period.end:
            break
        year, month = divmod(first.year * 12 + first.month, 12)
        first = date(year, month + 1, 1)


class MonthCoverage(MonthWindow):
    records: int
    event_days: int
    state: CoverageState


class HistoryPerson(ProductModel):
    person_id: str
    display_name: str
    callsign: str
    unit: str
    section: str
    home_position: str


class HistoryRecord(HistoryEntry):
    count_known: bool
    provenance: str
    evidence_refs: tuple[str, ...]
    amends: str | None = Field(default=None, exclude_if=lambda value: value is None)

    @property
    def record_source(self) -> str:
        if self.amends:
            return "correction"
        if self.intake_source is IntakeSource.IMPORT:
            return "imported"
        return self.intake_source.value


def record_source_label(source: str) -> str:
    return source.replace("_", " ").capitalize()


class HistorySummary(ProductModel):
    approved_events: int
    distinct_event_days: int
    first_record_date: date | None
    last_record_date: date | None
    all_recorded_first_date: date | None
    all_recorded_last_date: date | None
    weapon_systems: dict[str, int]
    roles: dict[str, int]
    known_count_records: int
    unknown_count_records: int
    known_launches_total: int | None
    sources: dict[str, int]


class ExcludedRecords(ProductModel):
    drafts: int
    rejected: int
    records_outside_period: int


class MissingItem(ProductModel):
    code: str
    text: str
    event_ids: tuple[str, ...] = ()


class HistoryFilters(ProductModel):
    weapon_system_id: str | None = None
    weapon_name: str | None = None
    participation_role: ParticipationRole | None = None
    activity_count: Literal["known", "unknown"] | None = None
    record_source: str | None = None

    @property
    def active(self) -> bool:
        return any(
            (
                self.weapon_system_id,
                self.participation_role,
                self.activity_count,
                self.record_source,
            )
        )

    def labels(self) -> tuple[str, ...]:
        """Describe the selected filters without depending on matching records."""
        labels = []
        if self.weapon_system_id is not None:
            labels.append(f"Weapon system: {self.weapon_name or self.weapon_system_id}")
        if self.participation_role is not None:
            role = self.participation_role.value.replace("_", " ").capitalize()
            labels.append(f"Participation role: {role}")
        if self.activity_count is not None:
            labels.append(f"Activity count: {self.activity_count.capitalize()}")
        if self.record_source is not None:
            labels.append(f"Record source: {record_source_label(self.record_source)}")
        return tuple(labels)


class OccupationalHistory(ProductModel):
    model_config = ConfigDict(serialize_by_alias=True)

    schema_id: Literal["blastbridge.occupational-history"] = Field(SCHEMA, alias="schema")
    schema_version: Literal["1.0", "1.1"] = SCHEMA_VERSION
    generated_on: date
    period: ReportingPeriod
    person: HistoryPerson
    records: tuple[HistoryRecord, ...]
    summary: HistorySummary
    months: tuple[MonthCoverage, ...]
    excluded: ExcludedRecords
    missing_information: tuple[MissingItem, ...]
    limitations: tuple[str, ...]
    filters: HistoryFilters | None = Field(default=None, exclude_if=lambda value: value is None)


def _approved_provenance(conn: sqlite3.Connection, event: TrainingEvent) -> str:
    """Provenance as the application shows it, including corrections and imported records."""
    if event.amends:
        supplement_id = next(
            (key for key in event.reconstructed_from or () if key != event.amends), None
        )
        source = supplement_id or "supplement not recorded"
        if supplement_id is not None:
            try:
                supplement = store.get_event(conn, supplement_id)
            except store.StoreError:
                supplement = None
            if supplement is not None and supplement.external_ref is not None:
                ref = supplement.external_ref
                source = f"{ref.source_system} {ref.external_record_id}"
        return f"Correction — human approved · from {event.amends} + {source}"
    if event.external_ref is not None:
        ref = event.external_ref
        return (
            f"Organizational record — imported ({ref.source_system} {ref.external_record_id}), "
            "human approved"
        )
    return provenance_text(event.intake_source, EventStatus.APPROVED)


def _participation_record(conn: sqlite3.Connection, entry: HistoryEntry) -> HistoryRecord:
    event = store.get_event(conn, entry.event_id)
    return HistoryRecord(
        **entry.model_dump(),
        count_known=entry.physical_event_count is not None,
        provenance=_approved_provenance(conn, event),
        evidence_refs=(entry.event_id, *(event.reconstructed_from or ())),
        amends=event.amends,
    )


def _month_coverage(window: MonthWindow, records: tuple[HistoryRecord, ...]) -> MonthCoverage:
    days = [
        record.event_date for record in records if window.start <= record.event_date <= window.end
    ]
    return MonthCoverage(
        month=window.month,
        start=window.start,
        end=window.end,
        partial=window.partial,
        records=len(days),
        event_days=len(set(days)),
        state="records_available" if days else "no_records_available",
    )


def _excluded_ids(conn: sqlite3.Connection, person_id: str, status: EventStatus) -> tuple[str, ...]:
    return tuple(
        sorted(
            event.event_id
            for event in store.list_events(conn, status, limit=-1)
            if person_id in participants(event)
        )
    )


def _summarize(
    records: tuple[HistoryRecord, ...],
    first_recorded: date | None,
    last_recorded: date | None,
    *,
    filtered: bool = False,
) -> HistorySummary:
    known_counts = [
        record.physical_event_count for record in records if record.physical_event_count is not None
    ]
    roles = Counter(
        record.participation_role.value.replace("_", " ").capitalize() for record in records
    )
    return HistorySummary(
        approved_events=len({record.event_id for record in records}),
        distinct_event_days=len({record.event_date for record in records}),
        first_record_date=records[0].event_date if records else None,
        last_record_date=records[-1].event_date if records else None,
        all_recorded_first_date=first_recorded,
        all_recorded_last_date=last_recorded,
        weapon_systems=dict(sorted(Counter(record.weapon_name for record in records).items())),
        roles=dict(sorted(roles.items())),
        known_count_records=len(known_counts),
        unknown_count_records=len(records) - len(known_counts),
        known_launches_total=sum(known_counts) if known_counts or not filtered else None,
        sources=dict(sorted(Counter(record.record_source for record in records).items())),
    )


def _missing_information(
    records: tuple[HistoryRecord, ...], months: tuple[MonthCoverage, ...], *, filtered: bool = False
) -> tuple[MissingItem, ...]:
    missing_months = ", ".join(month.label for month in months if not month.records)
    missing = []
    unknown_ids = tuple(record.event_id for record in records if not record.count_known)
    location_ids = tuple(record.event_id for record in records if record.location_unit is None)
    if unknown_ids:
        missing.append(
            MissingItem(
                code="unknown_activity_count",
                text="Physical launch count is unknown for these records.",
                event_ids=unknown_ids,
            )
        )
    if location_ids:
        missing.append(
            MissingItem(
                code="location_not_recorded",
                text="Location was not recorded for these records.",
                event_ids=location_ids,
            )
        )
    if missing_months:
        subject = "matching approved" if filtered else "approved"
        missing.append(
            MissingItem(
                code="months_without_records",
                text=f"No {subject} records available for {missing_months}.",
            )
        )
    return tuple(missing)


def build_person_history(
    conn: sqlite3.Connection, person_id: str, *, period: ReportingPeriod, generated_on: date
) -> OccupationalHistory:
    """Build a deterministic history of approved participation within the period."""
    person = store.get_person(conn, person_id)
    if person is None:
        raise store.StoreError(f"unknown person {person_id}")
    history = sorted(
        store.member_history(conn, person_id), key=lambda entry: (entry.event_date, entry.event_id)
    )
    records = tuple(
        _participation_record(conn, entry)
        for entry in history
        if period.start <= entry.event_date <= period.end
    )
    recorded_days = [entry.event_date for entry in history if entry.event_date <= period.end]
    summary = _summarize(
        records,
        recorded_days[0] if recorded_days else None,
        recorded_days[-1] if recorded_days else None,
    )
    months = tuple(_month_coverage(window, records) for window in month_windows(period))
    drafts = _excluded_ids(conn, person_id, EventStatus.DRAFT)
    rejected = _excluded_ids(conn, person_id, EventStatus.REJECTED)
    missing = _missing_information(records, months)
    if drafts:
        missing += (
            MissingItem(
                code="pending_drafts", text="Drafts are awaiting human review.", event_ids=drafts
            ),
        )
    return OccupationalHistory(
        generated_on=generated_on,
        period=period,
        person=HistoryPerson(
            person_id=person.person_id,
            display_name=person.display_name,
            callsign=person.callsign,
            unit=person.unit,
            section=person.section,
            home_position=person.home_position.label,
        ),
        records=records,
        summary=summary,
        months=months,
        excluded=ExcludedRecords(
            drafts=len(drafts),
            rejected=len(rejected),
            records_outside_period=len(history) - len(records),
        ),
        missing_information=missing,
        limitations=(
            *LIMITATIONS,
            f"Approved records only; {len(drafts)} draft and {len(rejected)} rejected "
            "records naming this person are excluded.",
        ),
    )


def filter_history(history: OccupationalHistory, filters: HistoryFilters) -> OccupationalHistory:
    """Apply filters to recorded participation and recompute the matching coverage."""
    if not filters.active:
        return history
    if filters.weapon_system_id is not None and filters.weapon_name is None:
        names = {record.weapon_system_id: record.weapon_name for record in history.records}
        filters = filters.model_copy(update={"weapon_name": names.get(filters.weapon_system_id)})
    records = tuple(
        record
        for record in history.records
        if (filters.weapon_system_id is None or record.weapon_system_id == filters.weapon_system_id)
        and (
            filters.participation_role is None
            or record.participation_role == filters.participation_role
        )
        and (
            filters.activity_count is None
            or record.count_known == (filters.activity_count == "known")
        )
        and (filters.record_source is None or record.record_source == filters.record_source)
    )
    summary = _summarize(
        records,
        records[0].event_date if records else None,
        records[-1].event_date if records else None,
        filtered=True,
    )
    months = tuple(_month_coverage(window, records) for window in month_windows(history.period))
    pending = tuple(item for item in history.missing_information if item.code == "pending_drafts")
    missing = _missing_information(records, months, filtered=True)
    return history.model_copy(
        update={
            "schema_version": SCHEMA_VERSION,
            "records": records,
            "summary": summary,
            "months": months,
            "missing_information": (*missing, *pending),
            "filters": filters,
        }
    )


def history_json(history: OccupationalHistory) -> str:
    """Serialize the same history used by the person view."""
    data = history.model_dump(mode="json")
    if history.filters is not None:
        data["filters"] = history.filters.model_dump(mode="json", exclude_none=True)
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
