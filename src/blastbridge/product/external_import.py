"""Preview external training records locally and save eligible records as drafts."""

import csv
import hashlib
import sqlite3
from collections.abc import Sequence
from datetime import date
from enum import StrEnum
from io import StringIO
from typing import Literal

from pydantic import ValidationError

from blastbridge.models.enums import EventType
from blastbridge.models.reference import CanonicalWeapon
from blastbridge.models.training_tempo import TrainingContext

from . import store
from .agent_tools import search_roster, search_weapon_catalog
from .evidence import possible_shared_events
from .models import (
    CrewPosition,
    EventStatus,
    ExternalRef,
    IntakeSource,
    Person,
    ProductModel,
    TrainingEvent,
    TrainingEventDraft,
)

SCHEMA = "blastbridge.external-training-records"
SCHEMA_VERSION = 1
HEADER = (
    "source_system",
    "external_record_id",
    "event_date",
    "weapon",
    "event_type",
    "training_context",
    "location",
    "crew_name",
    "physical_event_count",
    "participant",
    "position",
)
MAX_BYTES = 1_000_000
MAX_ROWS = 500

type ImportStatus = Literal["ready", "needs_attention", "already_imported"]
type ImportOutcome = Literal["created", "already_imported", "failed"]
type RelatedRecord = tuple[str, EventStatus, tuple[str, ...]]
type ImportRow = tuple[int, dict[str, str]]


class ImportFinding(ProductModel):
    code: str
    message: str
    row: int | None = None
    field: str | None = None


class ImportRecord(ProductModel):
    external_key: str
    source_system: str
    external_record_id: str
    rows: tuple[int, ...]
    draft: TrainingEventDraft | None = None
    findings: tuple[ImportFinding, ...] = ()
    unknown_fields: tuple[str, ...] = ()
    status: ImportStatus
    existing_event_id: str | None = None
    related: tuple[RelatedRecord, ...] = ()


class ImportPreview(ProductModel):
    file_name: str
    file_sha256: str
    rows_received: int
    records: tuple[ImportRecord, ...] = ()
    file_findings: tuple[ImportFinding, ...] = ()


def _external_key(source_system: str, external_record_id: str) -> str:
    return f"{source_system.strip().casefold()}:{external_record_id.strip().casefold()}"


def _weapon(value: str, catalog: Sequence[CanonicalWeapon]) -> CanonicalWeapon | None:
    exact = [
        weapon
        for weapon in catalog
        if value.casefold()
        in {
            key.casefold()
            for key in (weapon.weapon_system_id, weapon.canonical_name, *weapon.aliases)
        }
    ]
    return exact[0] if len(exact) == 1 and search_weapon_catalog(value, exact) else None


def _person_matches(value: str, people: Sequence[Person]) -> tuple[str, ...]:
    exact = [
        person
        for person in people
        if value.casefold()
        in {
            person.person_id.casefold(),
            person.display_name.casefold(),
            person.callsign.casefold(),
        }
    ]
    ids = {person.person_id for person in exact if value.casefold() == person.person_id.casefold()}
    ids.update(str(match["person_id"]) for match in search_roster(value, exact))
    return tuple(sorted(ids))


def _enum_member[T: StrEnum](value: str, kind: type[T]) -> T | None:
    return next(
        (member for member in kind if value in (member.value, member.value.replace("_", " "))),
        None,
    )


_CONTEXT_LABELS = {
    "home station": TrainingContext.HOME_STATION,
    "ctc/large-scale exercise": TrainingContext.CTC_LARGE_SCALE_EXERCISE,
    "qualification": TrainingContext.QUALIFICATION,
}


def _related(
    draft: TrainingEventDraft, existing: Sequence[TrainingEvent]
) -> tuple[RelatedRecord, ...]:
    by_id = {
        event.event_id: event
        for event in existing
        if event.status in (EventStatus.DRAFT, EventStatus.APPROVED)
        and event.draft.event_date == draft.event_date
        and event.draft.weapon_system_id == draft.weapon_system_id
    }
    preview_id = "external-import-preview"
    while preview_id in by_id:
        preview_id += "-"
    sample = TrainingEvent(
        event_id=preview_id,
        status=EventStatus.DRAFT,
        intake_source=IntakeSource.IMPORT,
        revision=1,
        draft=draft,
    )
    related = []
    for candidate in possible_shared_events([sample, *by_id.values()]):
        if preview_id in candidate.source_ids:
            first, second = candidate.source_ids
            event_id = second if first == preview_id else first
            signals = tuple(signal.name for signal in candidate.signals)
            related.append((event_id, by_id[event_id].status, signals))
    return tuple(sorted(related))


def _record(
    key: str,
    rows: list[ImportRow],
    people: Sequence[Person],
    catalog: Sequence[CanonicalWeapon],
    existing: Sequence[TrainingEvent],
    already_imported: str | None,
    today: date,
) -> ImportRecord:
    findings: list[ImportFinding] = []
    unknown: set[str] = set()
    event: dict[str, object] = {}
    crews: dict[str, dict[str, object]] = {}
    members: dict[str, list[dict[str, object]]] = {}
    seen_people: set[str] = set()

    for line, row in rows:

        def report(code: str, message: str, field: str, *, row_number: int = line) -> None:
            findings.append(ImportFinding(code=code, message=message, row=row_number, field=field))

        event_date: date | None
        try:
            event_date = date.fromisoformat(row["event_date"])
            if row["event_date"] != event_date.isoformat():
                raise ValueError("expected YYYY-MM-DD")
        except ValueError:
            event_date = None
            report("invalid_date", "Use an ISO date in YYYY-MM-DD format.", "event_date")
        if event_date is not None and event_date > today:
            report("future_date", "The event date is in the future.", "event_date")

        weapon = _weapon(row["weapon"], catalog)
        if weapon is None:
            report("unresolved_weapon", "Enter a unique exact weapon ID, name or alias.", "weapon")
        event_type = _enum_member(row["event_type"].casefold(), EventType)
        if event_type is None:
            report("invalid_event_type", "The event type is not recognized.", "event_type")
        elif event_type is EventType.UNKNOWN:
            unknown.add("Event type")
        context = row["training_context"].casefold()
        training_context = _CONTEXT_LABELS.get(context) or _enum_member(context, TrainingContext)
        if training_context is None:
            report("invalid_context", "The training context is not recognized.", "training_context")
        elif training_context is TrainingContext.UNKNOWN:
            unknown.add("Training context")
        location = row["location"] or None
        if location is None:
            unknown.add("Location")
        values = {
            "event_date": event_date,
            "weapon": weapon.weapon_system_id if weapon else None,
            "event_type": event_type,
            "training_context": training_context,
            "location": location,
        }
        for field, value in values.items():
            if field in event and event[field] != value:
                report("conflicting_event_field", "Rows disagree on this event field.", field)
            event.setdefault(field, value)
        if weapon:
            event.setdefault("weapon_name", weapon.canonical_name)

        crew = row["crew_name"]
        if not crew:
            report("missing_crew", "Enter a crew name.", "crew_name")
        raw_count = row["physical_event_count"]
        digits = raw_count.lstrip("0")
        count = None
        if not raw_count or raw_count.casefold() == "unknown":
            unknown.add(f"{crew} activity count")
        elif raw_count.isascii() and digits.isdecimal() and len(digits) <= 3:
            count = int(digits)
        else:
            report(
                "invalid_count", "Enter a count from 1 to 999 or Unknown.", "physical_event_count"
            )
        crew_data = crews.setdefault(crew, {"crew_name": crew, "physical_event_count": count})
        if crew_data["physical_event_count"] != count:
            report("conflicting_crew_count", "Crew rows disagree on count.", "physical_event_count")

        matches = _person_matches(row["participant"], people)
        if len(matches) != 1:
            code = "ambiguous_participant" if matches else "unresolved_participant"
            report(code, "Enter a unique exact person ID, display name or callsign.", "participant")
        elif matches[0] in seen_people:
            report(
                "duplicate_participant", "A person can appear only once per record.", "participant"
            )
        else:
            seen_people.add(matches[0])
        position = next(
            (
                item
                for item in CrewPosition
                if row["position"].casefold() in (item.value, item.label.casefold())
            ),
            None,
        )
        if position is None:
            report("invalid_position", "The crew position is not recognized.", "position")
        if len(matches) == 1 and position is not None:
            members.setdefault(crew, []).append({"person_id": matches[0], "position": position})

    draft = None
    if not findings:
        draft = TrainingEventDraft.model_validate(
            {
                "event_date": event["event_date"],
                "weapon_system_id": event["weapon"],
                "weapon_name": event["weapon_name"],
                "event_type": event["event_type"],
                "training_context": event["training_context"],
                "location_unit": event["location"],
                "crews": [
                    {**crew_data, "members": members[crew]} for crew, crew_data in crews.items()
                ],
            }
        )
    return ImportRecord(
        external_key=key,
        source_system=rows[0][1]["source_system"],
        external_record_id=rows[0][1]["external_record_id"],
        rows=tuple(line for line, _ in rows),
        draft=draft,
        findings=tuple(findings),
        unknown_fields=tuple(sorted(unknown)),
        status="already_imported" if already_imported else "ready" if draft else "needs_attention",
        existing_event_id=already_imported,
        related=_related(draft, existing) if draft else (),
    )


def parse_import(
    data: bytes,
    file_name: str,
    *,
    people: Sequence[Person],
    catalog: Sequence[CanonicalWeapon],
    existing: Sequence[TrainingEvent],
    today: date,
    conn: sqlite3.Connection | None = None,
) -> ImportPreview:
    """Validate bounded UTF-8 CSV input without writing to the store."""
    digest = hashlib.sha256(data).hexdigest()

    def invalid(code: str, message: str, received: int = 0) -> ImportPreview:
        return ImportPreview(
            file_name=file_name,
            file_sha256=digest,
            rows_received=received,
            file_findings=(ImportFinding(code=code, message=message),),
        )

    if len(data) > MAX_BYTES:
        return invalid("file_too_large", "Use a file of at most 1 MB.")
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return invalid("invalid_encoding", "Use UTF-8 CSV.")
    reader = csv.reader(StringIO(content, newline=""), strict=True)
    groups: dict[str, list[ImportRow]] = {}
    file_findings = []
    received = 0
    try:
        if tuple(next(reader, ())) != HEADER:
            return invalid("invalid_header", "The header must match the external training schema.")
        while True:
            line = reader.line_num + 1
            cells = next(reader, None)
            if cells is None:
                break
            if not cells:
                continue
            received += 1
            if received > MAX_ROWS:
                return invalid("too_many_rows", "Use at most 500 data rows.", received)
            if len(cells) != len(HEADER):
                return invalid(
                    "invalid_row", f"Line {line} has the wrong number of columns.", received
                )
            row = dict(zip(HEADER, (cell.strip() for cell in cells), strict=True))
            source, external_id = row["source_system"], row["external_record_id"]
            if not source or not external_id or ":" in source:
                file_findings.append(
                    ImportFinding(
                        code="invalid_external_key",
                        message="Provide a source system without a colon and a record ID.",
                        row=line,
                        field=(
                            "source_system" if not source or ":" in source else "external_record_id"
                        ),
                    )
                )
                continue
            groups.setdefault(_external_key(source, external_id), []).append((line, row))
    except csv.Error as exc:
        message = f"CSV could not be read near line {reader.line_num}: {exc}"
        return invalid("invalid_csv", message, received)

    return ImportPreview(
        file_name=file_name,
        file_sha256=digest,
        rows_received=received,
        records=tuple(
            _record(
                key,
                rows,
                people,
                catalog,
                existing,
                store.find_external_event(conn, key) if conn is not None else None,
                today,
            )
            for key, rows in groups.items()
        ),
        file_findings=tuple(file_findings),
    )


def commit_import(
    conn: sqlite3.Connection, preview: ImportPreview
) -> tuple[tuple[str, ImportOutcome, str], ...]:
    """Save eligible drafts and return an event ID or a failure message for each attempt."""
    results: list[tuple[str, ImportOutcome, str]] = []
    for record in preview.records:
        if record.status != "ready" or record.draft is None:
            continue
        try:
            ref = ExternalRef(
                source_system=record.source_system,
                external_record_id=record.external_record_id,
                file_name=preview.file_name,
                file_sha256=preview.file_sha256,
                rows=record.rows,
            )
            event_id = store.save_draft(
                conn,
                record.draft,
                intake_source=IntakeSource.IMPORT,
                external_key=record.external_key,
                external_ref=ref,
            )
        except sqlite3.IntegrityError:
            existing_id = store.find_external_event(conn, record.external_key)
            if existing_id is None:
                raise
            results.append((record.external_key, "already_imported", existing_id))
        except (store.StoreError, ValidationError) as exc:
            results.append((record.external_key, "failed", str(exc)))
        else:
            results.append((record.external_key, "created", event_id))
    return tuple(results)
