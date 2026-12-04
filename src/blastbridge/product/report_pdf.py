"""Render an occupational history snapshot as a standalone US Letter PDF."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from io import BytesIO
from itertools import zip_longest
from typing import TYPE_CHECKING

from .occupational_history import MonthCoverage, OccupationalHistory

if TYPE_CHECKING:
    from .unit_report import UnitDocumentationReport

_LEFT = 42
_RIGHT = 570
_BOTTOM = 66
_TABLE_WIDTHS = (64, 90, 70, 52, 60, 112, 80)
_TABLE_LABELS = ("Date", "Weapon", "Role", "Crew", "Count", "Provenance", "Evidence refs")
# Application palette: burgundy accent #663845 and charcoal shell #20252B (DeviceRGB, 0-1).
_ACCENT = "0.400 0.220 0.271"
_PAGE_BAND = b"q 0.125 0.145 0.169 rg 0 780 612 12 re f 0.400 0.220 0.271 rg 0 777 612 3 re f Q\n"


def _literal(text: bytes) -> bytes:
    escaped = text.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
    return b"(" + escaped.replace(b"\r", b"\\r").replace(b"\n", b"\\n") + b")"


def _text(text: bytes, x: int, y: int, size: int, *, bold: bool = False) -> bytes:
    font = "F2" if bold else "F1"
    return (
        f"BT /{font} {size} Tf 1 0 0 1 {x} {y} Tm ".encode("ascii") + _literal(text) + b" Tj ET\n"
    )


def _wrap(text: str, width: int, size: int) -> list[str]:
    # Conservative Helvetica and Helvetica-Bold advances in thousandths of an em.
    def advance(character: str) -> int:
        if character in " .,:;!ilI'|-":
            return 335
        if character in "MWmw@%":
            return 1050
        return 750 if character.isascii() else 1050

    limit = width * 1000 // size
    lines = []
    line = ""
    used = 0
    for word in text.split():
        word_width = sum(map(advance, word))
        if line:
            if used + 335 + word_width <= limit:
                line += " " + word
                used += 335 + word_width
                continue
            lines.append(line)
            line, used = "", 0
        for character in word:
            step = advance(character)
            if used + step > limit:
                lines.append(line)
                line, used = "", 0
            line += character
            used += step
    return [*lines, line]


class _Layout:
    def __init__(self) -> None:
        self.pages: list[list[bytes]] = [[]]
        self.y = 744
        self.replaced_characters = False
        self.table_widths: tuple[int, ...] = _TABLE_WIDTHS
        self.table_labels: tuple[str, ...] = _TABLE_LABELS

    def add(self, command: bytes) -> None:
        self.pages[-1].append(command)

    def text(self, text: str, x: int, y: int, size: int, *, bold: bool = False) -> None:
        try:
            encoded = text.encode("cp1252")
        except UnicodeEncodeError:
            self.replaced_characters = True
            encoded = text.encode("cp1252", errors="replace")
        self.add(_text(encoded, x, y, size, bold=bold))

    def reserve(self, height: int) -> bool:
        if self.y - height >= _BOTTOM:
            return False
        self.pages.append([])
        self.y = 744
        return True

    def rule(self) -> None:
        self.add(f"0.82 G 0.5 w {_LEFT} {self.y} m {_RIGHT} {self.y} l S\n".encode("ascii"))
        self.y -= 8

    def paragraph(self, text: str, *, size: int = 10, bold: bool = False) -> None:
        for line in _wrap(text, _RIGHT - _LEFT, size):
            self.reserve(size + 4)
            self.text(line, _LEFT, self.y, size, bold=bold)
            self.y -= size + 4

    def heading(self, text: str, *, space_after: int = 18) -> None:
        self.reserve(30 + space_after)
        self.y -= 8
        # Burgundy section rule and heading, matching the application's accent colour.
        self.add(f"{_ACCENT} RG 1 w {_LEFT} {self.y} m {_RIGHT} {self.y} l S\n".encode("ascii"))
        self.y -= 8
        self.add(f"{_ACCENT} rg\n".encode("ascii"))
        self.paragraph(text, size=11, bold=True)
        self.add(b"0 g\n")

    def coverage(self, months: Sequence[MonthCoverage]) -> None:
        for offset in range(0, len(months), 8):
            self.reserve(36)
            for index, month in enumerate(months[offset : offset + 8]):
                x = _LEFT + index * 66
                available = month.state == "records_available"
                paint = "B" if available else "S"
                rect = f"{x} {self.y - 24} 62 32 re"
                self.add(f"q 0.9 g 0.62 G 0.5 w {rect} {paint} Q\n".encode("ascii"))
                label = f"{month.label}{'*' if month.partial else ''}"
                self.text(label, x + 4, self.y - 3, 8, bold=True)
                state = f"{month.records} recorded" if available else "no records"
                self.text(state, x + 4, self.y - 15, 8)
            self.y -= 36

    def _table_line(self, columns: Sequence[str], *, bold: bool = False) -> None:
        x = _LEFT
        for width, text in zip(self.table_widths, columns, strict=True):
            if text:
                self.text(text, x, self.y, 8, bold=bold)
            x += width
        self.y -= 11

    def table_header(self) -> None:
        # Slate-tinted header row.
        fill = f"q 0.925 0.937 0.945 rg {_LEFT} {self.y - 4} {_RIGHT - _LEFT} 14 re f Q\n"
        self.add(fill.encode("ascii"))
        self._table_line(self.table_labels, bold=True)
        self.rule()

    def table_row(self, columns: Sequence[str]) -> None:
        lines = tuple(
            zip_longest(
                *(
                    _wrap(text, width - 5, 8)
                    for text, width in zip(columns, self.table_widths, strict=True)
                ),
                fillvalue="",
            )
        )
        height = len(lines) * 11 + 8
        if self.reserve(height if height <= 744 - _BOTTOM - 19 else 50):
            self.table_header()
        for line in lines:
            if self.reserve(19):
                self.table_header()
            self._table_line(line)
        self.rule()


def _counts(counts: Mapping[str, int]) -> str:
    return ", ".join(f"{label} ({count})" for label, count in sorted(counts.items())) or "None"


def _span(first: date | None, last: date | None) -> str:
    return f"{first} – {last}" if first is not None and last is not None else "No approved records"


def _write_pdf(
    pages: Sequence[Sequence[bytes]], identifier: str, *, title: str = "occupational history"
) -> bytes:
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"",  # Page tree, populated after the page numbers are known.
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
    ]
    kids = []
    for index, page in enumerate(pages, start=1):
        page_id = len(objects) + 1
        kids.append(f"{page_id} 0 R")
        objects.append(
            (
                "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                "/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> "
                f"/Contents {page_id + 1} 0 R >>"
            ).encode("ascii")
        )
        footer = (
            f"BlastBridge {title} · Fictional demonstration data · {identifier} · "
            f"Page {index} of {len(pages)}"
        )
        footer_rule = b"0.82 G 0.5 w 42 49 m 570 49 l S\n"
        stream = (
            _PAGE_BAND
            + b"".join(page)
            + footer_rule
            + _text(footer.encode("cp1252", "replace"), _LEFT, 34, 9)
        )
        header = f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
        objects.append(header + stream + b"endstream")
    objects[1] = f"<< /Type /Pages /Count {len(kids)} /Kids [{' '.join(kids)}] >>".encode("ascii")

    pdf = BytesIO()
    pdf.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(pdf.tell())
        pdf.write(f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n")
    xref = pdf.tell()
    size = len(objects) + 1
    pdf.write(f"xref\n0 {size}\n0000000000 65535 f \n".encode("ascii"))
    for offset in offsets:
        pdf.write(f"{offset:010d} 00000 n \n".encode("ascii"))
    file_id = "426c6173744272696467652d4f482d31"
    pdf.write(
        (
            f"trailer\n<< /Size {size} /Root 1 0 R /ID [<{file_id}> <{file_id}>] >>\n"
            f"startxref\n{xref}\n%%EOF\n"
        ).encode("ascii")
    )
    return pdf.getvalue()


def render_history_pdf(h: OccupationalHistory) -> bytes:
    """Lay out the same occupational history object used by the JSON export."""
    layout = _Layout()
    person, period, summary = h.person, h.period, h.summary
    layout.paragraph("Occupational History Report", size=21, bold=True)
    layout.paragraph(f"{person.display_name} ({person.person_id})", size=14, bold=True)
    layout.paragraph(f"{person.unit} · {person.section}")
    layout.paragraph(f"Report generated: {h.generated_on}")
    layout.paragraph(f"Records through: {period.end} (analysis date)")
    layout.paragraph(f"Reporting period: {period.start} to {period.end} ({period.months} months)")
    layout.paragraph(f"Schema: {h.schema_id} v{h.schema_version}")

    span = _span(summary.all_recorded_first_date, summary.all_recorded_last_date)
    if h.filters is not None and h.filters.active:
        layout.paragraph(f"Filters: {' · '.join(h.filters.labels())}")
        layout.paragraph(f"Matching approved records in period: {span}", bold=True)
    else:
        layout.paragraph(f"All approved records through {period.end}: {span}", bold=True)
    layout.paragraph("not service coverage", size=9)
    layout.heading("RECORDED ACTIVITY IN THE REPORTING PERIOD")
    layout.paragraph(
        f"Approved events: {summary.approved_events} · "
        f"Distinct event days: {summary.distinct_event_days}"
    )
    layout.paragraph(f"Weapon systems: {_counts(summary.weapon_systems)}")
    layout.paragraph(f"Roles: {_counts(summary.roles)}")
    layout.paragraph(
        f"Activity-count records: {summary.known_count_records} Known · "
        f"{summary.unknown_count_records} Unknown"
    )
    if summary.known_launches_total is None:
        layout.paragraph("Known launches: Not available")
    else:
        layout.paragraph(f"Known launches: {summary.known_launches_total} (excludes Unknown)")
    layout.paragraph(f"Sources: {_counts(summary.sources)}")

    layout.heading("MONTHLY COVERAGE", space_after=36)
    layout.coverage(h.months)
    layout.paragraph("Filled: records available. Outlined: no records available. * Partial month.")
    layout.paragraph("Absence of records is not absence of training.")

    layout.heading("APPROVED RECORDS", space_after=50)
    if h.records:
        layout.table_header()
        for record in h.records:
            layout.table_row(
                (
                    record.event_date.isoformat(),
                    record.weapon_name,
                    record.participation_role.value.replace("_", " ").capitalize(),
                    record.crew_name,
                    str(record.physical_event_count) if record.count_known else "Unknown",
                    record.provenance,
                    ", ".join(record.evidence_refs),
                )
            )
    else:
        layout.paragraph("No approved records available in this reporting period.")

    layout.heading("Important missing information")
    if not h.missing_information:
        layout.paragraph("No missing information flagged.")
    for item in h.missing_information:
        refs = f" [{', '.join(item.event_ids)}]" if item.event_ids else ""
        layout.paragraph(item.text + refs)

    layout.heading("Limitations")
    for limitation in h.limitations:
        layout.paragraph(limitation)
    if layout.replaced_characters:
        layout.paragraph(
            "Some characters could not be shown in this PDF; the JSON export contains "
            "the original text.",
            size=8,
        )
    layout.y -= 6
    layout.paragraph(
        "Generated from the same report object as the JSON export "
        f"(schema {h.schema_id} v{h.schema_version}).",
        size=9,
    )
    return _write_pdf(layout.pages, person.person_id)


def render_unit_report_pdf(report: UnitDocumentationReport) -> bytes:
    """Render the same documentation report used by the unit JSON export."""
    layout = _Layout()
    period, metrics = report.period, report.metrics
    layout.paragraph("Unit Documentation Quality Report", size=21, bold=True)
    layout.paragraph(f"{report.unit} · {report.scope_label}", size=13, bold=True)
    layout.paragraph(f"Reporting period: {period.start} to {period.end} ({period.months} months)")
    layout.paragraph(f"Report generated: {report.generated_on}")
    layout.paragraph(f"Records through: {report.analysis_date} (analysis date)")
    layout.paragraph(f"Schema: {report.schema_id} v{report.schema_version}")

    layout.heading("DOCUMENTATION METRICS")
    for label, count in (
        ("Personnel in scope", metrics.personnel),
        ("Approved events", metrics.approved_events),
        ("Distinct event days", metrics.distinct_event_days),
        ("Insufficient history", metrics.insufficient_history),
        ("Records with Unknown counts", metrics.unknown_count_records),
        ("Currently pending drafts (any date)", metrics.pending_drafts),
        ("Possible shared events", metrics.possible_shared_events),
    ):
        layout.paragraph(f"{label}: {count}")

    layout.heading("MONTHLY ACTIVITY", space_after=50)
    layout.table_widths = (80, 70, 70, 88, 92, 128)
    layout.table_labels = (
        "Month",
        "Events",
        "Event days",
        "Participations",
        "Unknown events",
        "Coverage",
    )
    layout.table_header()
    for month in report.activity:
        layout.table_row(
            (
                f"{month.label}{' *' if month.partial else ''}",
                str(month.approved_events),
                str(month.event_days),
                str(month.participations),
                str(month.unknown_count_events),
                "Records available" if month.approved_events else "No records available",
            )
        )
    if any(month.partial for month in report.activity):
        layout.paragraph("* Partial reporting month.", size=9)

    layout.heading("FINDINGS")
    for finding in report.findings:
        layout.reserve(28)
        layout.paragraph(f"{finding.title}: {finding.count}", bold=True)
        layout.paragraph(finding.detail)
        if finding.event_ids:
            layout.paragraph(f"Record IDs: {', '.join(finding.event_ids)}", size=9)
        if finding.person_ids:
            layout.paragraph(f"Personnel IDs: {', '.join(finding.person_ids)}", size=9)

    layout.heading("APPROVED CORRECTIONS")
    if not report.corrections:
        layout.paragraph("No approved corrections in scope.")
    for correction in report.corrections:
        layout.paragraph(f"{correction.correction_id} corrects {correction.original_id}", bold=True)
        layout.paragraph(f"Supplement: {correction.supplement_id}")
        if correction.external_ref is not None:
            ref = correction.external_ref
            rows = ", ".join(str(row) for row in ref.rows)
            layout.paragraph(
                f"{ref.source_system} · {ref.external_record_id} · {ref.file_name} · rows {rows}"
            )
        for change in correction.changes:
            layout.paragraph(f"{change.label}: {change.before_text} to {change.after_text}")

    layout.heading("PERSONNEL DOCUMENTATION", space_after=50)
    layout.table_widths = (128, 64, 58, 65, 65, 54, 94)
    layout.table_labels = (
        "Name / ID",
        "Section",
        "Role",
        "Events / days",
        "Last record",
        "Unknown",
        "Insufficient history",
    )
    layout.table_header()
    for person in report.personnel:
        layout.table_row(
            (
                f"{person.name} {person.person_id}",
                person.section.removesuffix(" Section"),
                person.role,
                f"{person.approved_events} / {person.distinct_event_days}",
                person.last_record_date.isoformat() if person.last_record_date else "No record",
                str(person.unknown_count_records),
                "Yes" if person.insufficient_history else "No",
            )
        )

    layout.heading("LIMITATIONS")
    for limitation in report.limitations:
        layout.paragraph(limitation)
    if layout.replaced_characters:
        layout.paragraph(
            "Some characters could not be shown in this PDF; the JSON export contains "
            "the original text.",
            size=8,
        )
    return _write_pdf(layout.pages, report.scope_label, title="unit documentation")
