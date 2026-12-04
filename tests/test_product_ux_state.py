"""Navigation, badge and attention presentation follow deterministic application state."""

import importlib
from contextlib import nullcontext
from datetime import date
from pathlib import Path

import pytest

from blastbridge.models.training_tempo import TrainingContext
from blastbridge.product import store
from blastbridge.product.agent import IntakeResult, ProviderError, ScriptedProvider
from blastbridge.product.analyst import AnalystRun
from blastbridge.product.analyst_tools import SymptomProposal, ToolTrace
from blastbridge.product.evidence import Signal
from blastbridge.product.external_import import HEADER, ImportFinding
from blastbridge.product.followup import FollowUpState
from blastbridge.product.image_intake import load_image_replay
from blastbridge.product.models import EventStatus, ExternalRef, IntakeSource, TrainingEvent
from blastbridge.product.occupational_history import MonthCoverage
from blastbridge.product.patterns import PatternStatus
from blastbridge.product.readiness import ReadinessStatus
from blastbridge.product.seed import DEMO_EVENTS, DEMO_PEOPLE
from blastbridge.product.symptoms import DangerSign, Symptom
from blastbridge.product.unit_overview import Finding, PersonnelRow, UnitMetrics


@pytest.fixture
def ui(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "app"))
    return importlib.import_module("ui")


def test_navigation_sections_cover_visible_and_nested_pages(ui):
    expected = {
        "dashboard": "dashboard",
        "unit": "unit",
        "new": "dashboard",
        "history": "history",
        "person": "history",
        "occupational": "history",
        "followup": "history",
        "inbox": "inbox",
        "review": "inbox",
        "resolve": "inbox",
        "import": "inbox",
    }
    assert {page: ui.navigation_section(page) for page in expected} == expected
    assert ui.navigation_section("unknown") is None


def test_record_missing_information_and_import_provenance(ui):
    draft = dict(DEMO_EVENTS)["EVT-DEMO-03"].model_copy(update={"location_unit": None})
    assert ui.missing_training_information(draft) == (
        "Launcher 3 activity count: Unknown",
        "Location: Unknown",
    )
    ref = ExternalRef(
        source_system="Range Control",
        external_record_id="R-17",
        file_name="sample.csv",
        file_sha256="0" * 64,
        rows=(2, 3),
    )
    assert ui.import_reference_text(ref) == "Range Control · R-17 · sample.csv · rows 2, 3"
    supplement = TrainingEvent(
        event_id="EVT-SUPPLEMENT",
        status=EventStatus.APPROVED,
        intake_source=IntakeSource.IMPORT,
        external_ref=ref,
        revision=1,
        draft=draft,
    )
    assert ui.training_provenance(supplement) == (
        "Organizational record — imported (Range Control R-17), human approved"
    )
    correction = supplement.model_copy(
        update={
            "amends": "EVT-ORIGINAL",
            "external_ref": None,
            "reconstructed_from": ("EVT-ORIGINAL", "EVT-SUPPLEMENT"),
            "intake_source": IntakeSource.MANUAL,
        }
    )
    assert ui.training_provenance(correction, supplement) == (
        "Correction — human approved · from EVT-ORIGINAL + Range Control R-17"
    )
    retired = correction.model_copy(
        update={"status": EventStatus.SUPERSEDED, "superseded_by": "EVT-LATEST"}
    )
    assert ui.training_provenance(retired, supplement).endswith(" · superseded by EVT-LATEST")


def test_review_display_labels_and_offending_import_value(ui):
    assert ui.captured_timestamp("2026-12-04T01:05:00+00:00") == "04 Dec 2026 01:05 UTC"
    assert ui.human_label(TrainingContext.CTC_LARGE_SCALE_EXERCISE) == "CTC / large-scale exercise"
    row = [""] * len(HEADER)
    row[HEADER.index("participant")] = "Jordan Pyke"
    data = (",".join(HEADER) + "\n" + ",".join(row) + "\n").encode()
    finding = ImportFinding(
        code="unresolved_participant", field="participant", row=2, message="Use an exact name."
    )
    assert ui.import_finding_text(finding, ui.import_row_values(data)) == (
        'Row 2 · participant "Jordan Pyke" — no unique roster match'
    )


def test_untrusted_import_label_is_literal_markdown(ui):
    escaped = ui.markdown_text("[x](http://e)")
    assert escaped == r"\[x\](http\://e)"


def test_navigation_displays_unit_between_home_and_people(ui, monkeypatch):
    displayed = []
    headings = []
    monkeypatch.setattr(ui.st, "container", lambda **_: nullcontext())
    monkeypatch.setattr(ui.st, "markdown", lambda text, **_: headings.append(text))
    monkeypatch.setattr(ui.st, "page_link", lambda page, *, label: displayed.append((page, label)))
    pages = {key: key for key in ("dashboard", "unit", "history", "inbox")}
    ui.navigation(pages, "unit", 2, date(2026, 10, 19))
    assert displayed == [
        ("dashboard", "Home"),
        ("unit", "Unit"),
        ("history", "People"),
        ("inbox", "Review"),
    ]
    assert any('class="bb-nav-count"' in text and ">2</span>" in text for text in headings)
    assert any("BlastBridge" in text for text in headings)
    disclosure = "Fictional demonstration data · Analysis date 19 Oct 2026"
    assert any(disclosure in text for text in headings)


def test_unit_metric_and_finding_labels(ui):
    metrics = UnitMetrics(
        personnel=9,
        approved_events=5,
        distinct_event_days=3,
        elevated_pattern=1,
        insufficient_history=2,
        unknown_count_records=4,
        pending_drafts=6,
        possible_shared_events=2,
    )
    metric_tiles = ui.unit_metric_tiles(metrics)
    tiles = {key: (title, count, detail) for key, title, count, detail in metric_tiles}
    assert tiles["activity"] == ("Approved events", "5", "3 distinct event days")
    assert tiles["priority"][2] == "Occupational pattern only — not medical"
    assert tiles["unknown_activity_count"][0] == "Unknown counts"
    assert tiles["pending_drafts"][2] == "6 drafts · 2 possible shared events"
    assert "&lt;crew&gt;" in ui.summary_tile_html("Crew", "<crew>", "Recorded")
    singular = metrics.model_copy(
        update={"distinct_event_days": 1, "pending_drafts": 1, "possible_shared_events": 1}
    )
    qualifiers = {key: detail for key, _, _, detail in ui.unit_metric_tiles(singular)}
    assert qualifiers["activity"] == "1 distinct event day"
    assert qualifiers["pending_drafts"] == "1 draft · 1 possible shared event"
    finding = Finding(code="pending_drafts", title="Pending drafts", count=0, detail="Review")
    assert '<span class="bb-unit-finding-count empty">None found</span>' in (
        ui.unit_finding_summary_html(finding)
    )
    with_matches = finding.model_copy(update={"count": 3})
    html = ui.unit_finding_summary_html(with_matches)
    assert '<span class="bb-unit-finding-count">3</span>' in html
    assert '<div class="bb-unit-finding-detail">Review</div>' in html


def test_unit_personnel_filters_keep_pattern_and_follow_up_separate(ui):
    row = PersonnelRow(
        person_id="FIC-001",
        name="Avery Kestrel",
        callsign="KESTREL",
        section="1st Section",
        home_position="Launcher chief",
        approved_events=6,
        distinct_event_days=4,
        last_record_date=date(2026, 10, 19),
        unknown_count_records=0,
        pattern_status=PatternStatus.ATYPICAL_ELEVATED_ACTIVITY,
        followup_state=None,
        readiness=ReadinessStatus.REVIEW_PRIORITY,
    )
    assert ui.unit_person_matches(row, " kestrel ", "priority")
    assert not ui.unit_person_matches(row, "2nd Section", "all")
    assert not ui.unit_person_matches(row, "", "followup")
    assert not ui.unit_person_matches(row, "", "unknown")
    followup_row = row.model_copy(
        update={
            "pattern_status": PatternStatus.PATTERN_NOT_AVAILABLE,
            "followup_state": FollowUpState.URGENT_EVALUATION_RECOMMENDED,
            "unknown_count_records": 1,
        }
    )
    assert not ui.unit_person_matches(followup_row, "", "priority")
    assert ui.unit_person_matches(followup_row, "", "followup")
    assert ui.unit_person_matches(followup_row, "", "insufficient")
    assert ui.unit_person_matches(followup_row, "", "unknown")
    elevated = ui.unit_person_cells_html(row)
    assert "Atypical elevated cadence" in elevated
    assert 'class="bb-unit-num">6 / 4' in elevated
    insufficient = ui.unit_person_cells_html(followup_row)
    assert "Insufficient history" in insufficient
    assert 'class="bb-unit-pill urgent" title="Urgent medical evaluation recommended">Urgent' in (
        insufficient
    )
    no_signal = row.model_copy(
        update={
            "name": "Avery <Kestrel>",
            "pattern_status": PatternStatus.TYPICAL_RECORDED_PATTERN,
            "followup_state": FollowUpState.NO_FOLLOWUP_RULE_TRIGGERED,
        }
    )
    typical = ui.unit_person_cells_html(no_signal)
    assert "Avery &lt;Kestrel&gt;" in typical
    assert 'title="Typical recorded pattern">Typical' in typical
    assert 'title="No rule-based follow-up signal">—' in typical


def test_coverage_formats_human_month_labels_and_keeps_json_keys(ui):
    month = MonthCoverage(
        month="2025-11",
        start=date(2025, 11, 1),
        end=date(2025, 11, 20),
        partial=True,
        records=0,
        event_days=0,
        state="no_records_available",
    )
    recorded = month.model_copy(
        update={
            "month": "2025-10",
            "start": date(2025, 10, 1),
            "end": date(2025, 10, 31),
            "partial": False,
            "records": 1,
            "event_days": 1,
            "state": "records_available",
        }
    )
    html = ui.occupational_months_html((recorded, month))
    assert "Nov 2025" in html
    assert "Partial month" in html
    assert "Records available" in html
    assert "No records available" in html
    assert '<strong class="bb-history-month-count">1 record</strong>' in html
    assert month.model_dump(mode="json")["month"] == "2025-11"


def test_agent_trace_rows_use_names_plain_validation_and_escaped_text(ui):
    step = ToolTrace(
        "get_person_record",
        {"person_id": "FIC-002"},
        "Read <record>",
        True,
        evidence_refs=("record:1", "record:2"),
    )
    row = ui.trace_row(step, 1, {"FIC-002": "Jordan Pike"})
    assert "Jordan Pike" in row and "FIC-002" not in row
    assert "2 evidence" in row and "✓ ok" in row
    assert "Read &lt;record&gt;" in row and "<record>" not in row
    for code, wording in (
        ("MEDICAL_CONTENT", "medical wording withheld"),
        ("UNKNOWN_REF", "unknown evidence reference"),
    ):
        validation = ToolTrace("validation", {}, f"{code}:sections.0", False, "validation")
        assert f"{wording}: sections.0" in ui.trace_row(validation, 2, {})


def test_agent_trace_verdict_distinguishes_grounding_and_withheld_wording(ui):
    run = AnalystRun(date(2026, 10, 19), "replay", grounded=True)
    assert ui.trace_verdict(run) == "Grounded ✓ — every section cites evidence returned by a tool"
    run.fallback = True
    assert ui.trace_verdict(run) == "Grounded ✓ — model wording withheld; deterministic text shown"
    run.fallback = False
    run.grounded = False
    run.error = "Unknown evidence reference"
    assert ui.trace_verdict(run) == "Not grounded — Unknown evidence reference"


def test_review_badge_counts_only_pending_training_drafts(tmp_path, ui):
    conn = store.connect(tmp_path / "badge.sqlite")
    try:
        store.init_db(conn)
        store.seed_people(conn, DEMO_PEOPLE)
        pending = store.list_events(conn, EventStatus.DRAFT, limit=-1)
        assert ui.review_badge(len(pending)) == "Review"
        event_ids = [store.save_draft(conn, DEMO_EVENTS[0][1]) for _ in range(3)]
        pending = store.list_events(conn, EventStatus.DRAFT, limit=-1)
        assert ui.review_badge(len(pending)) == "Review 3"
        assert store.approve_event(conn, event_ids[0], 1)
        store.reject_event(conn, event_ids[1], 1)
        assert len(store.list_events(conn, EventStatus.APPROVED, limit=-1)) == 1
        assert len(store.list_events(conn, EventStatus.REJECTED, limit=-1)) == 1
        pending = store.list_events(conn, EventStatus.DRAFT, limit=-1)
        assert ui.review_badge(len(pending)) == "Review 1"
        assert store.approve_event(conn, event_ids[2], 1, acknowledged_duplicates=(event_ids[0],))
        pending = store.list_events(conn, EventStatus.DRAFT, limit=-1)
        assert ui.review_badge(len(pending)) == "Review"
    finally:
        conn.close()


def test_attention_tones_come_only_from_deterministic_readiness_status(ui):
    assert ui.attention_tone(ReadinessStatus.URGENT_EVALUATION) == "urgent"
    assert ui.attention_tone(ReadinessStatus.MEDICAL_FOLLOWUP_RECOMMENDED) == "followup"
    assert ui.attention_tone(ReadinessStatus.REVIEW_PRIORITY) == "review"
    assert ui.attention_tone(ReadinessStatus.ROUTINE_MONITORING) == "routine"


def test_ai_symptom_prefill_never_checks_danger_signs(ui):
    proposal = SymptomProposal(
        person_id="FIC-002",
        report_date=date(2026, 10, 19),
        symptoms=(Symptom.HEADACHES,),
        danger_signs=tuple(DangerSign),
    )
    values, labels = ui.symptom_prefill(proposal)
    assert values["sym_w_date"] == proposal.report_date
    assert values["sym_w_s_headaches"] is True
    assert "Report date" in labels and "Symptoms" in labels
    assert not any(key.startswith("sym_w_d_") for key in values)
    assert "Danger signs" not in labels
    assert proposal.danger_signs == tuple(DangerSign)


def test_intake_results_are_selected_only_for_their_tagged_entry_mode(ui):
    result = IntakeResult(narrative="A fictional record", mode="replay")
    assert ui.intake_result_for_mode(result, "image", "image") is result
    assert ui.intake_result_for_mode(result, "text", "text") is result
    assert ui.intake_result_for_mode(result, "image", "text") is None
    assert ui.intake_result_for_mode(result, "text", "image") is None
    assert ui.intake_result_for_mode(result, None, "text") is None
    assert ui.intake_result_for_mode(None, "image", "image") is None


def test_fresh_analysis_uses_demo_anchor_and_preserves_presenter_date(ui):
    assert ui.analysis_date() == date(2026, 10, 19)
    assert ui.analysis_date(date(2026, 10, 21)) == date(2026, 10, 21)


def test_presentation_mode_forces_suggested_replay_even_with_live_key(ui, monkeypatch):
    from blastbridge.product import anthropic_provider

    monkeypatch.setenv("ANTHROPIC_API_KEY", "fictional-test-key")
    monkeypatch.setenv("BLASTBRIDGE_DEMO_MODE", "replay")
    monkeypatch.setattr(anthropic_provider, "live_available", lambda: True)
    assert ui.use_suggested_replay(True, anthropic_provider.live_available())
    assert not ui.use_suggested_replay(False, anthropic_provider.live_available())
    monkeypatch.delenv("BLASTBRIDGE_DEMO_MODE")
    assert not ui.use_suggested_replay(True, anthropic_provider.live_available())


def test_suggested_live_failure_chooses_recorded_response(ui):
    provider = ScriptedProvider([])
    recorded = AnalystRun(date(2026, 10, 19), "replay", grounded=True)
    calls = []

    def live():
        provider.complete(system="", messages=[], tools=[], output_schema=None, allow_tools=False)
        raise AssertionError("The scripted provider must fail")

    def replay():
        calls.append("replay")
        return recorded

    result, fallback = ui.with_demo_fallback(live, replay)
    assert result is recorded and fallback
    assert calls == ["replay"]
    ungrounded = AnalystRun(date(2026, 10, 19), "live", grounded=False)
    assert ui.with_demo_fallback(lambda: ungrounded, replay) == (ungrounded, False)
    grounded = AnalystRun(date(2026, 10, 19), "live", grounded=True)
    assert ui.with_demo_fallback(lambda: grounded, replay) == (grounded, False)
    assert calls == ["replay"]
    failed = AnalystRun(date(2026, 10, 19), "live", provider_error=True)
    assert ui.with_demo_fallback(lambda: failed, replay) == (recorded, True)


def test_evidence_display_uses_human_names_and_labels(ui):
    names = {"FIC-001": "Avery Kestrel", "FIC-002": "Jordan Pike"}
    people = ui.signal_display(Signal("participant_overlap", tuple(names)), names)
    context = ui.signal_display(
        Signal("same_context", ("weapon_firing", "routine_home_station")), names
    )
    assert people == "Shared participants: Avery Kestrel, Jordan Pike"
    assert context == "Same activity and context: Weapon firing · Routine home station"
    weapon = ui.evidence_display("weapon_system_id", "m142-himars", {"m142-himars": "M142 HIMARS"})
    assert weapon == "M142 HIMARS"
    assert ui.source_label(0, date(2026, 10, 17)) == "Range record A · 17 Oct 2026"
    role = ui.evidence_display("member:FIC-001", ("Launcher 1", "chief"), {})
    assert role == "Launcher 1 · Launcher chief"
    text = " ".join((people, context, weapon, role, ui.source_label(1, date(2026, 10, 17))))
    for internal in ("FIC-", "EVT-", "weapon_firing", "routine_home_station", "m142-himars"):
        assert internal not in text


def test_presentation_mode_chooses_digest_matched_board_replay_with_live_available(ui, monkeypatch):
    path = Path(__file__).resolve().parents[1] / "examples/fictional/intake/demo_range_board.jpg"
    data = path.read_bytes()
    load_image_replay(data)
    monkeypatch.setenv("BLASTBRIDGE_DEMO_MODE", "replay")
    recorded = IntakeResult(narrative="Fictional board", mode="replay")

    def live():
        raise AssertionError("Presentation mode must not call live AI for the demo board")

    result, fallback = ui.image_with_demo_fallback(live, lambda: recorded, live_available=True)
    assert result is recorded and not fallback


def test_demo_board_live_failure_uses_replay_and_sets_fallback_flag(ui, monkeypatch):
    path = Path(__file__).resolve().parents[1] / "examples/fictional/intake/demo_range_board.jpg"
    data = path.read_bytes()
    load_image_replay(data)
    monkeypatch.delenv("BLASTBRIDGE_DEMO_MODE", raising=False)
    provider = ScriptedProvider([])
    recorded = IntakeResult(narrative="Fictional board", mode="replay")

    def live():
        provider.complete(system="", messages=[], tools=[], output_schema=None, allow_tools=False)
        raise AssertionError("The scripted provider must fail")

    result, fallback = ui.image_with_demo_fallback(live, lambda: recorded, live_available=True)
    assert result is recorded and fallback
    failed = IntakeResult(
        narrative="", mode="live", error="Provider unavailable", provider_error=True
    )
    assert ui.image_with_demo_fallback(lambda: failed, lambda: recorded, live_available=True) == (
        recorded,
        True,
    )


def test_non_demo_image_never_uses_replay_even_in_presentation_mode(ui, monkeypatch):
    with pytest.raises(ValueError, match="Use manual entry"):
        load_image_replay(b"not the demo board")
    monkeypatch.setenv("BLASTBRIDGE_DEMO_MODE", "replay")

    def live():
        raise ProviderError("Live provider unavailable")

    with pytest.raises(ProviderError, match="Live provider unavailable"):
        ui.image_with_demo_fallback(live, None, live_available=True)
    failed = IntakeResult(narrative="", mode="live", error="Provider unavailable")
    assert ui.image_with_demo_fallback(lambda: failed, None, live_available=True) == (failed, False)


@pytest.mark.parametrize("error", [ValueError("content error"), AssertionError("bug")])
def test_fallback_does_not_hide_non_provider_exceptions(ui, monkeypatch, error):
    monkeypatch.delenv("BLASTBRIDGE_DEMO_MODE", raising=False)

    def live():
        raise error

    def replay():
        raise AssertionError("Replay must not be called")

    with pytest.raises(type(error), match=str(error)):
        ui.with_demo_fallback(live, replay)
    with pytest.raises(type(error), match=str(error)):
        ui.image_with_demo_fallback(live, replay, live_available=True)


@pytest.mark.parametrize("name,index", [("log_event", 0), ("log_event", 1), ("attention", 1)])
def test_multistep_requests_never_fall_back(ui, name, index):
    def live():
        raise ProviderError("Provider unavailable")

    with pytest.raises(ProviderError):
        ui.with_demo_fallback(live, live, replay_name=name, replay_index=index)


def test_image_content_error_is_not_replaced_by_replay(ui, monkeypatch):
    monkeypatch.delenv("BLASTBRIDGE_DEMO_MODE", raising=False)
    failed = IntakeResult(narrative="", mode="live", error="The record isn't clear enough")
    recorded = IntakeResult(narrative="Fictional board", mode="replay")
    assert ui.image_with_demo_fallback(lambda: failed, lambda: recorded, live_available=True) == (
        failed,
        False,
    )


def test_resolution_progress_never_runs_ahead_of_stored_state(ui):
    states = dict(ui.resolution_progress(gap=True, evidence=True, in_review=False, approved=False))
    assert states["Supplemental evidence"] == "done"
    assert states["Proposed correction"] == "current"
    assert states["Human review"] == states["Approved"] == "todo"
    states = dict(ui.resolution_progress(gap=True, evidence=True, in_review=True, approved=False))
    assert states["Proposed correction"] == "done"
    assert states["Human review"] == "current"
    assert states["Approved"] == "todo"
    assert set(
        dict(
            ui.resolution_progress(gap=True, evidence=True, in_review=True, approved=True)
        ).values()
    ) == {"done"}
    html = ui.progress_strip_html(
        ui.resolution_progress(gap=True, evidence=False, in_review=False, approved=False)
    )
    assert "Current step" in html and "Not started" in html
