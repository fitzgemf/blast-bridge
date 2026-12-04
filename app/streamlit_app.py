"""BlastBridge recorder demo. FICTIONAL data only. Run: streamlit run app/streamlit_app.py"""

import os
import sqlite3
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import replace
from datetime import date, datetime
from enum import StrEnum
from hashlib import sha256
from html import escape
from pathlib import Path
from typing import Any, Literal, NoReturn
from uuid import uuid4

import altair as alt
import streamlit as st
import ui
from pydantic import ValidationError

from blastbridge.data.catalog import load_weapon_catalog
from blastbridge.models.enums import EventType
from blastbridge.models.training_tempo import TrainingContext
from blastbridge.product import store
from blastbridge.product.agent import (
    GOLDEN_NARRATIVE,
    IntakeResult,
    load_replay,
    run_intake,
)
from blastbridge.product.analyst import (
    ANALYST_DISCLAIMER,
    AgentContext,
    AnalystData,
    AnalystRun,
    Conversation,
    EvidenceSection,
    UIAction,
    activity_lines,
    ask,
    comparison_action,
    evidence_count,
    evidence_fingerprint,
    is_stale,
    load_analyst_replay,
    navigation_action,
    recommendation_action,
    replay_providers,
)
from blastbridge.product.analyst_tools import SymptomProposal
from blastbridge.product.anthropic_provider import AnthropicProvider, live_available
from blastbridge.product.briefing import brief_citations, uncovered_summaries
from blastbridge.product.calendar_view import (
    DEMO_STORY_DATE,
    DayMarks,
    calendar_form_values,
    can_record_on,
    month_weeks,
    organization_marks,
    person_marks,
)
from blastbridge.product.calendar_view import (
    next_action as calendar_next_action,
)
from blastbridge.product.evidence import (
    Comparison,
    EvidenceReconstructionProposal,
    ProposedChange,
    SharedEventCandidate,
    can_create_draft,
    compare_sources,
    correction_block_reason,
    creation_block_reason,
    possible_shared_events,
    prepare_correction,
    proposed_changes,
    resolve,
    to_draft,
)
from blastbridge.product.evidence_graph import evidence_map
from blastbridge.product.external_import import (
    HEADER,
    MAX_BYTES,
    MAX_ROWS,
    SCHEMA,
    SCHEMA_VERSION,
    ImportRecord,
    commit_import,
    parse_import,
)
from blastbridge.product.followup import (
    ABSENCE_NOTE,
    BOUNDARY_NOTE,
    DANGER_SIGN_LABEL,
    EMPTY_FOLLOWUP,
    GOVERNANCE_NOTE,
    NOTE_RULE_CAPTION,
    PRIVACY_NOTE,
    SOURCES,
    SYMPTOM_LIST_LABEL,
    FollowUp,
    FollowUpState,
    evaluate,
)
from blastbridge.product.image_intake import (
    image_sha256,
    load_image_replay,
    prepare_image,
    run_image_intake,
    validate_upload,
)
from blastbridge.product.models import (
    Crew,
    CrewMember,
    CrewPosition,
    EventStatus,
    HistoryEntry,
    IntakeSource,
    Person,
    TrainingEvent,
    TrainingEventDraft,
    provenance_text,
)
from blastbridge.product.occupational_history import (
    HistoryFilters,
    OccupationalHistory,
    build_person_history,
    filter_history,
    history_json,
    record_source_label,
    trailing_period,
)
from blastbridge.product.patterns import (
    CONTEXT_NOTE,
    DIFFERING_HEADING,
    ELEVATION_RULE_TEXT,
    FEATURE_LABELS,
    OBSERVATION_NOTE,
    PATTERN_DISCLAIMER,
    REDUCED_TEXT,
    REFERENCE_LABEL,
    PatternModel,
    PatternStatus,
    assess_pattern,
    fit_pattern_model,
    load_reference,
)
from blastbridge.product.readiness import (
    ATTENTION_PRECEDENCE,
    ReadinessAssessment,
    ReadinessStatus,
    assess_readiness,
)
from blastbridge.product.report_pdf import render_history_pdf, render_unit_report_pdf
from blastbridge.product.review_flow import (
    APPROVED_STATUS,
    DRAFT_STATUS,
    PROPOSAL_STATUS,
    REJECTED_STATUS,
    save_reviewed_event,
)
from blastbridge.product.seed import DEMO_EVENTS, DEMO_PEOPLE, DEMO_SOURCE_DRAFTS, DEMO_SYMPTOMS
from blastbridge.product.symptoms import (
    DangerSign,
    FunctionalImpact,
    Persistence,
    Symptom,
    SymptomReport,
    SymptomReportDraft,
    SymptomSource,
    TemporalRelationship,
)
from blastbridge.product.unit_overview import (
    Finding,
    MonthActivity,
    PersonnelRow,
    UnitOverview,
    build_unit_overview,
    sections,
)
from blastbridge.product.unit_report import build_unit_report, unit_report_json

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = Path(
    os.environ.get("BLASTBRIDGE_DB", ROOT / "data" / "synthetic" / "product-demo.sqlite")
)
POSITIONS = (CrewPosition.CHIEF, CrewPosition.GUNNER, CrewPosition.DRIVER)
DEMO_ARRANGEMENT_NOTE = (
    "Demo history is arranged: EVT-DEMO-B1–B3 (Oct 2025–Mar 2026) were added so "
    "most of the roster has the 365-day history the comparison requires, and EVT-DEMO-C1–C3 "
    "(Oct 2026) were constructed so Reese Calder demonstrates an elevated-cadence comparison. "
    "The model, threshold, reference and rules were not changed for the demo."
)

st.set_page_config(page_title="BlastBridge", layout="wide", initial_sidebar_state="collapsed")
ui.install()


@st.cache_resource
def _initialized(path: str) -> str:
    conn = store.connect(path)
    store.init_db(conn)
    store.seed_people(conn, DEMO_PEOPLE)
    store.seed_demo_events(conn, DEMO_EVENTS)
    store.seed_demo_symptoms(conn, DEMO_SYMPTOMS)
    store.seed_demo_drafts(conn, DEMO_SOURCE_DRAFTS)
    conn.close()
    return path


@st.cache_data
def weapons() -> dict[str, str]:
    catalog = load_weapon_catalog(ROOT / "data" / "reference" / "weapons.json")
    return dict(
        sorted(((w.weapon_system_id, w.canonical_name) for w in catalog), key=lambda x: x[1])
    )


DB_PATH.parent.mkdir(parents=True, exist_ok=True)
_initialized(str(DB_PATH))
CONN = store.connect(DB_PATH)
PEOPLE: dict[str, Person] = {p.person_id: p for p in store.list_people(CONN)}

if st.session_state.pop("reset_demo_view", False):
    st.session_state["analysis_as_of"] = DEMO_STORY_DATE
    for calendar_key in ("org", "person"):
        st.session_state[f"{calendar_key}_month"] = DEMO_STORY_DATE.replace(day=1)
        st.session_state[f"{calendar_key}_day"] = DEMO_STORY_DATE
        st.session_state[f"{calendar_key}_day_picked"] = False
    for session_key in list(st.session_state):
        if session_key.startswith(
            (
                "ask_conversation_",
                "ask_run_",
                "ask_replay_",
                "ask_notice_",
                "ask_demo_date_",
                "ask_live_fallback_",
            )
        ):
            del st.session_state[session_key]
    st.session_state.pop("ask_ledger", None)
    st.session_state.pop("saved_proposals", None)
    for session_key in (
        "event_decision",
        "event_proposal",
        "event_proposal_metadata",
        "event_proposal_image",
    ):
        st.session_state.pop(session_key, None)
# Keep the analysis date when its Home-only widget is absent on another page.
st.session_state["analysis_as_of"] = ui.analysis_date(st.session_state.get("analysis_as_of"))
ANALYSIS_AS_OF = st.session_state["analysis_as_of"]


@st.cache_resource
def pattern_model() -> PatternModel | None:
    try:
        rows, metadata = load_reference()
    except FileNotFoundError:
        return None
    return fit_pattern_model(rows, metadata)


def readiness_for(person_id: str, as_of: date) -> ReadinessAssessment:
    entries = store.member_history(CONN, person_id)
    reports = store.list_symptom_reports(CONN, person_id)
    model = pattern_model()
    pattern = assess_pattern(model, entries, as_of)
    return assess_readiness(person_id, entries, reports, pattern, as_of)


def all_readiness(as_of: date) -> dict[str, ReadinessAssessment]:
    return {person_id: readiness_for(person_id, as_of) for person_id in PEOPLE}


def readiness_pill(status: ReadinessStatus) -> None:
    style = {
        ReadinessStatus.ROUTINE_MONITORING: "routine",
        ReadinessStatus.REVIEW_PRIORITY: "review",
        ReadinessStatus.MEDICAL_FOLLOWUP_RECOMMENDED: "medical",
        ReadinessStatus.URGENT_EVALUATION: "urgent",
    }[status]
    st.markdown(f'<span class="bb-pill {style}">{status.label}</span>', unsafe_allow_html=True)


def readiness_tone(status: ReadinessStatus) -> str:
    return {
        ReadinessStatus.ROUTINE_MONITORING: "gray",
        ReadinessStatus.REVIEW_PRIORITY: "violet",
        ReadinessStatus.MEDICAL_FOLLOWUP_RECOMMENDED: "orange",
        ReadinessStatus.URGENT_EVALUATION: "red",
    }[status]


def readiness_reason(status: ReadinessStatus) -> str:
    return {
        ReadinessStatus.ROUTINE_MONITORING: "Continue tracking recorded activity and symptoms.",
        ReadinessStatus.REVIEW_PRIORITY: "Exposure pattern changed",
        ReadinessStatus.MEDICAL_FOLLOWUP_RECOMMENDED: (
            "Persistent symptoms affecting daily function"
        ),
        ReadinessStatus.URGENT_EVALUATION: "An urgent danger sign was reported.",
    }[status]


def render_calendar(key: str, marks: dict[date, DayMarks], person: bool) -> date | None:
    today = date.today()
    s = st.session_state
    s.setdefault(f"{key}_month", ANALYSIS_AS_OF.replace(day=1))
    s.setdefault(f"{key}_day", ANALYSIS_AS_OF)
    month = s[f"{key}_month"]
    with st.container(key=f"cal-{key}"):
        with st.container(key=f"month-nav-{key}"):
            title, previous, following = st.columns([6, 1, 1])
            if previous.button("‹", key=f"{key}-previous", width="stretch"):
                s[f"{key}_month"] = date(
                    month.year - (month.month == 1), (month.month - 2) % 12 + 1, 1
                )
                st.rerun()
            title.markdown(
                f'<div class="bb-month">{month:%B}<span class="bb-year">{month:%Y}</span></div>',
                unsafe_allow_html=True,
            )
            if following.button("›", key=f"{key}-next", width="stretch"):
                s[f"{key}_month"] = date(month.year + (month.month == 12), month.month % 12 + 1, 1)
                st.rerun()
        for column, weekday in zip(
            st.columns(7),
            ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"),
            strict=True,
        ):
            column.markdown(f'<div class="bb-weekday">{weekday}</div>', unsafe_allow_html=True)
        for week in month_weeks(month.year, month.month):
            for column, day in zip(st.columns(7), week, strict=True):
                if day is None:
                    column.write("")
                    continue
                enabled = can_record_on(day, today)
                mark = marks.get(day, DayMarks()) if enabled else DayMarks()
                dots = []
                if mark.training:
                    dots.append(":violet[●]")
                if person and mark.symptom:
                    dots.append(":primary[●]")
                if mark.urgent:
                    dots.append(":red[●]")
                text = str(day.day) + "\n" + (" ".join(dots) if dots else "\u00a0")
                today_suffix = "-today" if day == today and day != s[f"{key}_day"] else ""
                with column.container(key=f"day-{key}-{day.isoformat()}{today_suffix}"):
                    if st.button(
                        text,
                        key=f"{key}-{day.isoformat()}",
                        disabled=not enabled,
                        width="stretch",
                        type="primary" if day == s[f"{key}_day"] else "secondary",
                    ):
                        s[f"{key}_day"] = day
                        s[f"{key}_day_picked"] = True
                        st.rerun()
        st.caption(
            "**Key** · :violet[●] occupational record · "
            + (":primary[●] symptom report · " if person else "")
            + ":red[●] urgent danger sign recorded"
        )
        with st.expander("About these dates"):
            st.caption(
                "Records after the analysis date are shown but are not part of the "
                "current assessment."
            )
    return s.get(f"{key}_day")


def label(value: StrEnum) -> str:
    return ui.human_label(value)


def next_action(status: ReadinessStatus) -> str:
    if status is ReadinessStatus.REVIEW_PRIORITY:
        return (
            "Recent HIMARS training cadence is elevated relative to the prototype scenario "
            "reference. Review the record."
        )
    return calendar_next_action(status)


def count_text(n: int | None) -> str:
    return "Unknown" if n is None else str(n)


def comparison_number(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def person_text(person_id: str) -> str:
    p = PEOPLE[person_id]
    return f"{p.display_name} “{p.callsign}” · {p.section}"


def demo_banner() -> None:
    with st.expander("About this demo"):
        st.caption(
            "BlastBridge is a hackathon prototype using synthetic demonstration data. "
            "No real personnel or medical records are used. "
            "BlastBridge records occupational exposure; exposure does not imply injury."
        )


def field(name: str, value: str) -> None:
    ui.field(name, value)


def crew_names(event: TrainingEvent) -> str:
    return ", ".join(PEOPLE[m.person_id].display_name for c in event.draft.crews for m in c.members)


# ---- navigation helpers -------------------------------------------------------------------------


def form_values(
    d: TrainingEventDraft | None = None, on_date: date | None = None
) -> dict[str, object]:
    values = {
        "f_date": d.event_date if d else date.today(),
        "f_type": d.event_type if d else EventType.WEAPON_FIRING,
        "f_context": d.training_context if d else TrainingContext.HOME_STATION,
        "f_weapon": d.weapon_system_id if d else "m142-himars",
        "f_location": (d.location_unit or "") if d else "",
        "f_crews": list(range(len(d.crews))) if d else [0],
        "f_next_crew": len(d.crews) if d else 1,
    }
    if on_date is not None:
        values.update(calendar_form_values(on_date))
    for i in values["f_crews"]:
        crew = d.crews[i] if d else None
        members = {m.position: m.person_id for m in crew.members} if crew else {}
        values.update(
            {
                f"f_c{i}_name": crew.crew_name if crew else f"Launcher {i + 1}",
                f"f_c{i}_known": ("Unknown" if crew.physical_event_count is None else "Known")
                if crew
                else None,
                f"f_c{i}_count": crew.physical_event_count if crew else None,
                **{f"f_c{i}_{pos}": members.get(pos) for pos in POSITIONS},
            }
        )
    return values


def change_crews(remove: int | None = None) -> None:
    s = st.session_state
    # Copy widget values before rerunning: Streamlit cleans up widgets omitted from a run.
    values = {
        key: value
        for key, value in s.items()
        if key.startswith("f_") and not key.endswith("_remove")
    }
    if remove is not None:
        values["f_crews"] = [i for i in s["f_crews"] if i != remove]
    else:
        i = s["f_next_crew"]
        values["f_crews"] = [*s["f_crews"], i]
        values["f_next_crew"] = i + 1
        values.update(
            {
                f"f_c{i}_name": f"Launcher {i + 1}",
                f"f_c{i}_known": None,
                f"f_c{i}_count": None,
                **{f"f_c{i}_{pos}": None for pos in POSITIONS},
            }
        )
    s["form_init"] = values
    st.rerun()


def open_form(
    event: TrainingEvent | None = None,
    on_date: date | None = None,
    mode: str | None = None,
    *,
    supplemental_for: str | None = None,
) -> None:
    st.session_state["manual_supplement_for"] = supplemental_for
    st.session_state.pop("event_decision", None)
    st.session_state.pop("event_proposal", None)
    st.session_state.pop("event_proposal_metadata", None)
    if event is None:
        clear_ai_state()
    st.session_state["form_init"] = form_values(event.draft if event else None, on_date)
    st.session_state["form_init"]["f_mode"] = mode or (
        "Enter manually" if event else "Describe / paste training record"
    )
    st.session_state.pop("calendar_date", None)
    if on_date is not None:
        st.session_state["form_init"]["f_date"] = on_date
        st.session_state["calendar_date"] = on_date
    st.session_state.pop("ai_pending", None)
    st.session_state["editing_event_id"] = event.event_id if event else None
    st.session_state["editing_revision"] = event.revision if event else None
    st.switch_page(PAGES["new"])


def open_review(event_id: str) -> None:
    st.session_state["review_event_id"] = event_id
    st.session_state["last_decided"] = None
    st.session_state["review_shown"] = None
    st.switch_page(PAGES["review"])


def open_resolution(
    original_id: str,
    *,
    origin: Literal["unit", "person", "review", "record"],
    supplement_id: str | None = None,
) -> None:
    st.session_state["resolve_original_id"] = original_id
    st.session_state["resolve_origin"] = origin
    st.session_state["resolve_return_record"] = st.session_state.get(
        "review_event_id"
    ) or st.session_state.get("last_decided")
    st.session_state["resolve_supplement_id"] = supplement_id
    st.switch_page(PAGES["resolve"])


def open_import(*, from_resolution: bool = False) -> None:
    st.session_state["import_from_resolution"] = from_resolution
    st.switch_page(PAGES["import"])


def open_history(person_id: str) -> None:
    st.session_state["history_person_id"] = person_id
    st.session_state["people_person"] = person_id
    st.session_state["person_day"] = ANALYSIS_AS_OF
    st.session_state["person_day_picked"] = False
    st.session_state["person_month"] = ANALYSIS_AS_OF.replace(day=1)
    st.switch_page(PAGES["person"])


def open_occupational_history(
    person_id: str, *, origin: Literal["unit", "person"] = "person"
) -> None:
    st.session_state["occupational_person_id"] = person_id
    st.session_state["occupational_origin"] = origin
    st.switch_page(PAGES["occupational"])


# ---- pages --------------------------------------------------------------------------------------


def short_provenance(source: IntakeSource, status: EventStatus) -> str:
    origin = {
        IntakeSource.MANUAL: "Manually entered",
        IntakeSource.AI_LIVE: "AI-assisted",
        IntakeSource.AI_REPLAY: "Validated demo replay",
        IntakeSource.IMPORT: "Imported external record",
    }[source]
    if status is EventStatus.SUPERSEDED:
        return "Superseded · retained as original evidence"
    if status is EventStatus.REJECTED:
        return "Rejected · not part of personnel history"
    suffix = "human approved" if status is EventStatus.APPROVED else "awaiting human approval"
    return f"{origin} · {suffix}"


def priority_people(assessments: dict[str, ReadinessAssessment]) -> list[ReadinessAssessment]:
    order = ATTENTION_PRECEDENCE
    return sorted(
        (item for item in assessments.values() if item.overall_readiness_status in order),
        key=lambda item: (
            order[item.overall_readiness_status],
            PEOPLE[item.person_id].display_name,
        ),
    )


def analyst_context(person_id: str | None, *, stale: bool = False) -> AgentContext:
    day_key = "person" if person_id else "org"
    return AgentContext(
        analysis_as_of=ANALYSIS_AS_OF,
        reference_date=ANALYSIS_AS_OF,
        selected_person_id=person_id,
        # A day only identifies an event when the user picked it, not the default.
        selected_calendar_date=(
            st.session_state.get(f"{day_key}_day")
            if st.session_state.get(f"{day_key}_day_picked")
            else None
        ),
        page="person" if person_id else "home",
        prior_analysis_stale=stale,
    )


def analyst_data(*, include_catalog: bool) -> AnalystData:
    return AnalystData(
        people=tuple(PEOPLE.values()),
        member_history=lambda person_id: store.member_history(CONN, person_id),
        symptom_reports=lambda person_id: store.list_symptom_reports(CONN, person_id),
        events=lambda: [
            *store.list_events(CONN, EventStatus.DRAFT, limit=-1),
            *store.list_events(CONN, EventStatus.APPROVED, limit=-1),
        ],
        pattern_model=pattern_model(),
        catalog=(
            load_weapon_catalog(ROOT / "data/reference/weapons.json") if include_catalog else ()
        ),
        save_draft=lambda draft, source: store.save_draft(CONN, draft, intake_source=source),
    )


def analyst_suggestions(person_id: str | None) -> list[tuple[str, str]]:
    if person_id is None:
        return [
            ("Log a training event", "log_event"),
            ("Who needs attention?", "attention"),
            ("Find possible duplicate records", "shared_event"),
        ]
    if person_id == "FIC-010":
        return [
            ("Summarize Reese for review", "reese_brief"),
            ("What information is missing for Reese?", "reese_missing"),
        ]
    if person_id == "FIC-002":
        return [("Create a brief for Jordan", "jordan_brief")]
    return []


def submit_analyst(
    scope: str,
    person_id: str | None,
    question: str | None,
    *,
    replay_name: str | None = None,
    replay_index: int = 0,
    stale: bool = False,
    force_replay: bool = False,
    live_fallback: bool = False,
) -> None:
    s = st.session_state
    conversation_key = f"ask_conversation_{scope}"
    replay_key = f"ask_replay_{scope}"
    notice_key = f"ask_notice_{scope}"
    s.pop(notice_key, None)
    s.pop(f"ask_demo_date_{scope}", None)
    s.pop(f"ask_live_fallback_{scope}", None)
    conversation = s.setdefault(conversation_key, Conversation(uuid4().hex))
    original_conversation = deepcopy(conversation)
    if replay_name is None and question is None:
        replay_name, replay_index = s.get(replay_key, (None, 0))
    if replay_name is None and question is not None:
        for suggestion, name in analyst_suggestions(person_id):
            try:
                fixture = load_analyst_replay(name)
            except (OSError, ValueError):
                continue
            for index, step in enumerate(fixture.steps):
                if question in (suggestion, step.utterance):
                    replay_name, replay_index = name, index
                    break
            if replay_name is not None:
                break
    use_live = live_available() and not (
        force_replay or ui.use_suggested_replay(replay_name is not None, live_available())
    )

    def fallback_run() -> NoReturn:
        s[conversation_key] = original_conversation
        submit_analyst(
            scope,
            person_id,
            question,
            replay_name=replay_name,
            replay_index=replay_index,
            stale=stale,
            force_replay=True,
            live_fallback=True,
        )
        st.rerun()

    try:
        if use_live:
            # One budget covers the analyst and any intake it runs.
            provider = intake_provider = AnthropicProvider()
        else:
            if question is None:
                replay_name, replay_index = s.get(replay_key, (None, 0))
            if replay_name is None:
                raise ValueError(
                    "Demo replay covers the suggested requests. "
                    "Live AI isn't available in this demo."
                )
            fixture = load_analyst_replay(replay_name)
            if fixture.analysis_as_of != ANALYSIS_AS_OF:
                s[f"ask_demo_date_{scope}"] = fixture.analysis_as_of == DEMO_STORY_DATE
                fixture = load_analyst_replay(replay_name, analysis_as_of=ANALYSIS_AS_OF)
            step = fixture.steps[replay_index]
            if replay_index and question is not None:
                previous = s.get(f"ask_run_{scope}")
                if (
                    s.get(replay_key) != (replay_name, replay_index - 1)
                    or previous is None
                    or previous.response is None
                    or not previous.response.clarification
                ):
                    raise ValueError("Start with the suggested training-event request.")
            if question is not None:
                question = step.utterance
            s[replay_key] = (replay_name, replay_index)
            source_ids = None
            if replay_name == "log_event" and replay_index == 1:
                first_id = next(
                    turn.utterance_id
                    for turn in reversed(conversation.turns)
                    if turn.role == "user" and turn.text == fixture.steps[0].utterance
                )
                last_id = (
                    next(
                        turn.utterance_id
                        for turn in reversed(conversation.turns)
                        if turn.role == "user"
                    )
                    if question is None
                    else f"U{conversation.next_user_number}"
                )
                if first_id is None or last_id is None:
                    raise ValueError("Start with the suggested training-event request.")
                source_ids = [first_id, last_id]
            provider, intake_provider = replay_providers(step, utterance_ids=source_ids)
        ledger = s.setdefault("ask_ledger", {})

        def execute() -> AnalystRun:
            return ask(
                question,
                context=analyst_context(person_id, stale=stale),
                data=analyst_data(include_catalog=True),
                provider=provider,
                intake_provider=intake_provider,
                conversation=conversation,
                ledger=ledger,
                reconstructions=s.setdefault("reconstructions", {}),
            )

        with st.spinner("Reviewing BlastBridge evidence…"):
            s[f"ask_run_{scope}"] = (
                ui.with_demo_fallback(
                    execute, fallback_run, replay_name=replay_name, replay_index=replay_index
                )[0]
                if use_live and replay_name is not None
                else execute()
            )
        if live_fallback:
            s[f"ask_live_fallback_{scope}"] = True
    except (OSError, ValueError, IndexError, StopIteration) as exc:
        s[notice_key] = str(exc)
    st.rerun()


def analyst_section(title: str, section: EvidenceSection, run: AnalystRun) -> None:
    refs = set(section.evidence_refs)
    records = {item.ref for item in run.evidence if item.kind == "record" and item.ref in refs}
    ui.analyst_section(title, section.text, len(records), len(refs))


def open_proposed_draft(result: IntakeResult, action_key: str | None) -> None:
    st.session_state.pop("manual_supplement_for", None)
    saved = st.session_state.get("saved_proposals", {}).get(action_key)
    if saved is not None:
        open_review(saved)
        return
    clear_ai_state()
    st.session_state["ai_proposal_key"] = action_key
    st.session_state["ai_result"] = result
    st.session_state["ai_entry_mode"] = "text"
    st.session_state["ai_narrative"] = result.narrative
    st.session_state["form_init"] = {"f_mode": "Describe / paste training record"}
    st.session_state["editing_event_id"] = None
    st.session_state["editing_revision"] = None
    st.session_state.pop("calendar_date", None)
    st.switch_page(PAGES["new"])


def perform_ui_action(action: UIAction, proposal: SymptomProposal | None) -> None:
    s = st.session_state
    if action.kind in (
        "OPEN_EVIDENCE_COMPARISON",
        "OPEN_SOURCE_RECORD",
        "RESOLVE_RECONSTRUCTION",
        "CREATE_RECONSTRUCTED_DRAFT",
    ):
        perform_evidence_action(action)
        return
    if action.kind == "OPEN_REVIEW":
        if action.event_id:
            open_review(action.event_id)
        else:
            st.switch_page(PAGES["inbox"])
    elif action.kind == "OPEN_PROPOSED_DRAFT":
        result = s.get("ask_proposed_result")
        if result is not None:
            open_proposed_draft(result, s.get("ask_proposed_key"))
    elif action.kind == "OPEN_FOLLOWUP":
        st.switch_page(PAGES["followup"])
    elif action.person_id in PEOPLE:
        person_id = action.person_id
        if action.kind == "OPEN_PERSON":
            open_history(person_id)
        elif action.kind in ("OPEN_RECORD", "OPEN_SYMPTOM_FORM"):
            if action.kind == "OPEN_SYMPTOM_FORM":
                clear_symptom_state()
                s["sym_person"] = person_id
                s["sym_open"] = True
                s["sym_ai_proposal"] = True
                restore = {}
                if proposal is not None and proposal.person_id == person_id:
                    if proposal.report_date is None:
                        s["sym_ai_needs_date"] = True
                    restore, prefilled = ui.symptom_prefill(proposal)
                    s["sym_ai_prefilled"] = prefilled
                    s["sym_ai_danger_signs"] = tuple(item.label for item in proposal.danger_signs)
                s["sym_restore"] = restore
            on_date = action.on_date or ANALYSIS_AS_OF
            s["history_person_id"] = person_id
            s["people_person"] = person_id
            s["person_day"] = on_date
            s["person_day_picked"] = False
            s["person_month"] = on_date.replace(day=1)
            st.switch_page(PAGES["person"])


def perform_evidence_action(action: UIAction) -> None:
    s = st.session_state
    key = action.evidence_key
    comparisons = s.setdefault("evidence_comparisons", {})
    comparison = comparisons.get(key)
    if action.kind == "OPEN_EVIDENCE_COMPARISON":
        candidate = s.get("evidence_candidates", {}).get(key)
        if comparison is None and candidate is not None:
            try:
                comparison = compare_sources(
                    *(store.get_event(CONN, event_id) for event_id in candidate.source_ids)
                )
            except (store.StoreError, ValueError):
                return
            comparisons[key] = comparison
        if comparison is not None:
            s["evidence_open"] = key
            st.rerun()
        return
    if comparison is None:
        return
    if action.kind == "OPEN_SOURCE_RECORD":
        if action.event_id is not None and action.event_id in comparison.source_ids:
            open_review(action.event_id)
        return
    proposals = s.setdefault("reconstructions", {})
    proposal = proposals.get(key)
    if proposal is None:
        return
    try:
        if action.kind == "RESOLVE_RECONSTRUCTION":
            proposals[key] = resolve(proposal, action.field or "", action.choice or "")
            st.rerun()
        elif action.kind == "CREATE_RECONSTRUCTED_DRAFT":
            existing = store.find_reconstruction(CONN, proposal.source_ids)
            if existing is not None:
                proposals[key] = replace(proposal, created_draft_id=existing.event_id)
                open_review(existing.event_id)
                return
            sources = [store.get_event(CONN, event_id) for event_id in proposal.source_ids]
            for source in sources:
                existing = store.live_reconstruction_for_source(CONN, source.event_id)
                if existing is not None:
                    proposals[key] = replace(proposal, created_draft_id=existing.event_id)
                    open_review(existing.event_id)
                    return
            if not can_create_draft(proposal, sources):
                st.warning(creation_block_reason(proposal, sources))
                return
            try:
                event_id = store.save_draft(
                    CONN,
                    to_draft(proposal),
                    intake_source=IntakeSource.MANUAL,
                    reconstructed_from=proposal.source_ids,
                )
            except store.ReconstructionExists as exc:
                proposals[key] = replace(proposal, created_draft_id=exc.event_id)
                open_review(exc.event_id)
                return
            proposals[key] = replace(proposal, created_draft_id=event_id)
            s["review_notice"] = (
                f"Source drafts {', '.join(proposal.source_ids)} are unchanged in Review — "
                "reject the ones this reconstruction replaces."
            )
            open_review(event_id)
    except (ValueError, store.StoreError, sqlite3.Error) as exc:
        st.warning(str(exc))


def evidence_field_label(field: str, label_text: str) -> str:
    person_id = field.removeprefix("member:")
    if field.startswith("member:") and person_id in PEOPLE:
        return f"{PEOPLE[person_id].display_name} crew / position"
    return "Participant crew / position" if field.startswith("member:") else label_text


def render_source_comparison(
    comparison: Comparison,
    candidate: SharedEventCandidate | None,
    proposal: EvidenceReconstructionProposal | None,
    names: Mapping[str, str],
    weapon_names: Mapping[str, str],
) -> None:
    with st.container(key="evidence-map"):
        ui.section_title("Evidence map")
        st.caption(
            "Read left to right: the source records, the participants they share, the compared "
            "fields, and the human review step. Nothing is merged without approval."
        )
        st.mermaid_chart(
            evidence_map(comparison, proposal, candidate, names),
            alt="Source records, shared participants and evidence leading to human review.",
        )
    st.dataframe(
        [
            {
                "Field": evidence_field_label(row.field, row.label),
                "Range record A": ui.evidence_display(row.field, row.value_a, weapon_names),
                "Range record B": ui.evidence_display(row.field, row.value_b, weapon_names),
                "State": row.state.replace("_", " ").capitalize(),
            }
            for row in comparison.rows
        ],
        hide_index=True,
        width="stretch",
    )


def analyst_evidence_panels(run: AnalystRun, scope: str) -> None:
    s = st.session_state
    comparisons = s.setdefault("evidence_comparisons", {})
    comparisons.update({comparison.key: comparison for comparison in run.comparisons})
    candidates = s.setdefault("evidence_candidates", {})
    candidates.update({candidate.key: candidate for candidate in run.candidates})
    keys = list(
        dict.fromkeys(
            [
                *(comparison.key for comparison in run.comparisons),
                *(
                    candidate.key
                    for candidate in run.candidates
                    if candidate.key == s.get("evidence_open")
                ),
            ]
        )
    )
    for key in keys:
        comparison: Comparison = comparisons[key]
        candidate = candidates.get(key)
        names = {person_id: person.display_name for person_id, person in PEOPLE.items()}
        source_names = dict(
            zip(comparison.source_ids, ("Range record A", "Range record B"), strict=True)
        )
        weapon_names = {
            source.draft.weapon_system_id: source.draft.weapon_name for source in comparison.sources
        }
        with st.container(key=f"evidence-comparison-{scope}-{key}"):
            st.write(
                "**Possible shared event — not confirmed**"
                if candidate is not None
                else "**Source evidence comparison**"
            )
            if candidate is not None:
                for signal in candidate.signals:
                    st.caption(ui.signal_display(signal, names))
                st.caption(
                    "Checked and ruled out: different known locations; "
                    "distinct crews with the same name"
                )
            for index, source in enumerate(comparison.sources):
                st.write(f"**{ui.source_label(index, source.draft.event_date)}**")
                st.caption(source.event_id)
                st.caption(provenance_text(source.intake_source, source.status))
                if st.button("View source", key=f"evidence-source-{scope}-{key}-{source.event_id}"):
                    perform_ui_action(
                        UIAction("OPEN_SOURCE_RECORD", event_id=source.event_id, evidence_key=key),
                        None,
                    )
            proposal = s.get("reconstructions", {}).get(key)
            render_source_comparison(comparison, candidate, proposal, names, weapon_names)
            if proposal is None:
                continue
            st.write("**Session reconstruction proposal**")
            for item in proposal.fields:
                label_text = evidence_field_label(item.field, item.label)
                value_text = ui.evidence_display(item.field, item.value, weapon_names)
                state_text = item.state.replace("_", " ").capitalize()
                st.write(f"{label_text}: {value_text} · {state_text}")
                if item.state == "UNKNOWN" and item.field.startswith("count:"):
                    st.caption("Activity recorded — no source contains a count")
                else:
                    st.caption(
                        "Supported by: "
                        + "; ".join(
                            source_names[source_id] for source_id in item.contributing_source_ids
                        )
                    )
                if item.conflicting_source_ids:
                    st.caption(
                        "Conflicting sources: "
                        + ", ".join(
                            source_names[source_id] for source_id in item.conflicting_source_ids
                        )
                    )
                if item.state == "HUMAN_RESOLVED":
                    st.caption("Human-resolved: " + value_text)
                if item.state == "UNRESOLVED":
                    st.write("BlastBridge cannot resolve this from the recorded evidence.")
                    for option in item.options:
                        label_text = (
                            "Keep Unknown"
                            if option.key == "unknown"
                            else "Use "
                            + ui.evidence_display(item.field, option.value, weapon_names)
                            + f" ({source_names.get(option.key, 'Recorded source')})"
                        )
                        if st.button(
                            label_text, key=f"resolve-{scope}-{key}-{item.field}-{option.key}"
                        ):
                            perform_ui_action(
                                UIAction(
                                    "RESOLVE_RECONSTRUCTION",
                                    evidence_key=key,
                                    field=item.field,
                                    choice=option.key,
                                ),
                                None,
                            )
            existing = store.find_reconstruction(CONN, proposal.source_ids)
            if existing is not None:
                st.caption(
                    f"Source drafts {', '.join(proposal.source_ids)} are unchanged in Review — "
                    "reject the ones this reconstruction replaces."
                )
                open_label = (
                    "Open in Review" if existing.status is EventStatus.DRAFT else "Open record"
                )
                if st.button(open_label, key=f"reconstructed-open-{scope}-{key}"):
                    perform_ui_action(
                        UIAction("CREATE_RECONSTRUCTED_DRAFT", evidence_key=key), None
                    )
            else:
                try:
                    sources = [
                        store.get_event(CONN, source_id) for source_id in proposal.source_ids
                    ]
                except store.StoreError:
                    st.caption("A source record is no longer available.")
                    continue
                reason = creation_block_reason(proposal, sources)
                if reason:
                    st.caption(reason)
                elif st.button("Create training draft", key=f"reconstruct-{scope}-{key}"):
                    perform_ui_action(
                        UIAction("CREATE_RECONSTRUCTED_DRAFT", evidence_key=key), None
                    )


def analyst_symptom_proposal(proposal: SymptomProposal, action: UIAction, scope: str) -> None:
    with st.container(border=True):
        st.write("**Symptom report proposal**")
        st.write(PEOPLE[proposal.person_id].display_name)
        st.write("Symptoms: " + ("; ".join(item.label for item in proposal.symptoms) or "Not set"))
        if proposal.danger_signs:
            st.write("Danger signs: " + "; ".join(item.label for item in proposal.danger_signs))
        if proposal.report_date is not None:
            st.write(f"Report date: {proposal.report_date:%d %b %Y}")
        if proposal.event_id is not None:
            st.write("Linked event: " + linked_event_text(proposal.event_id))
        for label_text, value in (
            ("Relationship", proposal.temporal_relationship),
            ("Persistence", proposal.persistence),
            ("Functional impact", proposal.functional_impact),
            ("Source", proposal.source),
        ):
            if value is not None:
                st.write(f"{label_text}: {value.label}")
        if proposal.note is not None:
            st.write("Note: " + ui.markdown_text(proposal.note))
        if proposal.missing():
            st.write("Still needs: " + "; ".join(proposal.missing()))
        for reason in proposal.dropped:
            st.caption(reason)
        if st.button("Review symptom report", key=f"ask-symptom-{scope}", type="primary"):
            perform_ui_action(action, proposal)


def analyst_draft(run: AnalystRun, scope: str) -> None:
    draft = run.created_draft
    if draft is None:
        return
    with st.container(key=f"ask-draft-{scope}"):
        if draft.kind == "needs_review":
            st.write(draft.status)
            st.caption("Start over to log another event")
            st.page_link(PAGES["inbox"], label="Open Review queue")
            return
        st.write(f"**{DRAFT_STATUS if draft.event_id else 'AI-assisted proposal'}**")
        st.caption("Not in personnel history" if draft.event_id else PROPOSAL_STATUS)
        for issue in draft.issues:
            ui.compact_line(str(issue["message"]), muted=True)
        for unresolved in draft.unresolved:
            ui.compact_line(unresolved, muted=True)
        if draft.recovered:
            st.caption("Recovered the existing draft; no second draft was created.")
        if draft.event_id:
            st.caption("Start over to log another event")
            if st.button("Open in Review", key=f"ask-open-review-{scope}", type="primary"):
                open_review(draft.event_id)
        elif draft.action_key in st.session_state.get("saved_proposals", {}):
            st.caption("Saved from this proposal; no second draft is needed.")
            if st.button("Open record", key=f"ask-open-proposed-{scope}"):
                open_review(st.session_state["saved_proposals"][draft.action_key])
        elif draft.intake_result is not None:
            if st.button("Open proposed draft", key=f"ask-open-proposed-{scope}"):
                open_proposed_draft(draft.intake_result, draft.action_key)


ACTION_LABELS = {
    "OPEN_REVIEW": "Open in Review",
    "OPEN_PROPOSED_DRAFT": "Open proposed draft",
    "OPEN_RECORD": "Open record",
    "OPEN_PERSON": "Open person",
    "OPEN_FOLLOWUP": "Open Follow-up",
    "OPEN_EVIDENCE_COMPARISON": "Compare sources",
}


def review_brief(run: AnalystRun, scope: str) -> None:
    s = st.session_state
    response = run.response
    if response is None or response.brief is None:
        return
    citations, section_numbers = brief_citations(response.brief, run.evidence, response.person_id)
    run_key = f"brief-{scope}-{id(run)}"
    selection_key = f"{run_key}-source"
    person = PEOPLE.get(response.person_id or "")
    with st.container(key=f"review-{run_key}"):
        st.subheader("Review brief")
        st.write(person.display_name if person else "Selected person")
        st.caption(f"Analysis as of {run.analysis_as_of:%d %b %Y}")
        st.caption(f"Grounded in {len(citations)} cited evidence items")
        for index, (section, numbers) in enumerate(
            zip(response.brief.sections, section_numbers, strict=True)
        ):
            analyst_section(section.heading.capitalize(), section, run)
            if numbers:
                st.caption("Sources:")
                with st.container(
                    key=f"brief-citations-{run_key}-{index}", horizontal=True, gap="small"
                ):
                    for number in numbers:
                        citation = citations[number - 1]
                        is_selected = s.get(selection_key) == citation.ref
                        if st.button(
                            f"[{number}] {citation.label}",
                            key=f"{run_key}-{index}-{number}",
                            type="secondary" if is_selected else "tertiary",
                        ):
                            st.session_state[selection_key] = citation.ref
        selected = next(
            (item for item in citations if item.ref == st.session_state.get(selection_key)), None
        )
        if selected is not None:
            with st.container(key=f"source-evidence-{run_key}"):
                st.caption("Source evidence")
                st.write(f"**[{selected.number}] {selected.label}**")
                source_fields = []
                for heading, value in selected.fields:
                    if heading in ("Training context", "Activity"):
                        try:
                            value = label(
                                TrainingContext(value)
                                if heading == "Training context"
                                else EventType(value)
                            )
                        except ValueError:
                            value = "Unknown"
                    source_fields.append((heading, value))
                ui.definition_list(source_fields)
                for line in selected.lines:
                    st.write(line)
                action = selected.action
                if (
                    selected.kind in ("candidate", "comparison", "reconstruction", "finding")
                    and selected.evidence is not None
                ):
                    action = comparison_action(selected.evidence, run) or action
                action_label = (
                    ({**ACTION_LABELS, "OPEN_REVIEW": "Open record"}).get(action.kind)
                    if action
                    else None
                )
                if action is not None and action_label is not None:
                    if st.button(action_label, key=f"{run_key}-open-{selected.number}"):
                        perform_ui_action(action, None)


def analyst_result(run: AnalystRun, scope: str, person_id: str | None) -> None:
    label = "Demo replay" if run.mode == "replay" else f"Live AI · {run.model or 'unavailable'}"
    st.caption(f"{label} · Analysis as of {run.analysis_as_of:%d %b %Y}")
    st.caption(ANALYST_DISCLAIMER)
    ui.analyst_activity(activity_lines(run))
    checks = evidence_count(run)
    if checks or run.tool_trace:
        counts = [
            f"{count} {name}"
            for count, name in (
                (run.counts.outer_model_turns, "model turns"),
                (run.counts.outer_tool_calls, "tool calls"),
                (checks, "evidence items"),
            )
            if count
        ]
        details_label = " · ".join(["Agent trace", *counts])
        with st.expander(details_label):
            if run.mode == "replay":
                st.caption(
                    "Scripted model turns authored for the demo — not a live recording. "
                    "Tools, intake and validation run for real."
                )
            else:
                st.caption(f"Live · {run.model or 'unavailable'}")
            with st.container(key=f"agent-trace-{scope}"):
                display_names = {key: person.display_name for key, person in PEOPLE.items()}
                for number, step in enumerate(run.tool_trace, 1):
                    st.markdown(ui.trace_row(step, number, display_names), unsafe_allow_html=True)
                ui.compact_line(ui.trace_verdict(run))
                call_counts = counts[:]
                if checks:
                    call_counts.pop()
                for count, name in (
                    (run.counts.nested_intake_model_calls, "nested intake model calls"),
                    (run.counts.nested_intake_tool_calls, "nested intake tool calls"),
                ):
                    if count:
                        call_counts.append(f"{count} {name}")
                if call_counts:
                    st.caption(" · ".join(call_counts))
            with st.expander("Raw tool I/O", expanded=False):
                for step in run.tool_trace:
                    st.write(f"**{step.tool}** · {step.scope} · {'ok' if step.ok else 'error'}")
                    st.json(
                        {"input": step.input, "refs": step.evidence_refs, "summary": step.summary}
                    )
                st.json(
                    {
                        "mode": run.mode,
                        "model": run.model,
                        "outer_model_turns": run.counts.outer_model_turns,
                        "outer_tool_calls": run.counts.outer_tool_calls,
                        "nested_intake_model_calls": run.counts.nested_intake_model_calls,
                        "nested_intake_tool_calls": run.counts.nested_intake_tool_calls,
                        "grounded": run.grounded,
                        "validation": [
                            {"code": item.code, "path": item.path} for item in run.validation
                        ],
                    }
                )
    if not run.grounded or run.response is None:
        st.write("BlastBridge couldn't produce a grounded answer.")
        if run.error:
            st.caption(run.error)
        if st.button("Retry", key=f"ask-retry-{scope}"):
            submit_analyst(scope, person_id, None)
        analyst_draft(run, scope)
        return
    response = run.response
    st.session_state.setdefault("evidence_candidates", {}).update(
        {candidate.key: candidate for candidate in run.candidates}
    )
    st.session_state.setdefault("evidence_comparisons", {}).update(
        {comparison.key: comparison for comparison in run.comparisons}
    )
    navigation = navigation_action(run)
    open_key = st.session_state.get("evidence_open")
    has_panels = bool(run.comparisons) or any(c.key == open_key for c in run.candidates)
    has_actions = bool(response.recommendations) or navigation is not None

    def findings() -> None:
        ui.compact_line(response.answer_summary)
        if run.fallback:
            st.caption(
                "Generated wording was withheld; showing grounded facts from BlastBridge tools."
            )
        if response.clarification:
            st.info(ui.markdown_text(response.clarification))
        brief_view = bool(
            response.intent == "GENERATE_BRIEF" and response.brief and response.brief.sections
        )
        if brief_view:
            review_brief(run, scope)
        for title, section in uncovered_summaries(response, brief_view):
            analyst_section(title, section, run)
        if not brief_view and response.brief:
            with st.expander("Readiness brief"):
                for section in response.brief.sections:
                    analyst_section(section.heading.capitalize(), section, run)
        for limitation in response.limitations:
            st.caption(ui.markdown_text(limitation))
        analyst_draft(run, scope)

    def actions() -> None:
        if response.recommendations:
            ui.section_title("Take action")
            for i, recommendation in enumerate(response.recommendations):
                action = recommendation_action(recommendation, run)
                if run.created_draft is not None:
                    st.session_state["ask_proposed_result"] = run.created_draft.intake_result
                    st.session_state["ask_proposed_key"] = run.created_draft.action_key
                if (
                    ui.analyst_recommendation(
                        recommendation.title,
                        recommendation.rationale,
                        medical=recommendation.authority == "DETERMINISTIC_GUIDANCE_RELAY",
                        key=f"{scope}-{i}",
                        action_label=ACTION_LABELS.get(action.kind) if action else None,
                    )
                    and action is not None
                ):
                    perform_ui_action(action, run.symptom_proposal)
        if navigation is not None:
            if run.symptom_proposal is not None:
                analyst_symptom_proposal(run.symptom_proposal, navigation, scope)
            else:
                label_text = {
                    "OPEN_REVIEW": "Open Review",
                    "OPEN_FOLLOWUP": "Open Follow-up",
                    "OPEN_SYMPTOM_FORM": "Log symptom report",
                    "OPEN_PERSON": (
                        f"Open {PEOPLE[navigation.person_id].display_name.split()[0]}"
                        if navigation.person_id in PEOPLE
                        else "Open person"
                    ),
                }[navigation.kind]
                if st.button(label_text, key=f"ask-navigation-{scope}", type="primary"):
                    perform_ui_action(navigation, None)

    if not (has_panels or has_actions):
        with st.container(key=f"ask-answer-{scope}"):
            findings()
        return
    # Findings read on the left; what to do next and the evidence behind it sit beside them.
    with ui.layout_columns(f"ask-{scope}", (0.6, 0.4)) as (answer, evidence):
        with answer, st.container(key=f"ask-answer-{scope}"):
            findings()
        with evidence, st.container(key=f"ask-evidence-{scope}"):
            if has_actions:
                with st.container(key=f"ask-actions-{scope}"):
                    actions()
            if has_panels:
                analyst_evidence_panels(run, scope)


def use_demo_date() -> None:
    st.session_state["reset_demo_view"] = True


def ask_workspace(person_id: str | None = None) -> None:
    """The question composer; the answer renders separately in ask_results."""
    scope = person_id or "home"
    s = st.session_state
    with st.container(key=f"ask-workspace-{scope}"):
        title = (
            f"Ask about {PEOPLE[person_id].display_name.split()[0]}"
            if person_id
            else "Ask BlastBridge"
        )
        st.subheader(title)
        with st.form(f"ask-form-{scope}", clear_on_submit=True):
            question = st.text_input(
                "Ask BlastBridge",
                placeholder="What would you like to do?",
                key=f"ask-question-{scope}",
                label_visibility="collapsed",
            )
            submitted = st.form_submit_button("Ask", type="primary")
        if submitted and question.strip():
            submit_analyst(scope, person_id, question)
        suggestions = analyst_suggestions(person_id)
        if suggestions:
            st.caption("Suggested")
        with st.container(key=f"ask-suggestions-{scope}", horizontal=True, gap="small"):
            for label, name in suggestions:
                if st.button(label, key=f"ask-suggest-{scope}-{name}", type="tertiary"):
                    submit_analyst(scope, person_id, label, replay_name=name)
        if s.get(f"ask_live_fallback_{scope}"):
            st.caption("Live AI unavailable — showing the recorded demo response")
        if s.get(f"ask_notice_{scope}"):
            st.caption(s[f"ask_notice_{scope}"])
            if s.get(f"ask_demo_date_{scope}"):
                st.button(
                    "Use demo date (19 Oct 2026)",
                    key=f"ask-demo-date-{scope}",
                    on_click=use_demo_date,
                )


def ask_results(person_id: str | None = None) -> None:
    """The answer workspace for the composer's scope, full width beneath the page's main row."""
    scope = person_id or "home"
    s = st.session_state
    run = s.get(f"ask_run_{scope}")
    if run is None:
        return
    with st.container(key=f"ask-results-{scope}"):
        subject = run.response.person_id if run.response else None
        if person_id and subject and run.fingerprint is not None:
            # The fingerprint was taken for the person the answer is about.
            fingerprint = evidence_fingerprint(
                subject, analyst_context(person_id), analyst_data(include_catalog=False)
            )
            if is_stale(run, fingerprint):
                st.info("Evidence changed since this analysis.")
                if st.button("Run updated analysis", key=f"ask-update-{scope}"):
                    submit_analyst(scope, person_id, None, stale=True)
        analyst_result(run, scope, person_id)
        if (
            run.grounded
            and run.response
            and run.response.clarification
            and s.get(f"ask_replay_{scope}") == ("log_event", 0)
            and not live_available()
        ):
            reply = "Launcher 1. Launcher 2 fired too but I don't know how many."
            if st.button(reply, key=f"ask-clarify-{scope}", type="tertiary"):
                submit_analyst(scope, person_id, reply, replay_name="log_event", replay_index=1)
        if st.button("Start over", key=f"ask-start-over-{scope}", type="tertiary"):
            for prefix in ("ask_conversation", "ask_run", "ask_replay", "ask_notice"):
                s.pop(f"{prefix}_{scope}", None)
            st.rerun()


def home_selected_day(
    selected: date | None, approved: Sequence[TrainingEvent], marks: Mapping[date, DayMarks]
) -> None:
    if selected:
        with st.container(key="selected-day"):
            with st.container(key="selected-day-heading-org"):
                heading_column, log_column = st.columns([4, 1.5], vertical_alignment="center")
                with heading_column:
                    ui.section_title(f"{selected:%A} {selected.day} {selected:%B}")
                with log_column:
                    if can_record_on(selected, date.today()):
                        with st.container(key="log-action"):
                            with st.popover("+ Log", type="primary"):
                                if st.button("Training event · describe with AI"):
                                    open_form(
                                        on_date=selected,
                                        mode="Describe / paste training record",
                                    )
                                if st.button("Training event · enter manually"):
                                    open_form(on_date=selected, mode="Enter manually")
            with st.container():
                day_events = [event for event in approved if event.draft.event_date == selected]
                urgent_day = marks.get(selected, DayMarks()).urgent
                if not day_events and not urgent_day:
                    st.caption("Nothing recorded on this day.")
                for event in day_events:
                    d = event.draft
                    st.write(f"**{d.weapon_name}**")
                    st.write(label(d.training_context))
                    st.caption(
                        f"{len(d.crews)} {'crew' if len(d.crews) == 1 else 'crews'} · "
                        f"{d.participant_count} personnel"
                    )
                    st.caption(short_provenance(event.intake_source, event.status))
                    if st.button("Open record ›", key=f"day-record-{event.event_id}"):
                        open_review(event.event_id)
                    st.divider()
                if urgent_day:
                    st.write("An urgent danger sign was recorded on this date")
                    st.page_link(PAGES["followup"], label="Review urgent guidance")


def home_attention(assessments: dict[str, ReadinessAssessment]) -> None:
    ui.section_title(
        "Needs attention", action=lambda: st.page_link(PAGES["inbox"], label="Open Review")
    )
    priority = priority_people(assessments)
    if not priority:
        st.caption("No personnel currently surfaced from the recorded information.")
    for item in priority[:5]:
        status = item.overall_readiness_status
        if ui.row(
            PEOPLE[item.person_id].display_name,
            readiness_reason(status),
            state=status.label,
            tone=ui.attention_tone(status),
            key=f"home-person-{item.person_id}",
            avatar=True,
        ):
            open_history(item.person_id)


def dashboard() -> None:
    ui.page_layout("wide")
    ui.page_header(
        "Operations overview",
        f"Occupational brain-health readiness · records through {ANALYSIS_AS_OF:%d %b %Y}",
        eyebrow=" · ".join(sorted({person.unit for person in PEOPLE.values()})),
    )
    approved = store.list_events(CONN, EventStatus.APPROVED, limit=-1)
    reports = store.list_symptom_reports(CONN)
    assessments = all_readiness(ANALYSIS_AS_OF)
    marks = organization_marks(approved, reports, ANALYSIS_AS_OF)
    with ui.layout_columns("home", (0.62, 0.38)) as (calendar, context):
        with calendar:
            with ui.surface("org"):
                selected = render_calendar("org", marks, person=False)
            ask_workspace()
        with context:
            with ui.surface("org-day"):
                home_selected_day(selected, approved, marks)
            with ui.surface("attention"):
                home_attention(assessments)

    ask_results()
    ui.demo_details(DEMO_ARRANGEMENT_NOTE)
    with st.expander("Demo / Advanced"):
        st.date_input("Analysis as of", key="analysis_as_of", max_value=date.today())
        st.caption("Readiness and the occupational-pattern result are computed as of this date.")
        st.subheader("Recorded training events")
        st.dataframe(
            [
                {
                    "Date": event.draft.event_date,
                    "Weapon": event.draft.weapon_name,
                    "Context": label(event.draft.training_context),
                    "Physical events": count_text(event.draft.physical_event_count),
                    "Personnel": event.draft.participant_count,
                    "Crews": len(event.draft.crews),
                }
                for event in approved
            ],
            hide_index=True,
            width="stretch",
        )
        confirmed = st.checkbox("I understand this deletes all recorded events")
        if st.button("Reset to demo state", disabled=not confirmed):
            try:
                store.reset_demo(CONN, DEMO_PEOPLE, DEMO_EVENTS, DEMO_SYMPTOMS, DEMO_SOURCE_DRAFTS)
            except (store.StoreError, sqlite3.Error) as exc:
                st.warning(f"Could not reset demo data: {exc}")
                return
            for key in list(st.session_state):
                if key.startswith(
                    (
                        "review",
                        "editing",
                        "f_",
                        "sym_",
                        "ai_",
                        "resolve",
                        "correction-choice-",
                        "external_import",
                        "import_",
                        "duplicate",
                        "manual_supplement",
                    )
                ) or key in (
                    "last_decided",
                    "form_init",
                    "calendar_date",
                    "people_person",
                    "history_person_id",
                    "reconstructions",
                    "evidence_comparisons",
                    "evidence_candidates",
                    "evidence_open",
                ):
                    del st.session_state[key]
            st.session_state["reset_demo_view"] = True
            st.rerun()
        st.caption("Reset restores the demo state and the demo analysis date (19 Oct 2026).")


def clear_ai_state() -> None:
    st.session_state.pop("event_proposal_image", None)
    st.session_state.pop("event_decision", None)
    st.session_state.pop("event_proposal", None)
    st.session_state.pop("event_proposal_metadata", None)
    for key in list(st.session_state):
        if key.startswith("ai_") and key != "ai_drafts":
            del st.session_state[key]


def run_demo_replay() -> None:
    try:
        narrative, provider, metadata = load_replay()
        reference_date = date.fromisoformat(metadata["reference_date"])
    except (OSError, ValueError, KeyError, TypeError):
        st.session_state["ai_replay_notice"] = (
            "The demo replay is not available yet. Enter manually or use live AI when configured."
        )
        return
    st.session_state["ai_narrative"] = narrative
    st.session_state.pop("calendar_date", None)
    st.session_state["ai_metadata"] = metadata
    st.session_state["ai_result"] = run_intake(
        narrative,
        provider,
        load_weapon_catalog(ROOT / "data/reference/weapons.json"),
        list(PEOPLE.values()),
        reference_date,
    )
    st.session_state["ai_entry_mode"] = "text"


def ai_metadata(result: IntakeResult) -> dict[str, object]:
    stored = st.session_state.get("ai_metadata", {})
    metadata = stored if result.mode == "replay" or stored.get("source_type") else {}
    return {
        **metadata,
        "mode": result.mode,
        "model": result.model,
        "recorded_at": metadata.get("recorded_at"),
        "origins": result.origins,
    }


def show_ai_metadata(metadata: dict[str, object]) -> None:
    if metadata.get("source_type"):
        st.caption(f"Source: {metadata['source_type']} · {metadata.get('filename', '')}")
        st.caption(f"SHA-256: {metadata.get('sha256')}")
        st.caption("Observed on source")
        st.text(str(metadata.get("observed_text", "")))
    if metadata["mode"] == "replay":
        recorded = str(metadata.get("recorded_at") or "Not recorded")
        try:
            recorded = datetime.fromisoformat(recorded).strftime("%d %b %Y")
        except ValueError:
            pass
        st.caption(
            "Demo replay — previously validated AI response "
            f"(recorded {recorded}, {metadata.get('model')})"
        )
    else:
        st.caption(f"Model: {metadata.get('model')}")


def load_example_narrative() -> None:
    st.session_state["ai_narrative"] = GOLDEN_NARRATIVE
    st.session_state.pop("calendar_date", None)


def image_intake() -> None:
    st.caption(
        "Do not upload real personnel, medical, PHI/PII, "
        "controlled or operational military records."
    )
    st.caption("Uploaded image bytes remain session-only and are not persisted by BlastBridge.")
    upload = st.file_uploader("Upload record", type=["jpg", "jpeg", "png", "webp"])
    if upload is None:
        return
    data = upload.getvalue()
    digest = image_sha256(data)
    try:
        validate_upload(data, upload.type)
        if (
            st.session_state.get("ai_image_digest") != digest
            or "ai_image_prepared" not in st.session_state
        ):
            preparation = prepare_image(data, upload.type)
            clear_ai_state()
            st.session_state["ai_image_digest"] = digest
            st.session_state["ai_image_prepared"] = preparation
        prepared, media_type, preparation_note = st.session_state["ai_image_prepared"]
    except ValueError as exc:
        st.warning(str(exc))
        return
    st.session_state["ai_image_bytes"] = prepared
    st.markdown("**SOURCE IMAGE**")
    st.image(prepared, width="stretch")
    replay_caption = st.empty()
    if preparation_note:
        st.caption(preparation_note)
    if st.button("Create proposal", type="primary"):
        try:
            metadata: dict[str, object] = {}
            try:
                replay_provider, replay_metadata = load_image_replay(data)
            except ValueError:
                replay_provider = None
                replay_metadata = {}
            catalog = load_weapon_catalog(ROOT / "data/reference/weapons.json")

            def live_image() -> IntakeResult:
                return run_image_intake(
                    prepared,
                    media_type,
                    AnthropicProvider(),
                    catalog,
                    list(PEOPLE.values()),
                    date.today(),
                    prepared=True,
                )

            def replay_image() -> IntakeResult:
                assert replay_provider is not None
                metadata.update(replay_metadata)
                return run_image_intake(
                    prepared,
                    media_type,
                    replay_provider,
                    catalog,
                    list(PEOPLE.values()),
                    date.fromisoformat(replay_metadata["reference_date"]),
                    prepared=True,
                )

            with st.spinner("Reading the training record…"):
                result, fallback = ui.image_with_demo_fallback(
                    live_image,
                    replay_image if replay_provider is not None else None,
                    live_available=live_available(),
                )
            st.session_state["ai_image_live_fallback"] = fallback
            st.session_state["ai_result"] = result
            st.session_state["ai_entry_mode"] = "image"
            st.session_state["ai_metadata"] = {
                **metadata,
                "source_type": "uploaded image",
                "filename": upload.name,
                "sha256": digest,
                "observed_text": result.narrative,
            }
        except (OSError, ValueError, KeyError, TypeError) as exc:
            st.warning(str(exc))
            st.caption("Use manual entry to record the training event.")
    result = ui.intake_result_for_mode(
        st.session_state.get("ai_result"), st.session_state.get("ai_entry_mode"), "image"
    )
    if result is not None:
        if result.mode == "replay":
            replay_caption.caption("Demo replay — recorded AI response")
        if st.session_state.get("ai_image_live_fallback"):
            st.caption("Live AI unavailable — showing the recorded demo response")
        st.markdown("**WHAT BLASTBRIDGE READ**")
        with st.expander("Observed on source", expanded=True):
            st.text(result.narrative)
        if result.error:
            st.warning(result.error)
            st.caption("Use a clearer image or select Enter manually.")
            return
        ai_intake(image_mode=True)


def ai_intake(*, image_mode: bool = False) -> None:
    entry_mode = "image" if image_mode else "text"
    matching_result = ui.intake_result_for_mode(
        st.session_state.get("ai_result"), st.session_state.get("ai_entry_mode"), entry_mode
    )
    if st.session_state.get("ai_result") is not None and matching_result is None:
        clear_ai_state()
    if not image_mode and st.session_state.get("ai_result") is None:
        text_intake_controls()
    result = st.session_state.get("ai_result")
    if result is None:
        return
    if result.error:
        st.warning(result.error)
        if result.mode == "live":
            st.caption("Demo replay uses the recorded demo narrative instead of your text.")
            st.button("Use demo replay instead", on_click=run_demo_replay)
        st.button("Start Over", on_click=clear_ai_state)
        return
    render_intake_proposal(result)


def text_intake_controls() -> None:
    workspace = st.container(key="ai-workspace")
    with workspace:
        st.text_area(
            "Describe / paste training record",
            key="ai_narrative",
            height=180,
            placeholder="Paste or type the training record here.",
        )
        st.button("Load example narrative", on_click=load_example_narrative, type="tertiary")
    available = live_available()
    with workspace:
        if not available:
            st.caption("Live AI isn't available in this demo. Use the demo replay.")
        live = replay = ui.actions()
    if live.button(
        "Create proposal",
        disabled=not available,
        type="secondary" if st.session_state.get("ai_result") else "primary",
    ):
        narrative = st.session_state["ai_narrative"]
        if len("".join(narrative.split())) < 20:
            st.warning("Paste or type a training record first.")
        else:
            st.session_state.pop("ai_pending", None)
            st.session_state["ai_metadata"] = {}
            with st.spinner("Building a proposed training record…"):
                st.session_state["ai_result"] = run_intake(
                    narrative,
                    AnthropicProvider(),
                    load_weapon_catalog(ROOT / "data/reference/weapons.json"),
                    list(PEOPLE.values()),
                    date.today(),
                )
                st.session_state["ai_entry_mode"] = "text"
    replay.button("Use demo replay", on_click=run_demo_replay)
    notice = st.session_state.pop("ai_replay_notice", None)
    if notice:
        st.info(notice)


def render_intake_proposal(
    result: IntakeResult, *, metadata: dict[str, object] | None = None
) -> None:
    metadata = ai_metadata(result) if metadata is None else metadata
    with st.container(key="proposed-draft"):
        st.subheader("Review event")
        st.write(
            "Proposal"
            if result.mode == "manual"
            else "Demo replay — recorded AI response"
            if result.mode == "replay" and metadata.get("source_type")
            else "AI-assisted proposal from uploaded record"
            if metadata.get("source_type")
            else "AI-assisted proposal"
        )
        st.caption(
            f"{PROPOSAL_STATUS} · Nothing has been recorded yet. "
            "Check the details before approving."
        )
        values = result.form_values
        calendar_date = st.session_state.get("calendar_date")
        narrative_date = values.get("f_date")
        if calendar_date and narrative_date and narrative_date != calendar_date:
            narrative_date_label = (
                f"{narrative_date.day} {narrative_date:%b %Y}"
                if isinstance(narrative_date, date)
                else str(narrative_date)
            )
            calendar_date_label = (
                f"{calendar_date.day} {calendar_date:%b %Y}"
                if isinstance(calendar_date, date)
                else str(calendar_date)
            )
            st.info("Date differs from calendar context")
            st.caption(
                f"Source: {narrative_date_label} · Calendar selection: {calendar_date_label}"
            )
            st.caption("BlastBridge kept the date stated in the source.")
        event_fields = []
        for title, key in (
            ("Date", "f_date"),
            ("Activity", "f_type"),
            ("Weapon", "f_weapon"),
            ("Training context", "f_context"),
            ("Location / unit", "f_location"),
        ):
            value = values.get(key)
            if key == "f_weapon" and value:
                value = weapons().get(value, value)
            elif key == "f_type" and value:
                value = label(EventType(value))
            elif key == "f_context" and value:
                value = label(TrainingContext(value))
            elif isinstance(value, StrEnum):
                value = label(value)
            elif isinstance(value, date):
                value = value.strftime("%d %B %Y")
            event_fields.append((title, str(value) if value is not None else "Needs review"))
        ui.section_label("Event")
        ui.field_grid(event_fields)
        rows = []
        for i in values.get("f_crews", []):
            prefix = f"f_c{i}_"
            name = values[prefix + "name"]
            for position in POSITIONS:
                person = PEOPLE.get(values.get(prefix + position))
                as_written = (
                    ", ".join(
                        member.name_text
                        for member in result.proposal.crews[i].members
                        if member.position == position
                    )
                    if result.proposal
                    else ""
                )
                known = values.get(prefix + "known")
                count = (
                    values.get(prefix + "count")
                    if known == "Known"
                    else ("Unknown" if known == "Unknown" else "Needs review")
                )
                rows.append(
                    {
                        "Crew": name,
                        "Position": position.label,
                        "As written": as_written,
                        "Person": person.display_name if person else "Needs review",
                        "Origin": result.origins.get(f"{name} · {position.label}", "unresolved"),
                        "Physical events": str(count),
                    }
                )
        with st.container(key="draft-crews"):
            ui.section_label("Crews")
            for crew in dict.fromkeys(row["Crew"] for row in rows):
                crew_rows = [row for row in rows if row["Crew"] == crew]
                ui.crew_block(
                    crew,
                    f"{crew_rows[0]['Physical events']} physical events",
                    [
                        (
                            row["Position"],
                            row["Person"],
                            row["As written"]
                            if row["As written"] and row["As written"] != row["Person"]
                            else "",
                        )
                        for row in crew_rows
                    ],
                )
        if result.issues:
            with st.container(key="draft-issues"):
                ui.section_label("Needs review", tone="followup")
                for issue in sorted(result.issues, key=lambda item: not item.blocking):
                    prefix = "Required · " if issue.blocking else ""
                    st.write(prefix + ui.markdown_text(issue.message))
        with st.expander("Source / provenance"):
            if result.mode == "manual":
                st.caption("Manually entered proposal")
            else:
                show_ai_metadata(metadata)
            for field_name, origin in result.origins.items():
                st.caption(f"{field_name}: {origin}")
            for step in result.trace:
                st.write(f"{'✓' if step.ok else '!'} {ui.markdown_text(step.text)}")
        source_image = st.session_state.get("ai_image_bytes") or st.session_state.get(
            "event_proposal_image"
        )
        if metadata.get("source_type") and source_image is not None:
            st.image(source_image, width=320)
            st.caption("AI transcription — compare with the source image before approving")
        approve_col = edit_col = save_col = discard_col = ui.actions()
        supplemental_for = st.session_state.get("manual_supplement_for")
        approve = False
        if supplemental_for is None:
            approve = approve_col.button(
                "Approve event", disabled=result.draft is None, type="primary"
            )
        save = save_col.button("Save for later", disabled=result.draft is None)
        edit = edit_col.button("Edit", type="tertiary")
        if (approve or save) and result.draft is not None:
            source = {
                "replay": IntakeSource.AI_REPLAY,
                "manual": IntakeSource.MANUAL,
            }.get(result.mode, IntakeSource.AI_LIVE)
            decision = save_reviewed_event(CONN, result.draft, source, approve=approve)
            if decision.event_id is None:
                st.warning(decision.error)
            else:
                proposal_key = metadata.get("proposal_key") or st.session_state.get(
                    "ai_proposal_key"
                )
                if proposal_key:
                    # The analyst's proposal is now a saved event; don't offer it again.
                    st.session_state.setdefault("saved_proposals", {})[proposal_key] = (
                        decision.event_id
                    )
                if result.mode != "manual":
                    st.session_state.setdefault("ai_drafts", {})[decision.event_id] = metadata
                clear_ai_state()
                st.session_state.pop("f_ai_pending", None)
                if supplemental_for is not None:
                    st.session_state.pop("manual_supplement_for")
                    st.session_state["resolve_supplement_id"] = decision.event_id
                    st.switch_page(PAGES["resolve"])
                st.session_state["event_decision"] = decision
                st.rerun()
        if edit:
            if st.session_state.get("ai_proposal_key"):
                metadata = {**metadata, "proposal_key": st.session_state["ai_proposal_key"]}
            st.session_state["form_init"] = {**values, "f_mode": "Enter manually"}
            if values.get("f_date") is None and calendar_date:
                st.session_state["form_init"]["f_date"] = calendar_date
                metadata = {
                    **metadata,
                    "origins": {**result.origins, "Date": "selected on calendar"},
                }
            st.session_state["editing_event_id"] = None
            st.session_state["editing_revision"] = None
            clear_ai_state()
            if source_image is not None:
                st.session_state["event_proposal_image"] = source_image
            st.session_state["ai_pending"] = metadata
            st.rerun()
        with discard_col.container(key="discard-proposal"):
            if st.button("Discard", type="tertiary", key="discard-new-event"):
                clear_ai_state()
                st.session_state.pop("f_ai_pending", None)
                st.switch_page(PAGES["dashboard"])


def new_event() -> None:
    ui.page_layout("focused")
    init = st.session_state.pop("form_init", None)
    if init is None:
        st.session_state.pop("ai_pending", None)
        if "f_date" not in st.session_state:
            st.session_state.pop("f_ai_pending", None)
    else:
        # Keep provenance with the handed-off form across its own widget reruns.
        st.session_state["f_ai_pending"] = st.session_state.get("ai_pending")
    if init is None and "f_date" not in st.session_state:
        init = form_values()
        st.session_state["editing_event_id"] = None
    for key, value in (init or {}).items():
        st.session_state[key] = value
    editing = st.session_state.get("editing_event_id")

    ui.page_header("Log training event", "Record what the crew physically did.")
    demo_banner()
    if st.session_state.get("manual_supplement_for"):
        if ui.action("← Resolve supplemental evidence", "manual-supplement-back"):
            st.session_state.pop("manual_supplement_for", None)
            st.switch_page(PAGES["resolve"])
    decision = st.session_state.get("event_decision")
    if decision is not None:
        if decision.error:
            st.warning(decision.error)
        elif decision.approved:
            st.success(APPROVED_STATUS)
        else:
            st.success("Saved to Review")
            st.caption(f"{DRAFT_STATUS} · Not in personnel history")
        if st.button("Open record" if decision.approved else "Open Review", type="primary"):
            open_review(decision.event_id)
        if st.button("Log another event"):
            open_form()
        return
    proposal = st.session_state.get("event_proposal")
    if proposal is not None:
        render_intake_proposal(
            proposal, metadata=st.session_state.get("event_proposal_metadata", {})
        )
        return
    mode = st.radio(
        "Entry mode",
        ["Describe / paste training record", "Upload / photograph record", "Enter manually"],
        key="f_mode",
        horizontal=True,
    )
    if mode == "Describe / paste training record":
        ai_intake()
        return
    if mode == "Upload / photograph record":
        image_intake()
        return
    if editing:
        st.info(f"Editing draft {editing}. Changes are saved when you review again.")

    with st.container(key="training-event-fields"):
        st.subheader("Event")
        a, b = st.columns(2)
        a.date_input("Date", value=None, max_value=date.today(), key="f_date")
        b.selectbox(
            "Activity type",
            list(EventType),
            index=None,
            format_func=label,
            key="f_type",
            placeholder="Select activity",
        )
        a.selectbox(
            "Training context",
            list(TrainingContext),
            index=None,
            format_func=label,
            key="f_context",
            placeholder="Select context",
        )
        b.selectbox(
            "Weapon system",
            list(weapons()),
            index=None,
            format_func=weapons().get,
            key="f_weapon",
            placeholder="Select weapon",
        )
        st.text_input("Location / unit (optional)", key="f_location")

    for i in st.session_state["f_crews"]:
        prefix = f"f_c{i}_"
        with st.container(key=f"crew-fields-{i}"):
            st.subheader(st.session_state[prefix + "name"])
            if len(st.session_state["f_crews"]) > 1:
                if st.button("Remove crew", key=prefix + "remove"):
                    change_crews(i)
            st.text_input("Crew name", key=prefix + "name")
            for col, pos in zip(st.columns(3), POSITIONS, strict=True):
                col.selectbox(
                    pos.label,
                    list(PEOPLE),
                    index=None,
                    format_func=person_text,
                    placeholder="Select a person",
                    key=prefix + pos,
                )
            st.caption("Count each launch once per crew. Do not multiply by people present.")
            st.radio(
                "Launch / firing-event count",
                ["Known", "Unknown"],
                index=None,
                horizontal=True,
                key=prefix + "known",
            )
            if st.session_state[prefix + "known"] == "Known":
                st.session_state.setdefault(prefix + "count", None)
                st.number_input(
                    "Number of physical launches",
                    min_value=1,
                    max_value=999,
                    value=None,
                    step=1,
                    key=prefix + "count",
                )
            else:
                st.session_state[prefix + "count"] = None
                if st.session_state[prefix + "known"] == "Unknown":
                    st.caption("Recorded as **Unknown**. Unknown is never zero.")
    if st.button("+ Add Crew"):
        change_crews()

    left, right, _ = st.columns([1, 1, 4])
    if right.button("Cancel"):
        st.session_state.pop("manual_supplement_for", None)
        st.session_state["editing_event_id"] = None
        st.session_state.pop("ai_pending", None)
        st.session_state.pop("f_ai_pending", None)
        st.switch_page(PAGES["dashboard"])
    if not left.button("Review event", type="primary"):
        return

    s = st.session_state
    if any(s.get(key) is None for key in ("f_date", "f_type", "f_context", "f_weapon")):
        st.warning(
            "Choose a date, activity type, training context and weapon system before review."
        )
        return
    if s["f_date"] > date.today():
        st.warning("Event date cannot be in the future.")
        return
    missing = [
        f"{s[f'f_c{i}_name']} · {pos.label}"
        for i in s["f_crews"]
        for pos in POSITIONS
        if not s.get(f"f_c{i}_{pos}")
    ]
    if missing:
        st.warning(f"Select a person for: {', '.join(missing)}.")
        return
    if any(s[f"f_c{i}_known"] is None for i in s["f_crews"]):
        st.warning("Choose whether the launch count is Known or Unknown.")
        return
    if any(s[f"f_c{i}_known"] == "Known" and s.get(f"f_c{i}_count") is None for i in s["f_crews"]):
        st.warning("Enter the number of physical launches, or choose Unknown.")
        return
    assignments = {}
    for i in s["f_crews"]:
        for pos in POSITIONS:
            assignments.setdefault(s[f"f_c{i}_{pos}"], []).append(
                f"{s[f'f_c{i}_name']} · {pos.label}"
            )
    duplicates = []
    for person_id, places in assignments.items():
        if len(places) > 1:
            times = "twice" if len(places) == 2 else f"{len(places)} times"
            duplicates.append(
                f"{PEOPLE[person_id].display_name} is assigned {times}: " + " and ".join(places)
            )
    if duplicates:
        st.warning("; ".join(duplicates))
        return
    try:
        draft = TrainingEventDraft(
            event_date=s["f_date"],
            event_type=s["f_type"],
            training_context=s["f_context"],
            weapon_system_id=s["f_weapon"],
            weapon_name=weapons()[s["f_weapon"]],
            location_unit=(s["f_location"] or "").strip() or None,
            crews=tuple(
                Crew(
                    crew_name=s[f"f_c{i}_name"].strip() or f"Launcher {i + 1}",
                    members=tuple(
                        CrewMember(person_id=s[f"f_c{i}_{pos}"], position=pos) for pos in POSITIONS
                    ),
                    physical_event_count=int(s[f"f_c{i}_count"])
                    if s[f"f_c{i}_known"] == "Known"
                    else None,
                )
                for i in s["f_crews"]
            ),
        )
    except ValidationError as exc:
        st.warning(" ".join(e["msg"].removeprefix("Value error, ") for e in exc.errors()))
        return
    if not editing:
        pending = s.get("ai_pending") or s.get("f_ai_pending") or {}
        s["event_proposal"] = IntakeResult(
            narrative=str(pending.get("observed_text", "")),
            mode=pending.get("mode", "manual"),
            model=pending.get("model"),
            draft=draft,
            form_values=form_values(draft),
            origins=pending.get("origins", {}),
        )
        s["event_proposal_metadata"] = pending
        st.rerun()
    try:
        store.update_draft(CONN, editing, draft, s["editing_revision"])
        event_id = editing
    except (store.StoreError, sqlite3.Error) as exc:
        # The draft changed or was decided elsewhere: show its current state instead of retrying.
        st.session_state["editing_event_id"] = None
        st.session_state["review_notice"] = f"Your edits were not saved: {exc}"
        open_review(editing)
    st.session_state["editing_event_id"] = None
    pending = st.session_state.pop("ai_pending", None)
    form_pending = st.session_state.pop("f_ai_pending", None)
    pending = pending or form_pending
    if pending:
        st.session_state.setdefault("ai_drafts", {})[event_id] = pending
    open_review(event_id)


def reconstruction_provenance(event: TrainingEvent) -> str | None:
    if event.superseded_by:
        return provenance_text(event.intake_source, event.status, event.superseded_by)
    if event.amends and event.status is EventStatus.DRAFT:
        return f"Correction of {event.amends}"
    if event.reconstructed_from:
        return "Reconstructed from " + ", ".join(event.reconstructed_from)
    replacement = store.live_reconstruction_for_source(CONN, event.event_id)
    if replacement is not None and replacement.amends is None:
        status = DRAFT_STATUS if replacement.status is EventStatus.DRAFT else APPROVED_STATUS
        return f"Replaced by reconstruction {replacement.event_id} ({status})"
    return None


def record_provenance(event: TrainingEvent) -> str:
    if event.amends or event.external_ref is not None:
        supplement = None
        if event.amends and event.status in (EventStatus.APPROVED, EventStatus.SUPERSEDED):
            supplement_id = next(
                (key for key in event.reconstructed_from or () if key != event.amends), None
            )
            if supplement_id is not None:
                try:
                    supplement = store.get_event(CONN, supplement_id)
                except store.StoreError:
                    pass
        return ui.training_provenance(event, supplement)
    return reconstruction_provenance(event) or ui.training_provenance(event)


def history_record_provenance(event_id: str, source: IntakeSource, fallback: str) -> str:
    if source not in (IntakeSource.MANUAL, IntakeSource.IMPORT):
        return fallback
    try:
        event = store.get_event(CONN, event_id)
    except store.StoreError:
        return fallback
    return record_provenance(event) if event.amends or event.external_ref is not None else fallback


def correction_awaiting_review(original_id: str) -> TrainingEvent | None:
    return next(
        (
            event
            for event in store.list_events(CONN, EventStatus.DRAFT, limit=-1)
            if event.amends == original_id
        ),
        None,
    )


def status_pill(status: EventStatus) -> str:
    return {
        EventStatus.DRAFT: f'<span class="bb-pill draft">{DRAFT_STATUS}</span>',
        EventStatus.APPROVED: f'<span class="bb-pill approved">{APPROVED_STATUS}</span>',
        EventStatus.REJECTED: f'<span class="bb-pill">{REJECTED_STATUS}</span>',
        EventStatus.SUPERSEDED: '<span class="bb-pill">Superseded</span>',
    }[status]


def duplicate_checkbox_key(event: TrainingEvent, event_ids: tuple[str, ...]) -> str:
    fingerprint = sha256(repr(tuple(sorted(event_ids))).encode()).hexdigest()[:12]
    return f"separate-{event.event_id}-{event.revision}-{fingerprint}"


def decide(
    action: str, event: TrainingEvent, *, acknowledged_duplicates: tuple[str, ...] = ()
) -> None:
    try:
        if action == "approve":
            store.approve_event(
                CONN,
                event.event_id,
                event.revision,
                acknowledged_duplicates=acknowledged_duplicates,
            )
        else:
            store.reject_event(CONN, event.event_id, event.revision)
    except store.PossibleDuplicateOfApproved as exc:
        st.session_state.pop(duplicate_checkbox_key(event, exc.event_ids), None)
        st.session_state["duplicate_review"] = (event.event_id, event.revision, exc.event_ids)
        st.session_state["review_event_id"] = event.event_id
        st.session_state["review_notice"] = str(exc)
        st.rerun()
    except (store.StoreError, sqlite3.Error) as exc:
        st.session_state["review_notice"] = f"Decision was not saved: {exc}"
    else:
        st.session_state.pop("duplicate_review", None)
        st.session_state["last_decided"] = event.event_id
    st.session_state["review_event_id"] = None
    st.rerun()


def review_duplicate_options(event: TrainingEvent) -> tuple[bool, tuple[str, ...]]:
    match = st.session_state.get("duplicate_review")
    if not match or match[:2] != (event.event_id, event.revision):
        return False, ()
    event_ids = tuple(match[2])
    with st.container(key="review-duplicate-options", border=True):
        st.subheader("Possible duplicate of an approved record")
        for original_id in event_ids:
            try:
                original = store.get_event(CONN, original_id)
            except store.StoreError:
                ui.compact_line(f"{original_id} is no longer available.", muted=True)
                continue
            ui.compact_line(
                f"{original_id} · {original.draft.weapon_name} · "
                f"{original.draft.event_date:%d %b %Y}"
            )
            if st.button("Use as supplemental evidence", key=f"duplicate-use-{original_id}"):
                open_resolution(original_id, origin="record", supplement_id=event.event_id)
        confirmed = st.checkbox(
            "This is a separate training event", key=duplicate_checkbox_key(event, event_ids)
        )
    return True, event_ids if confirmed else ()


def render_record_history(event: TrainingEvent, *, expanded: bool = False) -> None:
    with st.expander("Record history", expanded=expanded):
        try:
            history = store.record_history(CONN, event.event_id)
        except store.StoreError as exc:
            st.caption(str(exc))
            return
        for entry in history.entries:
            captured = (
                event if entry.event_id == event.event_id else store.get_event(CONN, entry.event_id)
            )
            tone = {
                EventStatus.APPROVED: "approved",
                EventStatus.DRAFT: "review",
                EventStatus.REJECTED: "",
                EventStatus.SUPERSEDED: "",
            }[entry.status]
            role = (
                "Correction"
                if captured.amends
                else "Supplemental evidence"
                if entry.external_ref is not None
                or entry.event_id in (event.reconstructed_from or ())
                and entry.event_id != event.amends
                else "Original record"
            )
            css = (
                "current"
                if entry.status is EventStatus.APPROVED
                else "superseded"
                if entry.status is EventStatus.SUPERSEDED
                else ""
            )
            timestamps = f"Created {ui.captured_timestamp(entry.created_at)}"
            if entry.decided_at is not None:
                timestamps += f" · Decided {ui.captured_timestamp(entry.decided_at)}"
            lines = [record_provenance(captured)]
            if entry.external_ref is not None:
                lines.append(ui.import_reference_text(entry.external_ref))
            lines.append(timestamps)
            meta = "".join(f'<div class="bb-version-meta">{escape(line)}</div>' for line in lines)
            st.markdown(
                f'<div class="bb-version {css}"><div class="bb-version-title">'
                f"{escape(role)} · {escape(entry.event_id)} "
                f"{ui.status_tag(entry.status.value.capitalize(), tone)}</div>{meta}</div>",
                unsafe_allow_html=True,
            )
            if entry.changes:
                render_field_changes(entry.changes, "Before", "After")
        st.caption(
            "Only data BlastBridge captured is shown; reviewer identity is not recorded in this "
            "demo. Superseded versions are retained as evidence and are not counted."
        )


def render_field_changes(
    changes: Sequence[store.RecordChange | ProposedChange], before: str, after: str
) -> None:
    catalog = weapons()
    rows = "".join(
        "<tr><td>"
        + escape(evidence_field_label(change.field, change.label))
        + "</td><td>"
        + ui.change_html(
            ui.evidence_display(change.field, change.before, catalog),
            ui.evidence_display(change.field, change.after, catalog),
        )
        + "</td></tr>"
        for change in changes
    )
    st.markdown(
        f'<table class="bb-change-table"><thead><tr><th>Field</th><th>{escape(before)} '
        f"&rarr; {escape(after)}</th></tr></thead><tbody>{rows}</tbody></table>",
        unsafe_allow_html=True,
    )


def render_correction_review(event: TrainingEvent) -> None:
    if event.amends is None:
        return
    supplement_id = next(
        (source_id for source_id in event.reconstructed_from or () if source_id != event.amends),
        None,
    )
    if supplement_id is None:
        st.warning("This correction is missing its supplemental record.")
        return
    st.markdown(
        ui.progress_strip_html(
            ui.resolution_progress(gap=True, evidence=True, in_review=True, approved=False)
        ),
        unsafe_allow_html=True,
    )
    ui.section_title(f"Correction of {event.amends}")
    ui.compact_line(
        f"Proposed from {event.amends} (approved original) and {supplement_id} (supplemental "
        "evidence). Approving replaces the original in history; it is kept as superseded "
        "evidence.",
        muted=True,
    )
    try:
        original = store.get_event(CONN, event.amends)
        supplement = store.get_event(CONN, supplement_id)
        proposal = prepare_correction(original, supplement)
    except (store.StoreError, ValueError) as exc:
        st.warning(str(exc))
        return
    changes = proposed_changes(original, event.draft, proposal)
    render_field_changes(
        [change for change in changes if change.before != change.after], "Before", "After"
    )


def training_crew_rows(draft: TrainingEventDraft) -> None:
    for crew in draft.crews:
        st.write(f"**{ui.markdown_text(ui.one_line(crew.crew_name))}**")
        for member in crew.members:
            st.write(f"{member.position.label} · {PEOPLE[member.person_id].display_name}")
        associations = (
            crew.physical_event_count * len(crew.members)
            if crew.physical_event_count is not None
            else None
        )
        st.caption(
            f"Physical events: {count_text(crew.physical_event_count)} · "
            f"{len(crew.members)} participants · Associations: {count_text(associations)}"
        )


def open_person_history(person_id: str) -> None:
    st.session_state["history_person_id"] = person_id
    st.session_state["people_person"] = person_id
    open_occupational_history(person_id, origin="person")


def render_affected_personnel(event: TrainingEvent) -> None:
    with ui.surface("affected-personnel"):
        ui.section_title("Affected personnel")
        ui.compact_line(
            "Each person's occupational history now uses the corrected record.", muted=True
        )
        for crew in event.draft.crews:
            for member in crew.members:
                person = PEOPLE[member.person_id]
                with st.container(
                    horizontal=True,
                    vertical_alignment="center",
                    key=f"affected-{member.person_id}",
                ):
                    ui.compact_line(
                        f"{person.display_name} · {crew.crew_name} · {member.position.label} · "
                        f"{count_text(crew.physical_event_count)}"
                    )
                    if st.button("Profile", key=f"h-{member.person_id}", type="tertiary"):
                        open_history(member.person_id)
                    if st.button(
                        "Occupational history", key=f"oh-{member.person_id}", type="tertiary"
                    ):
                        open_person_history(member.person_id)


def show_decision(event_id: str) -> None:
    try:
        event = store.get_event(CONN, event_id)
    except store.StoreError:
        st.session_state["last_decided"] = None
        return
    d = event.draft
    with st.container(key="decision-summary"):
        st.markdown(
            f"{status_pill(event.status)} &nbsp; **{escape(d.weapon_name)}** · "
            f"{d.event_date:%d %b %Y} · <small>{escape(event.event_id)}</small>",
            unsafe_allow_html=True,
        )
        if event.status is EventStatus.SUPERSEDED:
            st.caption(
                f"Replaced by approved correction {event.superseded_by}; "
                "retained as original evidence, not counted."
            )
            current = event
            while current.superseded_by:
                current = store.get_event(CONN, current.superseded_by)
            if current.event_id != event.event_id and st.button("Open current record"):
                open_review(current.event_id)
            render_record_history(event)
            return
        ui.compact_line(record_provenance(event), muted=True)
        if event.external_ref is not None:
            ui.compact_line(ui.import_reference_text(event.external_ref), muted=True)
        if event.status is not EventStatus.APPROVED:
            st.caption("This event was not added to anyone's history.")
            render_record_history(event)
            return
        if event.amends:
            st.markdown(
                ui.progress_strip_html(
                    ui.resolution_progress(gap=True, evidence=True, in_review=True, approved=True)
                ),
                unsafe_allow_html=True,
            )
            st.markdown(
                f'<div class="bb-success"><strong>Correction approved.</strong> '
                f"{escape(event.amends)} is retained as superseded evidence; history now uses "
                f"{escape(event.event_id)}.</div>",
                unsafe_allow_html=True,
            )
            missing = ui.missing_training_information(d)
            ui.compact_line(
                f"Missing information · {', '.join(missing) if missing else 'None found'}"
            )
            replacement = correction_awaiting_review(event.event_id)
            if replacement is not None:
                st.caption(f"Correction {replacement.event_id} awaiting review")
                if st.button("Open", key=f"open-correction-{replacement.event_id}"):
                    open_review(replacement.event_id)
            elif missing or related_supplements(event.event_id, evidence_sources()):
                if st.button("Resolve with supplemental evidence", type="primary"):
                    open_resolution(event.event_id, origin="record")
            render_affected_personnel(event)
            render_record_history(event, expanded=True)
            if st.session_state.get("resolve_origin") == "unit" and st.button(
                "Back to Unit Intelligence", key="decision-back-unit"
            ):
                st.switch_page(PAGES["unit"])
            return
        else:
            st.info("Approved. Each participant's history now includes this event.")
        missing = ui.missing_training_information(d)
        ui.compact_line(f"Missing information · {', '.join(missing) if missing else 'None found'}")
        replacement = correction_awaiting_review(event.event_id)
        if replacement is not None:
            st.caption(f"Correction {replacement.event_id} awaiting review")
            if st.button("Open", key=f"open-correction-{replacement.event_id}"):
                open_review(replacement.event_id)
        elif missing or related_supplements(event.event_id, evidence_sources()):
            if st.button("Resolve with supplemental evidence", type="primary"):
                open_resolution(event.event_id, origin="record")
        location = d.location_unit or "Location not recorded"
        ui.compact_line(f"{label(d.training_context)} · {location}")
        training_crew_rows(d)
        members = [m for crew in d.crews for m in crew.members]
        for start in range(0, len(members), 4):
            row = members[start : start + 4]
            for col, m in zip(st.columns(len(row)), row, strict=True):
                if col.button(f"View {PEOPLE[m.person_id].display_name}", key=f"h-{m.person_id}"):
                    open_history(m.person_id)
        render_record_history(event)


def review() -> None:
    ui.page_layout("wide" if st.session_state.get("last_decided") else "focused")
    ui.page_header(
        "Training record",
        "Nothing enters personnel history until you approve it.",
        breadcrumb=(("Review", PAGES["inbox"]), ("Training record", None)),
    )
    demo_banner()
    notice = st.session_state.pop("review_notice", None)
    if notice:
        st.warning(ui.markdown_text(ui.one_line(notice)))
    decided = st.session_state.get("last_decided")
    if decided:
        show_decision(decided)
        st.page_link(PAGES["inbox"], label="Back to Review")
        return

    drafts = store.list_events(CONN, EventStatus.DRAFT, limit=50)
    event_id = st.session_state.get("review_event_id")
    if event_id is None:
        if not drafts:
            if not decided:
                st.info("Nothing waiting for review")
                st.caption(
                    "Drafts you save for later and reconstructed records awaiting approval "
                    "will appear here."
                )
            if st.button("+ Record Training Event", type="primary"):
                open_form()
            return
        event_id = st.selectbox(
            "Draft to review",
            [e.event_id for e in drafts],
            format_func=lambda i: next(
                f"{e.draft.weapon_name} · {e.draft.event_date:%d %b %Y} · {i}"
                for e in drafts
                if e.event_id == i
            ),
        )
    try:
        event = store.get_event(CONN, event_id)
    except store.StoreError:
        st.session_state["review_event_id"] = None
        st.session_state["review_notice"] = f"Event {event_id} no longer exists."
        st.rerun()
    if event.status is not EventStatus.DRAFT:
        # Decided elsewhere (another session or tab): show the outcome, not a stale draft.
        st.session_state["review_event_id"] = None
        st.session_state["last_decided"] = event.event_id
        st.rerun()
    d = event.draft
    shown = st.session_state.get("review_shown")
    if shown and shown[0] == event.event_id and shown[1] != event.revision:
        st.warning("This draft changed since you opened it. Check the updated details below.")
    st.session_state["review_shown"] = (event.event_id, event.revision)

    st.markdown(
        f"{status_pill(event.status)} &nbsp; <small>{escape(event.event_id)}</small>",
        unsafe_allow_html=True,
    )
    ui.compact_line(record_provenance(event), muted=True)
    st.write("")

    metadata = st.session_state.get("ai_drafts", {}).get(event.event_id)
    if event.intake_source is not IntakeSource.MANUAL and event.status is EventStatus.DRAFT:
        st.info(f"{DRAFT_STATUS}. Not in personnel history.")
    if metadata:
        show_ai_metadata(metadata)
        with st.expander("Field origins"):
            st.dataframe(
                [{"Field": key, "Origin": value} for key, value in metadata["origins"].items()],
                hide_index=True,
            )

    if event.external_ref is not None:
        ui.compact_line(ui.import_reference_text(event.external_ref), muted=True)
    render_correction_review(event)
    duplicate_blocked, acknowledged_duplicates = review_duplicate_options(event)

    known_links = sum(
        c.physical_event_count * len(c.members)
        for c in d.crews
        if c.physical_event_count is not None
    )
    unknown_people = sum(len(c.members) for c in d.crews if c.physical_event_count is None)
    with st.container(key="approval-summary"):
        st.subheader("What approval will record")
        a, b, c, links = st.columns(4)
        a.metric("Crews", len(d.crews))
        b.metric("Unique participants", d.participant_count)
        c.metric("Physical events (launches)", count_text(d.physical_event_count))
        links.metric(
            "Participant-event associations",
            str(known_links) if d.unknown_crew_count < len(d.crews) else "Unknown",
        )
        if unknown_people:
            links.caption(f"+ {unknown_people} people with unknown count")
        training_crew_rows(d)
        st.caption(
            "Launches are counted once per crew; associations link people to those launches "
            "and are not additional launches. When a crew's count is unknown, that crew's "
            "associations are unknown, never zero."
            + (
                f" The known crews' total is {known_links} associations across "
                f"{d.known_physical_event_count} physical launches."
                if d.unknown_crew_count < len(d.crews)
                else ""
            )
        )

    with st.container(key="review-event-fields"):
        st.subheader("Event")
        a, b, c = st.columns(3)
        with a:
            field("Date", f"{d.event_date:%d %b %Y}")
            field("Activity", label(d.event_type))
        with b:
            field("Weapon system", d.weapon_name)
            field("Training context", label(d.training_context))
        with c:
            field("Location / unit", d.location_unit or "Not recorded")

    # Keys carry the revision on screen: a click made on an older revision does not fire here.
    key = f"{event.event_id}-r{event.revision}"
    a, b, c, _ = st.columns([1.65, 1, 1, 2.65])
    approval_label = "Approve correction" if event.amends else "Approve"
    if a.button(
        approval_label,
        type="primary",
        key=f"approve-{key}",
        disabled=duplicate_blocked and not acknowledged_duplicates,
    ):
        decide("approve", event, acknowledged_duplicates=acknowledged_duplicates)
    if b.button("Edit", key=f"edit-{key}"):
        open_form(event)
    with c.container(key=f"reject-action-{key}"):
        if st.button("Reject draft", key=f"reject-{key}"):
            decide("reject", event)
    render_record_history(event)


def followup_card(result: FollowUp) -> None:
    if result.state is FollowUpState.URGENT_EVALUATION_RECOMMENDED:
        st.error(result.headline)
    elif result.state is FollowUpState.FOLLOW_UP_SUGGESTED:
        with st.container(border=True):
            st.markdown(
                f'<span class="bb-pill medical">{escape(result.headline)}</span>',
                unsafe_allow_html=True,
            )
    else:
        st.caption(result.headline)
    for sentence in result.missing:
        st.caption(sentence)
    st.write(result.explanation)


def official_resources() -> None:
    for source in SOURCES:
        st.markdown(f"[{source.title}]({source.url})")
        st.caption(f"{source.publisher} · {source.version}")
        st.write(source.use)
        st.caption(source.verification)
    st.caption(GOVERNANCE_NOTE)


def linked_event_text(event_id: str | None) -> str:
    if event_id is None:
        return "No linked event"
    try:
        event = store.get_event(CONN, event_id)
    except store.StoreError:
        return event_id
    return f"{event.draft.event_date:%d %b %Y} · {event.draft.weapon_name} · {event_id}"


def report_fields(report: SymptomReportDraft) -> None:
    st.write(f"{PEOPLE[report.person_id].display_name} · {report.person_id}")
    st.write(f"Report date: {report.report_date:%d %b %Y}")
    st.write(f"Linked event: {linked_event_text(report.event_id)}")
    st.write(report.temporal_relationship.label)
    st.write("Symptoms: " + (", ".join(item.label for item in report.symptoms) or "None recorded"))
    if report.danger_signs:
        st.write("Danger signs: " + "; ".join(item.label for item in report.danger_signs))
    else:
        st.caption("Danger signs: None recorded")
    st.write(f"Persistence: {report.persistence.label}")
    st.write(f"Functional impact: {report.functional_impact.label}")
    st.write(f"Source: {report.source.label}")
    st.write(f"Note: {report.note or 'Not recorded'}")


def clear_symptom_state() -> None:
    for key in list(st.session_state):
        if key.startswith("sym_"):
            del st.session_state[key]


def symptom_form(person_id: str) -> None:
    s = st.session_state
    if s.get("sym_person") != person_id:
        clear_symptom_state()
    notice = s.pop("sym_notice", None)
    if notice:
        st.info(notice)
    if not s.get("sym_open"):
        return
    if s.get("sym_ai_proposal"):
        st.info("AI-assisted proposal — review before confirming")
        if s.get("sym_ai_prefilled"):
            st.caption(
                "Pre-filled from the AI-assisted proposal: "
                + ", ".join(s["sym_ai_prefilled"])
                + "; confirm each before saving"
            )
        if s.get("sym_ai_danger_signs"):
            st.caption(
                "The AI-assisted proposal mentioned possible danger signs ("
                + ", ".join(s["sym_ai_danger_signs"])
                + "). Tick them only if the person reported them."
            )
    st.caption(BOUNDARY_NOTE)
    pending = s.get("sym_review")
    if pending is not None:
        with st.container(border=True):
            st.subheader("Review report")
            report_fields(pending)
            if pending.note:
                st.caption(NOTE_RULE_CAPTION)
            followup_card(evaluate(pending))
            confirm, edit, discard = st.columns(3)
            if confirm.button("Confirm", key="sym_confirm"):
                try:
                    store.confirm_symptom_report(CONN, pending)
                except (store.StoreError, sqlite3.Error) as exc:
                    st.warning(f"Could not confirm report: {exc}")
                else:
                    clear_symptom_state()
                    s["sym_person"] = person_id
                    s["sym_notice"] = "Report confirmed."
                    st.rerun()
            if edit.button("Edit", key="sym_edit"):
                s["sym_restore"] = s["sym_values"]
                del s["sym_review"]
                st.rerun()
            if discard.button("Discard", key="sym_discard"):
                clear_symptom_state()
                st.rerun()
        return

    for key, value in s.pop("sym_restore", {}).items():
        s[key] = value
    entries = store.member_history(CONN, person_id)
    by_id = {entry.event_id: entry for entry in entries}
    with st.container(border=True):
        st.subheader("Log Symptom Report")
        event_id = st.selectbox(
            "Linked event (optional)",
            [None, *by_id],
            key="sym_w_event",
            format_func=lambda value: (
                "No linked event"
                if value is None
                else (
                    f"{by_id[value].event_date:%d %b %Y} · {by_id[value].weapon_name} · "
                    f"{by_id[value].position.label}"
                )
            ),
        )
        relationships = [
            TemporalRelationship.AFTER_RECORDED_EVENT
            if event_id
            else TemporalRelationship.NOT_LINKED_TO_EVENT,
            TemporalRelationship.RELATIONSHIP_UNKNOWN,
        ]
        if s.get("sym_w_relationship") not in relationships:
            s["sym_w_relationship"] = None
        relationship = st.radio(
            "Temporal relationship",
            relationships,
            index=None,
            format_func=lambda value: value.label,
            key="sym_w_relationship",
        )
        if s.get("sym_ai_needs_date"):
            report_date = st.date_input(
                "Report date", value=None, max_value=date.today(), key="sym_w_date"
            )
            if report_date is None:
                st.caption("Report date was not stated — choose the date before reviewing.")
        else:
            report_date = st.date_input("Report date", max_value=date.today(), key="sym_w_date")
        st.write(SYMPTOM_LIST_LABEL)
        symptoms = tuple(
            item for item in Symptom if st.checkbox(item.label, key=f"sym_w_s_{item.value}")
        )
        with st.container(border=True):
            st.write(DANGER_SIGN_LABEL)
            danger_signs = tuple(
                item for item in DangerSign if st.checkbox(item.label, key=f"sym_w_d_{item.value}")
            )
        persistence = st.radio(
            "Persistence",
            list(Persistence),
            index=None,
            format_func=lambda value: value.label,
            key="sym_w_persistence",
        )
        impact = st.radio(
            "Functional impact",
            list(FunctionalImpact),
            index=None,
            format_func=lambda value: value.label,
            key="sym_w_impact",
        )
        source = st.radio(
            "Source",
            list(SymptomSource),
            index=None,
            format_func=lambda value: value.label,
            key="sym_w_source",
        )
        note = st.text_area("Note (optional)", max_chars=500, key="sym_w_note")
        st.caption(NOTE_RULE_CAPTION)
        if st.button("Discard", key="sym_form_discard"):
            clear_symptom_state()
            st.rerun()
        if not st.button("Review report", key="sym_form_review"):
            return
        if report_date is None:
            st.warning("Choose the report date.")
            return
        if any(value is None for value in (relationship, persistence, impact, source)):
            st.warning(
                "Choose temporal relationship, persistence, functional impact and "
                "source explicitly."
            )
            return
        if report_date > date.today():
            st.warning("Report date cannot be in the future.")
            return
        if (
            relationship is TemporalRelationship.AFTER_RECORDED_EVENT
            and event_id
            and report_date < by_id[event_id].event_date
        ):
            st.warning("A report after a recorded event cannot predate that event.")
            return
        try:
            pending = SymptomReportDraft(
                person_id=person_id,
                event_id=event_id,
                report_date=report_date,
                source=source,
                symptoms=symptoms,
                danger_signs=danger_signs,
                note=note,
                temporal_relationship=relationship,
                persistence=persistence,
                functional_impact=impact,
            )
        except ValidationError as exc:
            st.warning(" ".join(e["msg"].removeprefix("Value error, ") for e in exc.errors()))
            return
        s["sym_values"] = {key: value for key, value in s.items() if key.startswith("sym_w_")}
        s["sym_review"] = pending
        st.rerun()


def followup_list(key: str) -> None:
    reports = [
        report
        for report in store.list_symptom_reports(CONN)
        if report.draft.report_date <= ANALYSIS_AS_OF
        and evaluate(report.draft).state is not FollowUpState.NO_FOLLOWUP_RULE_TRIGGERED
    ]
    reports.sort(
        key=lambda report: (
            evaluate(report.draft).state is FollowUpState.URGENT_EVALUATION_RECOMMENDED,
            report.draft.report_date,
            report.confirmed_at,
        ),
        reverse=True,
    )
    if not reports:
        st.write(EMPTY_FOLLOWUP)
        st.caption(ABSENCE_NOTE)
    for report in reports:
        result = evaluate(report.draft)
        urgent = result.state is FollowUpState.URGENT_EVALUATION_RECOMMENDED
        if ui.row(
            PEOPLE[report.draft.person_id].display_name,
            f"{report.draft.report_date.day} {report.draft.report_date:%B}",
            state=(
                "Urgent medical evaluation recommended"
                if urgent
                else "Medical follow-up recommended"
            ),
            tone="urgent" if urgent else "followup",
            key=f"{key}-{report.report_id}",
            avatar=True,
        ):
            open_history(report.draft.person_id)
        with st.expander("Report details"):
            report_fields(report.draft)
            followup_card(result)


def guidance_resources() -> None:
    official_resources()
    st.caption(BOUNDARY_NOTE)
    st.caption(PRIVACY_NOTE)


def followup() -> None:
    ui.page_layout("focused")
    ui.page_header("Follow-up", f"Confirmed symptom reports · {ANALYSIS_AS_OF:%d %b %Y}")
    demo_banner()
    followup_list("followup")
    with st.expander("Official resources"):
        guidance_resources()


def evidence_sources() -> list[TrainingEvent]:
    return [
        *store.list_events(CONN, EventStatus.DRAFT, limit=-1),
        *store.list_events(CONN, EventStatus.APPROVED, limit=-1),
    ]


def related_supplements(
    original_id: str, sources: Sequence[TrainingEvent]
) -> dict[str, SharedEventCandidate]:
    eligible = {
        source.event_id
        for source in sources
        if source.status is EventStatus.DRAFT and not (source.amends or source.reconstructed_from)
    }
    related = {}
    for candidate in possible_shared_events(sources):
        if original_id in candidate.source_ids:
            first, second = candidate.source_ids
            supplement_id = second if first == original_id else first
            if supplement_id in eligible:
                related[supplement_id] = candidate
    return related


def go_back_from_resolution(original_id: str) -> None:
    state = st.session_state
    origin = state.get("resolve_origin")
    if origin == "unit":
        st.switch_page(PAGES["unit"])
    elif origin == "person":
        st.switch_page(PAGES["person"])
    elif origin == "record":
        open_review(state.get("resolve_return_record") or original_id)
    else:
        st.switch_page(PAGES["inbox"])


def correction_choice_key(
    original: TrainingEvent, supplement: TrainingEvent, field_name: str
) -> str:
    return (
        f"correction-choice-{original.event_id}-{original.revision}-"
        f"{supplement.event_id}-{supplement.revision}-{field_name}"
    )


def correction_view(
    original: TrainingEvent,
    supplement: TrainingEvent,
    proposal: EvidenceReconstructionProposal,
) -> tuple[EvidenceReconstructionProposal, str | None, TrainingEventDraft | None, dict[str, Any]]:
    """Apply the reviewer's recorded choices and decide whether a draft can be created."""
    for item in proposal.fields:
        if not item.options:
            continue
        choice = st.session_state.get(correction_choice_key(original, supplement, item.field))
        if choice in {option.key for option in item.options}:
            proposal = resolve(proposal, item.field, choice)
    reason = correction_block_reason(proposal, original, supplement)
    replacement = store.live_reconstruction_for_source(CONN, supplement.event_id)
    if replacement is not None:
        reason = f"Supplemental record is already used by {replacement.event_id}."
    draft = None
    if reason is None:
        try:
            draft = to_draft(proposal)
        except ValidationError as exc:
            reason = " ".join(item["msg"] for item in exc.errors())
    changes = (
        {change.field: change for change in proposed_changes(original, draft, proposal)}
        if draft is not None
        else {}
    )
    return proposal, reason, draft, changes


def render_correction_comparison(
    original: TrainingEvent,
    supplement: TrainingEvent,
    proposal: EvidenceReconstructionProposal,
    candidate: SharedEventCandidate,
    reason: str | None,
    draft: TrainingEventDraft | None,
    changes: dict[str, Any],
) -> None:
    source_labels = {
        event.event_id: event.external_ref.source_system if event.external_ref else event.event_id
        for event in (original, supplement)
    }
    catalog = weapons()
    comparison = proposal.comparison
    comparison_rows = {row.field: row for row in comparison.rows}
    swapped = comparison.source_ids[0] != original.event_id
    rows = []
    for item in proposal.fields:
        row = comparison_rows[item.field]
        before, supplemental = (row.value_b, row.value_a) if swapped else (row.value_a, row.value_b)
        change = changes.get(item.field)
        proposed_value = change.after if change else item.value
        pending = item.state == "UNRESOLVED"
        if pending:
            tag, tone = "Conflict: choose", "unresolved"
        elif item.state == "HUMAN_RESOLVED":
            tag, tone = "Chosen by reviewer", "review"
        elif item.value is None:
            tag, tone = "Still Unknown", "unknown"
        elif (change and change.kind == "ADDED") or (
            before is None and item.field.startswith(("crew:", "member:"))
        ):
            tag, tone = "Added", "review"
        elif before is None:
            evidence = ", ".join(source_labels[key] for key in item.contributing_source_ids)
            tag, tone = f"Documented by {evidence}", "approved"
        else:
            tag, tone = "Unchanged", ""
        rows.append((item, before, supplemental, proposed_value, pending, tag, tone))
    documented = sum(tag.startswith("Documented") for *_, tag, _ in rows)
    conflicts = sum(pending for *_, pending, _, _ in rows)
    unknown = sum(tag == "Still Unknown" for *_, tag, _ in rows)
    with ui.surface("resolve-proposal"), st.container(key="resolve-comparison"):

        def unchanged_toggle() -> None:
            st.checkbox("Show unchanged fields", key=f"resolution-unchanged-{original.event_id}")

        ui.section_title("Proposed correction", action=unchanged_toggle)
        st.markdown(
            '<div class="bb-summary-line">'
            f"<strong>{documented}</strong> {'field' if documented == 1 else 'fields'} documented"
            f" by supplemental evidence · <strong>{conflicts}</strong> "
            f"{'conflict' if conflicts == 1 else 'conflicts'} awaiting a reviewer's choice · "
            f"<strong>{unknown}</strong> still Unknown · a proposal only until a reviewer "
            "approves</div>",
            unsafe_allow_html=True,
        )
        show_unchanged = st.session_state.get(f"resolution-unchanged-{original.event_id}", False)
        widths = [1.5, 1, 1, 1.25, 1.45]
        head = st.columns(widths)
        for column, heading in zip(
            head, ("Field", "Original", "Supplemental", "Proposed", "Support"), strict=True
        ):
            with column:
                st.markdown(f'<div class="bb-table-head">{heading}</div>', unsafe_allow_html=True)
        for index, (item, before, supplemental, proposed_value, pending, tag, tone) in enumerate(
            rows
        ):
            if (
                not show_unchanged
                and not item.options
                and proposed_value is not None
                and before == proposed_value
            ):
                continue
            before_text = ui.evidence_display(item.field, before, catalog)
            with st.container(key=f"resolve-field-{index}"):
                cols = st.columns(widths, vertical_alignment="center")
                with cols[0]:
                    ui.compact_line(evidence_field_label(item.field, item.label))
                with cols[1]:
                    ui.compact_line(before_text)
                with cols[2]:
                    ui.compact_line(ui.evidence_display(item.field, supplemental, catalog))
                with cols[3]:
                    if pending:
                        ui.compact_line("Choose a source", muted=True)
                    else:
                        st.markdown(
                            ui.change_html(
                                before_text,
                                ui.evidence_display(item.field, proposed_value, catalog),
                            ),
                            unsafe_allow_html=True,
                        )
                with cols[4]:
                    st.markdown(ui.status_tag(tag, tone), unsafe_allow_html=True)
                if item.options:
                    options = {
                        option.key: (
                            "Keep Unknown"
                            if option.key == "unknown"
                            else (
                                f"{source_labels[option.key]} · "
                                f"{ui.evidence_display(item.field, option.value, catalog)}"
                            )
                        )
                        for option in item.options
                    }
                    st.radio(
                        "Reviewer's choice for "
                        + ui.markdown_text(evidence_field_label(item.field, item.label)),
                        tuple(options),
                        index=None,
                        format_func=lambda choice, labels=options: ui.markdown_text(labels[choice]),
                        key=correction_choice_key(original, supplement, item.field),
                        horizontal=True,
                    )
        with st.expander("Evidence map — sources to fields"):
            render_source_comparison(
                comparison,
                candidate,
                None,
                {person_id: person.display_name for person_id, person in PEOPLE.items()},
                catalog,
            )
        if reason:
            st.warning(reason)
        correction_key = (
            f"create-correction-{original.event_id}-{original.revision}-"
            f"{supplement.event_id}-{supplement.revision}"
        )
        with st.container(horizontal=True, vertical_alignment="center", key="resolve-create"):
            ui.compact_line(
                "Creates a correction draft only. The approved record is unchanged until a "
                "reviewer approves it in Review.",
                muted=True,
            )
            create = st.button(
                "Create correction draft",
                key=correction_key,
                type="primary",
                disabled=reason is not None or draft is None,
            )
        if create:
            if reason is not None or draft is None:
                return
            try:
                event_id = store.save_correction_draft(
                    CONN,
                    original_id=original.event_id,
                    supplement_id=supplement.event_id,
                    supplement_revision=supplement.revision,
                    draft=draft,
                )
            except (store.StoreError, sqlite3.Error) as exc:
                st.error(ui.markdown_text(ui.one_line(exc)))
            else:
                open_review(event_id)


def resolve_record_card(original: TrainingEvent) -> None:
    data = original.draft
    missing = ui.missing_training_information(data)
    with ui.surface("resolve-original"):
        ui.section_title(f"Original record · {original.event_id}")
        st.markdown(
            ui.status_tag(original.status.value.capitalize(), "approved")
            + " "
            + "".join(ui.status_tag(item, "unknown") + " " for item in missing),
            unsafe_allow_html=True,
        )
        ui.field_grid(
            (
                ("Weapon", data.weapon_name),
                ("Date", f"{data.event_date:%d %b %Y}"),
                ("Activity", label(data.event_type)),
                ("Training context", label(data.training_context)),
                ("Location", data.location_unit or "Unknown"),
                ("Participants", crew_names(original)),
            )
        )
        ui.compact_line(record_provenance(original), muted=True)


def resolve_evidence() -> None:
    ui.page_layout("wide")
    state = st.session_state
    original_id = state.get("resolve_original_id")
    back = {
        "unit": "Unit Intelligence",
        "person": "Person",
        "record": "Training record",
    }.get(state.get("resolve_origin"), "Review")
    original = None
    if original_id:
        try:
            original = store.get_event(CONN, original_id)
        except store.StoreError as exc:
            st.warning(str(exc))
            return
    subtitle = (
        f"{original.draft.weapon_name} · {original.draft.event_date:%d %b %Y} · "
        f"{label(original.draft.training_context)}"
        if original is not None
        else None
    )
    ui.page_header(
        "Resolve documentation gap",
        subtitle,
        eyebrow="Evidence review",
        breadcrumb=(
            ((back, lambda: go_back_from_resolution(original_id)), (original_id, None))
            if original_id
            else (("Review", PAGES["inbox"]),)
        ),
    )
    with st.container(key="resolve-workspace"):
        if original is None:
            st.caption("Open an approved training record to begin.")
            st.page_link(PAGES["inbox"], label="Back to Review")
            return
        data = original.draft
        missing = ui.missing_training_information(data)
        if original.status is not EventStatus.APPROVED:
            approved = original.status is EventStatus.SUPERSEDED and original.superseded_by
            if approved:
                st.markdown(
                    ui.progress_strip_html(
                        ui.resolution_progress(
                            gap=True,
                            evidence=True,
                            in_review=True,
                            approved=True,
                        )
                    ),
                    unsafe_allow_html=True,
                )
            st.warning(
                f"{original.event_id} is no longer the approved record"
                + (f"; history now uses {original.superseded_by}." if approved else ".")
            )
            if st.button("Open record", type="primary"):
                open_review(original.superseded_by or original_id)
            return
        existing = correction_awaiting_review(original_id)
        sources = evidence_sources()
        by_id = {source.event_id: source for source in sources}
        related = related_supplements(original_id, sources)
        selected = state.get("resolve_supplement_id")
        if selected not in related and len(related) == 1:
            selected = next(iter(related))
            state["resolve_supplement_id"] = selected
        view = None
        if existing is None and selected in related:
            try:
                proposal = prepare_correction(original, by_id[selected])
            except ValueError as exc:
                st.warning(str(exc))
            else:
                view = correction_view(original, by_id[selected], proposal)
        st.markdown(
            ui.progress_strip_html(
                ui.resolution_progress(
                    gap=bool(missing or related),
                    evidence=existing is not None or selected in related,
                    in_review=existing is not None,
                    approved=False,
                )
            ),
            unsafe_allow_html=True,
        )
        with ui.layout_columns("resolve", (0.5, 0.5)) as (left, right):
            with left:
                resolve_record_card(original)
            with right, ui.surface("resolve-evidence"):
                ui.section_title("Supplemental evidence")
                if existing is not None:
                    st.info(f"Correction {existing.event_id} is awaiting human review.")
                    if st.button("Open correction draft", type="primary"):
                        open_review(existing.event_id)
                elif not related:
                    ui.compact_line(
                        "No related supplemental records are awaiting review. Import records "
                        "from another system or record the supplemental event.",
                        muted=True,
                    )
                    with st.container(horizontal=True):
                        if st.button("Import external records", type="primary"):
                            open_import(from_resolution=True)
                        if st.button("Record supplemental event"):
                            open_form(
                                on_date=data.event_date,
                                mode="Enter manually",
                                supplemental_for=original_id,
                            )
                else:
                    for supplement_id in related:
                        source = by_id[supplement_id]
                        ref = source.external_ref
                        detail = (
                            ui.import_reference_text(ref)
                            if ref
                            else short_provenance(source.intake_source, source.status)
                        )
                        chosen = supplement_id == selected
                        if ui.row(
                            f"{supplement_id} · {source.draft.weapon_name} · {crew_names(source)}",
                            detail,
                            state="Selected" if chosen else "Compare",
                            tone="green" if chosen else "gray",
                            key=f"resolve-supplement-{supplement_id}",
                        ):
                            state["resolve_supplement_id"] = supplement_id
                            st.rerun()
                    if selected not in related:
                        ui.compact_line(
                            "Select a supplemental record to compare it with the original.",
                            muted=True,
                        )
                    ui.compact_line(
                        "Draft · not part of any history until a reviewer approves a correction.",
                        muted=True,
                    )
        if existing is None and view is not None and selected in related:
            proposal, reason, draft, changes = view
            render_correction_comparison(
                original, by_id[selected], proposal, related[selected], reason, draft, changes
            )


def capture_import_file() -> None:
    upload = st.session_state.get("external-csv-file")
    st.session_state["external_import_input"] = (upload.name, upload.getvalue()) if upload else None
    st.session_state.pop("external_import_results", None)


IMPORT_STATUS = {
    "ready": ("Ready for review", "approved"),
    "needs_attention": ("Needs attention", "followup"),
    "already_imported": ("Already imported", ""),
}


def render_import_record(
    record: ImportRecord, values: Mapping[int, Mapping[str, str]], index: int
) -> None:
    title, tone = IMPORT_STATUS[record.status]
    rows = ", ".join(str(row) for row in record.rows)
    with st.container(key=f"import-record-{record.status}-{index}"):
        tags = ui.status_tag(title, tone) + "".join(
            " " + ui.status_tag(f"Unknown: {field}", "unknown") for field in record.unknown_fields
        )
        st.markdown(tags, unsafe_allow_html=True)
        summary = f"{record.source_system} · {record.external_record_id}"
        if record.draft:
            data = record.draft
            crews = ", ".join(crew.crew_name for crew in data.crews)
            summary += f" · {data.event_date:%d %b %Y} · {data.weapon_name} · {crews}"
        ui.compact_line(summary)
        ui.compact_line(f"CSV rows {rows}", muted=True)
        for item in record.findings:
            ui.compact_line(ui.import_finding_text(item, values))
        for event_id, status, _ in record.related:
            if event_id != record.existing_event_id:
                ui.compact_line(
                    f"Possible same event as {event_id} · {status.value}",
                    muted=True,
                )


def render_import_results(
    records: Sequence[ImportRecord], results: Sequence[tuple[str, str, str]]
) -> None:
    by_key = {record.external_key: record for record in records}
    state = st.session_state
    resolving = state.get("resolve_original_id") if state.get("import_from_resolution") else None
    with ui.surface("import-results"):
        ui.section_title("Review drafts created")
        for external_key, outcome, detail in results:
            if outcome != "created":
                continue
            record = by_key[external_key]
            if resolving and any(
                original_id == resolving and status is EventStatus.APPROVED
                for original_id, status, _ in record.related
            ):
                st.markdown(
                    f'<div class="bb-success"><strong>Supplemental evidence received.</strong> '
                    f"{escape(record.external_record_id)} is now draft {escape(detail)} and may "
                    f"document the gap in {escape(resolving)}.</div>",
                    unsafe_allow_html=True,
                )
                if st.button(
                    f"Continue resolving {resolving}",
                    key=f"import-continue-{detail}",
                    type="primary",
                ):
                    state["resolve_supplement_id"] = detail
                    st.switch_page(PAGES["resolve"])
        for external_key, outcome, detail in results:
            record = by_key[external_key]
            with st.container(
                horizontal=True, vertical_alignment="center", key=f"import-result-{external_key}"
            ):
                if outcome == "failed":
                    st.error(
                        ui.markdown_text(ui.one_line(f"{record.external_record_id} · {detail}"))
                    )
                    continue
                event_id = detail
                status = "Draft created" if outcome == "created" else "Already imported"
                ui.compact_line(f"{status} · {record.external_record_id} · {event_id}")
                if st.button("Open in Review", key=f"import-open-{event_id}", type="tertiary"):
                    open_review(event_id)
                for original_id, record_status, _ in record.related:
                    if record_status is EventStatus.APPROVED and st.button(
                        f"Resolve {original_id}",
                        key=f"import-resolve-{event_id}-{original_id}",
                        type="tertiary",
                    ):
                        if (
                            state.get("import_from_resolution")
                            and state.get("resolve_original_id") == original_id
                        ):
                            state["resolve_supplement_id"] = event_id
                            st.switch_page(PAGES["resolve"])
                        open_resolution(original_id, origin="review", supplement_id=event_id)


def import_external_records() -> None:
    ui.page_layout("wide")
    state = st.session_state
    from_resolution = state.get("import_from_resolution", False)
    back = (
        f"Resolve {state.get('resolve_original_id')}"
        if from_resolution and state.get("resolve_original_id")
        else "Review"
    )
    target = PAGES["resolve" if from_resolution else "inbox"]
    ui.page_header(
        "Import external records",
        "Structured training records from another system become review drafts. "
        "Nothing is approved here.",
        breadcrumb=((back, lambda: st.switch_page(target)), ("Import", None)),
        eyebrow="External records",
    )
    selection = state.get("external_import_input")
    preview = None
    if selection is not None:
        file_name, data = selection
        preview = parse_import(
            data,
            file_name,
            people=tuple(PEOPLE.values()),
            catalog=load_weapon_catalog(ROOT / "data/reference/weapons.json"),
            existing=evidence_sources(),
            today=date.today(),
            conn=CONN,
        )
    with st.container(key="import-workspace"):
        with ui.layout_columns("import", (0.4, 0.6)) as (left, right):
            with left, ui.surface("import-file"):
                ui.section_title("Select file")
                st.file_uploader(
                    "Training records CSV",
                    type=("csv",),
                    key="external-csv-file",
                    on_change=capture_import_file,
                    # Matches the import limit so the label agrees; parse_import still checks.
                    max_upload_size=max(1, round(MAX_BYTES / 1_000_000)),
                )
                if st.button("Use fictional sample file"):
                    sample = ROOT / "docs/demo/sample-external-training-records.csv"
                    state["external_import_input"] = (sample.name, sample.read_bytes())
                    state.pop("external_import_results", None)
                    st.rerun()
                max_mb = MAX_BYTES / 1_000_000
                ui.compact_line(
                    f"Schema {SCHEMA} v{SCHEMA_VERSION} · CSV up to {max_mb:g} MB / "
                    f"{MAX_ROWS} rows",
                    muted=True,
                )
                with st.expander("Required CSV header"):
                    st.code(",".join(HEADER), language="text")
            with right, ui.surface("import-summary"):
                ui.section_title("Import preview")
                if preview is None:
                    ui.compact_line(
                        "Choose a CSV file or the fictional sample to preview it before any "
                        "draft is created.",
                        muted=True,
                    )
                else:
                    counts = {
                        status: sum(record.status == status for record in preview.records)
                        for status in IMPORT_STATUS
                    }
                    tiles = (
                        ("Records received", len(preview.records)),
                        ("Ready for review", counts["ready"]),
                        ("Needs attention", counts["needs_attention"]),
                        ("Already imported", counts["already_imported"]),
                    )
                    cards = "".join(
                        ui.summary_tile_html(title, str(value), "") for title, value in tiles
                    )
                    st.markdown(
                        f'<div class="bb-history-tiles">{cards}</div>', unsafe_allow_html=True
                    )
                    sources = ", ".join(
                        sorted({record.source_system for record in preview.records})
                    )
                    ui.compact_line(
                        f"Source {sources or 'External CSV'} · {preview.file_name} · "
                        f"SHA-256 {preview.file_sha256[:12]}",
                        muted=True,
                    )
                    for finding in preview.file_findings:
                        prefix = f"Row {finding.row} · " if finding.row is not None else ""
                        st.warning(prefix + finding.message)
        if preview is None:
            return
        saved = state.get("external_import_results")
        if saved and saved[0] == preview.file_sha256:
            render_import_results(preview.records, saved[1])
        has_record_findings = any(record.findings for record in preview.records)
        values = ui.import_row_values(selection[1]) if has_record_findings and selection else {}
        ready = sum(record.status == "ready" for record in preview.records)
        with ui.surface("import-records"):

            def create_action() -> None:
                if st.button(
                    f"Create {ready} review {'draft' if ready == 1 else 'drafts'}",
                    type="primary",
                    disabled=not ready,
                    key="import-create-drafts",
                ):
                    try:
                        results = commit_import(CONN, preview)
                    except (store.StoreError, sqlite3.Error) as exc:
                        st.error(str(exc))
                    else:
                        state["external_import_results"] = (preview.file_sha256, results)
                        st.rerun()

            ui.section_title("Records", action=create_action)
            ui.compact_line(
                "Only records ready for review become drafts. Imported drafts need human approval "
                "before they enter any history.",
                muted=True,
            )
            for status, (title, tone) in IMPORT_STATUS.items():
                group = [record for record in preview.records if record.status == status]
                if not group:
                    continue
                st.markdown(
                    f'<div class="bb-group-title">{escape(title)} '
                    f"{ui.status_tag(str(len(group)), tone)}</div>",
                    unsafe_allow_html=True,
                )
                for record in group:
                    render_import_record(record, values, preview.records.index(record))


def inbox() -> None:
    ui.page_layout("wide")

    def review_actions() -> None:
        if st.button("Import external records", type="primary"):
            open_import()

    ui.page_header(
        "Review",
        "Drafts and follow-up waiting on a human decision",
        actions=review_actions,
        eyebrow="Work queue",
    )
    training, guidance = st.tabs(["Training drafts", "Follow-up"])
    with training:
        drafts = store.list_events(CONN, EventStatus.DRAFT, limit=-1)
        if not drafts:
            ui.empty_state()
        else:
            st.caption(
                f"{len(drafts)} training {'draft' if len(drafts) == 1 else 'drafts'} awaiting "
                "human approval. Nothing enters personnel history until it is approved."
            )
            with st.container(key="review-queue"):
                st.markdown(ui.REVIEW_QUEUE_HEADER_HTML, unsafe_allow_html=True)
                for index, event in enumerate(drafts):
                    d = event.draft
                    if event.external_ref is not None:
                        source = (
                            f"Imported · {event.external_ref.source_system} · "
                            f"{event.external_ref.external_record_id}"
                        )
                    elif event.amends:
                        source = record_provenance(event)
                    else:
                        source = reconstruction_provenance(event) or short_provenance(
                            event.intake_source, event.status
                        ).removesuffix(" · awaiting human approval")
                    crews = f"{len(d.crews)} {'crew' if len(d.crews) == 1 else 'crews'}"
                    people = "person" if d.participant_count == 1 else "personnel"
                    with st.container(key=f"review-queue-row-{index}"):
                        st.markdown(
                            ui.review_queue_cells_html(
                                event_date=d.event_date,
                                record=f"{d.weapon_name} · {label(d.training_context)}",
                                record_id=event.event_id,
                                crew=f"{crews} · {d.participant_count} {people}",
                                source=source,
                                status="Correction awaiting approval"
                                if event.amends
                                else "Awaiting approval",
                            ),
                            unsafe_allow_html=True,
                        )
                        if st.button(
                            "Review draft", key=f"inbox-{event.event_id}", type="tertiary"
                        ):
                            open_review(event.event_id)
    with guidance:
        followup_list("inbox-followup")
        with st.expander("Official resources"):
            guidance_resources()


def select_unit_metric(target: str, finding_codes: tuple[str, ...]) -> None:
    if target == "priority":
        st.session_state["unit-personnel-filter"] = target
        st.session_state["unit-personnel-search"] = ""
    else:
        for code in finding_codes:
            st.session_state[f"unit-finding-{code}"] = True


def unit_metrics(overview: UnitOverview) -> None:
    findings = {finding.code for finding in overview.findings if finding.count}
    anchors = {"all": "unit-personnel", "activity": "unit-activity"}
    labels = {
        "all": "View personnel",
        "activity": "View activity",
        "priority": "Show personnel",
        "unknown_activity_count": "Review records",
        "pending_drafts": "Show findings",
    }
    with st.container(key="unit-metrics", horizontal=True):
        for target, title, value, detail in ui.unit_metric_tiles(overview.metrics):
            with st.container(key=f"unit-metric-{target}"):
                st.markdown(ui.summary_tile_html(title, value, detail), unsafe_allow_html=True)
                codes = (target,)
                if target == "pending_drafts":
                    codes = (target, "possible_shared_event")
                available = tuple(code for code in codes if code in findings)
                anchor = anchors.get(target)
                if anchor is None and not available and target != "priority":
                    anchor = "unit-documentation"
                if anchor:
                    st.markdown(
                        f'<a class="bb-unit-view" href="#{anchor}" target="_self">'
                        f"{labels.get(target, 'View')}</a>",
                        unsafe_allow_html=True,
                    )
                else:
                    st.button(
                        labels.get(target, "View"),
                        key=f"unit-view-{target}",
                        type="tertiary",
                        on_click=select_unit_metric,
                        args=(target, available),
                    )


def unit_activity(activity: Sequence[MonthActivity]) -> None:
    ui.section_title("Recorded training activity", anchor="unit-activity")
    values = [
        {
            "month": month.label,
            "approved": month.approved_events,
            "days": month.event_days,
            "participations": month.participations,
            "unknown": month.unknown_count_events,
            "Known activity counts": month.approved_events - month.unknown_count_events,
            "Includes Unknown activity count": month.unknown_count_events,
        }
        for month in activity
    ]
    base = alt.Chart(alt.InlineData(values=values)).encode(
        x=alt.X(
            "month:N",
            sort=[month.label for month in activity],
            title=None,
            axis=alt.Axis(ticks=False, labelAngle=-45),
        ),
        tooltip=[
            alt.Tooltip("month:N", title="Month"),
            alt.Tooltip("approved:Q", title="Approved events"),
            alt.Tooltip("days:Q", title="Distinct event days"),
            alt.Tooltip("participations:Q", title="Participations"),
            alt.Tooltip("unknown:Q", title="Unknown-count events"),
        ],
    )
    segments = ["Known activity counts", "Includes Unknown activity count"]
    maximum = max((month.approved_events for month in activity), default=0)
    bars = (
        base.transform_fold(segments, as_=["count_status", "events"])
        .mark_bar()
        .encode(
            y=alt.Y(
                "events:Q",
                stack="zero",
                title="Approved events",
                scale=alt.Scale(domainMin=0, domainMax=max(1, maximum)),
                axis=alt.Axis(tickMinStep=1),
            ),
            color=alt.Color(
                "count_status:N",
                scale=alt.Scale(domain=segments, range=["#AAB8BF", "#52687A"]),
                legend=alt.Legend(
                    title=None,
                    orient="top",
                    direction="horizontal",
                    labelLimit=260,
                    labelColor="#3F4850",
                    labelFontSize=12,
                ),
            ),
            order=alt.Order("count_status:N", sort="descending"),
        )
    )
    empty = base.transform_filter("datum.approved === 0")
    marker = empty.mark_tick(orient="horizontal", size=14, thickness=4, color="#D9DEE2").encode(
        y=alt.YDatum(0)
    )
    empty_label = empty.mark_text(
        text="No records", angle=270, align="left", dx=6, color="#4F5963", fontSize=10
    ).encode(y=alt.YDatum(0))
    chart = (
        (bars + marker + empty_label)
        .properties(height=300, background="#FDFCF9")
        .configure_view(stroke=None)
        .configure_axis(
            labelColor="#3F4850",
            labelFontSize=11,
            titleColor="#3F4850",
            titleFontWeight=600,
            gridColor="#ECEFF1",
            domainColor="#D9DEE2",
        )
    )
    st.altair_chart(
        chart,
        width="stretch",
        theme=None,
        key="unit-training-activity",
        alt="Monthly approved events and events with Unknown activity counts",
    )
    st.caption(
        "Bars show recorded approved events. "
        "An absence of records does not establish an absence of training."
    )


def unit_event_row(
    event: TrainingEvent, key: str, *, can_resolve: bool = False, supplement_id: str | None = None
) -> None:
    draft = event.draft
    crews = ", ".join(crew.crew_name for crew in draft.crews)
    with st.container(key=f"unit-event-{key}-{event.event_id}"):
        details, action = st.columns([3, 1.5], vertical_alignment="center")
        with details:
            ui.compact_line(
                f"{draft.event_date:%d %b %Y} · {draft.weapon_name} · {label(event.status)}"
            )
            ui.compact_line(f"{event.event_id} · {crews}", muted=True)
        with action, st.container(horizontal=True, horizontal_alignment="right"):
            if st.button("Open record", key=f"unit-open-{key}-{event.event_id}"):
                open_review(event.event_id)
            if can_resolve and st.button("Resolve", key=f"unit-resolve-{key}-{event.event_id}"):
                open_resolution(event.event_id, origin="unit", supplement_id=supplement_id)


def unit_shared_events(overview: UnitOverview) -> None:
    names = {person_id: person.display_name for person_id, person in PEOPLE.items()}
    for candidate in overview.shared_candidates:
        first_id, second_id = candidate.source_ids
        try:
            first = store.get_event(CONN, first_id)
            second = store.get_event(CONN, second_id)
        except store.StoreError:
            st.caption("A source record is no longer available.")
            continue
        ui.compact_line(f"{first.event_id} + {second.event_id}")
        for source, other in ((first, second), (second, first)):
            can_resolve = (
                source.status is EventStatus.APPROVED and other.status is EventStatus.DRAFT
            )
            unit_event_row(
                source,
                f"shared-{candidate.key}",
                can_resolve=can_resolve,
                supplement_id=other.event_id if can_resolve else None,
            )
        if st.toggle("Compare records", key=f"unit-compare-{candidate.key}"):
            comparison = compare_sources(first, second)
            weapon_names = {
                source.draft.weapon_system_id: source.draft.weapon_name
                for source in comparison.sources
            }
            for signal in candidate.signals:
                st.caption(ui.signal_display(signal, names))
            render_source_comparison(comparison, candidate, None, names, weapon_names)
    st.page_link(PAGES["inbox"], label="Open Review")


def unit_finding_details(
    finding: Finding,
    overview: UnitOverview,
    assessments: Mapping[str, ReadinessAssessment],
) -> None:
    if finding.code == "possible_shared_event":
        unit_shared_events(overview)
    elif finding.code == "months_without_records":
        for month in overview.activity:
            if month.state == "no_records_available":
                ui.compact_line(month.label)
        st.caption("No approved information is available for these months.")
    elif finding.code == "insufficient_history":
        affected_ids = set(finding.person_ids)
        for row in overview.personnel:
            if row.person_id not in affected_ids:
                continue
            assessment = assessments.get(row.person_id)
            pattern = assessment.ml_pattern if assessment else None
            ui.compact_line(f"{row.name} · {row.section}")
            st.caption(
                pattern.reason if pattern and pattern.reason else "Pattern comparison unavailable."
            )
            if st.button("Occupational history", key=f"unit-insufficient-{row.person_id}"):
                open_occupational_history(row.person_id, origin="unit")
    else:
        for event_id in finding.event_ids:
            try:
                event = store.get_event(CONN, event_id)
            except store.StoreError:
                ui.compact_line(f"{event_id} is no longer available.", muted=True)
            else:
                can_resolve = event.status is EventStatus.APPROVED and finding.code in (
                    "unknown_activity_count",
                    "location_not_recorded",
                )
                unit_event_row(event, finding.code, can_resolve=can_resolve)


def toggle_unit_finding(key: str) -> None:
    st.session_state[key] = not st.session_state.get(key, False)


def unit_documentation(
    overview: UnitOverview,
    assessments: Mapping[str, ReadinessAssessment],
) -> None:
    ui.section_title("Documentation quality", anchor="unit-documentation")
    for finding in overview.findings:
        summary = ui.unit_finding_summary_html(finding)
        records = "record" if finding.count == 1 else "records"
        pairs = "pair" if finding.count == 1 else "pairs"
        title = {
            "possible_shared_event": f"Compare {finding.count} {pairs}",
            "pending_drafts": "Open drafts",
            "insufficient_history": "View people",
            "months_without_records": "View months",
        }.get(finding.code, f"Review {finding.count} {records}")
        with st.container(key=f"unit-documentation-{finding.code}"):
            if not finding.count:
                st.markdown(summary, unsafe_allow_html=True)
                continue
            key = f"unit-finding-{finding.code}"
            expanded = st.session_state.get(key, False)
            with st.container(horizontal=True, vertical_alignment="center", gap="small"):
                st.markdown(summary, unsafe_allow_html=True, width="stretch")
                st.button(
                    "Hide details" if expanded else title,
                    key=f"unit-toggle-{finding.code}",
                    type="tertiary",
                    on_click=toggle_unit_finding,
                    args=(key,),
                )
            if expanded:
                unit_finding_details(finding, overview, assessments)


def unit_person_row(row: PersonnelRow) -> None:
    with st.container(key=f"unit-person-{row.person_id}"):
        st.markdown(ui.unit_person_cells_html(row), unsafe_allow_html=True)
        with st.container(
            key=f"unit-row-actions-{row.person_id}",
            horizontal=True,
            wrap=False,
            horizontal_alignment="right",
            vertical_alignment="center",
            gap="xxsmall",
        ):
            if st.button(
                "Profile",
                help="Open the person’s profile",
                key=f"unit-profile-{row.person_id}",
                type="tertiary",
            ):
                open_history(row.person_id)
            if st.button(
                "History",
                help="Open the person’s occupational history",
                key=f"unit-history-{row.person_id}",
                type="tertiary",
            ):
                open_occupational_history(row.person_id, origin="unit")


def unit_personnel(overview: UnitOverview) -> None:
    ui.section_title("Personnel overview", anchor="unit-personnel")
    search_column, filter_column = st.columns(2)
    with search_column:
        query = st.text_input(
            "Search personnel", key="unit-personnel-search", placeholder="Name, callsign or section"
        )
    with filter_column:
        selection = st.selectbox(
            "Filter personnel",
            tuple(ui.UNIT_PERSONNEL_FILTERS),
            format_func=ui.UNIT_PERSONNEL_FILTERS.__getitem__,
            key="unit-personnel-filter",
        )
    rows = [row for row in overview.personnel if ui.unit_person_matches(row, query, selection)]
    st.caption(f"{len(rows)} {'person' if len(rows) == 1 else 'people'}")
    if not rows:
        st.caption("No personnel match these filters.")
        return
    with st.container(key="unit-roster"):
        st.markdown(ui.UNIT_PERSONNEL_HEADER_HTML, unsafe_allow_html=True)
        for row in rows:
            unit_person_row(row)


def unit_report_export(overview: UnitOverview) -> None:
    report = build_unit_report(overview, conn=CONN, generated_on=date.today())
    period = report.period
    scope = "".join(char.lower() if char.isalnum() else "-" for char in report.scope_label)
    filename = f"blastbridge-unit-documentation-{scope}-{period.start}-{period.end}"
    with st.container(key="unit-report-export"):
        with st.container(horizontal=True, horizontal_alignment="right", gap="small"):
            st.download_button(
                "Download documentation report (PDF)",
                render_unit_report_pdf(report),
                file_name=f"{filename}.pdf",
                mime="application/pdf",
                type="primary",
                on_click="ignore",
            )
            st.download_button(
                "JSON",
                unit_report_json(report),
                file_name=f"{filename}.json",
                mime="application/json",
                on_click="ignore",
            )
        st.caption(
            f"Documentation report · {report.scope_label} · {period.start:%d %b %Y} to "
            f"{period.end:%d %b %Y} ({period.months} months)"
        )


def unit_intelligence() -> None:
    ui.page_layout("wide")
    with st.container(key="unit-intelligence"):
        ui.page_header(
            "Unit Intelligence",
            f"Recorded activity and documentation quality · analysis as of "
            f"{ANALYSIS_AS_OF:%d %b %Y}",
            eyebrow="Organizational record",
        )
        controls_column, export_column = st.columns([0.6, 0.4], vertical_alignment="bottom")
        with (
            controls_column,
            st.container(key="unit-controls", horizontal=True, wrap=True, gap="medium"),
        ):
            scope_value = st.segmented_control(
                "Scope",
                ("", *sections(CONN)),
                default="",
                required=True,
                format_func=lambda value: value or "All sections",
                key="unit-scope",
                persist_state="session",
                wrap=True,
            )
            months = st.segmented_control(
                "Reporting period",
                (6, 12, 24),
                default=12,
                required=True,
                format_func=lambda value: f"{value} months",
                key="unit-period",
                persist_state="session",
                wrap=True,
            )
        scope = scope_value or None
        assessments = all_readiness(ANALYSIS_AS_OF)
        period = trailing_period(ANALYSIS_AS_OF, months)
        overview = build_unit_overview(
            CONN,
            period=period,
            assessments=assessments,
            section=scope,
        )
        units = sorted({PEOPLE[person_id].unit for person_id in overview.person_ids})
        scope_label = overview.scope_label if scope is not None else "All sections"
        with export_column:
            unit_report_export(overview)
        st.caption(" · ".join(part for part in (scope_label, ", ".join(units)) if part))
        unit_metrics(overview)
        with ui.layout_columns("unit", (0.58, 0.42)) as (activity, documentation):
            with activity, ui.surface("unit-activity"):
                unit_activity(overview.activity)
            with documentation, ui.surface("unit-documentation"):
                unit_documentation(overview, assessments)
        with ui.surface("unit-personnel"):
            unit_personnel(overview)
        with st.expander("About these figures"):
            for limitation in overview.limitations:
                ui.compact_line(limitation)
            ui.compact_line(
                "Counts come from approved records only; drafts and rejected records are excluded."
            )


def people_list() -> None:
    st.session_state.pop("history_person_id", None)
    st.session_state.pop("people_person", None)
    history()


def occupational_timeline(history: OccupationalHistory, provenance: Mapping[str, str]) -> None:
    ui.section_title("Activity timeline")
    if history.records:
        values = [
            {
                "date": f"{record.event_date}T00:00:00",
                "weapon": record.weapon_name,
                "event": record.event_id,
                "role": label(record.participation_role),
                "crew": record.crew_name,
                "count": count_text(record.physical_event_count),
                "known": record.count_known,
                "provenance": provenance[record.event_id],
            }
            for record in history.records
        ]
        domain = [
            alt.DateTime(year=day.year, month=day.month, date=day.day)
            for day in (history.period.start, history.period.end)
        ]
        ticks = [
            alt.DateTime(year=month.start.year, month=month.start.month, date=month.start.day)
            for month in history.months
        ]
        weapon_rows = len({record.weapon_name for record in history.records})
        chart = (
            alt.Chart(alt.InlineData(values=values))
            .mark_point(size=120, filled=True, strokeWidth=2, opacity=1)
            .encode(
                x=alt.X(
                    "date:T",
                    title=None,
                    scale=alt.Scale(domain=domain, nice=False),
                    axis=alt.Axis(
                        format="%b %y",
                        values=ticks,
                        grid=True,
                        gridColor="#ECEFF1",
                        labelOverlap="greedy",
                    ),
                ),
                y=alt.Y("weapon:N", title=None, axis=alt.Axis(ticks=False, labelLimit=140)),
                fill=alt.condition("datum.known", alt.value("#663845"), alt.value("white")),
                stroke=alt.condition("datum.known", alt.value("white"), alt.value("#663845")),
                order=alt.Order("known:N", sort="descending"),
                tooltip=[
                    alt.Tooltip("date:T", title="Date", format="%d %b %Y"),
                    alt.Tooltip("event:N", title="Event"),
                    alt.Tooltip("role:N", title="Role"),
                    alt.Tooltip("crew:N", title="Crew"),
                    alt.Tooltip("count:N", title="Count"),
                    alt.Tooltip("provenance:N", title="Provenance"),
                ],
            )
            .properties(height=max(140, weapon_rows * 54), background="#FDFCF9")
            .configure_view(stroke=None)
            .configure_axis(labelColor="#3F4850", domainColor="#D9DEE2", tickColor="#D9DEE2")
        )
        st.altair_chart(
            chart,
            width="stretch",
            theme=None,
            key="occupational-timeline",
            alt="Approved occupational records by date and weapon system",
        )
        st.caption("Filled marks indicate known counts. Open rings indicate Unknown counts.")
    st.markdown(ui.occupational_months_html(history.months), unsafe_allow_html=True)
    st.caption(
        "No records available is not evidence of no training. "
        "First and last records do not establish service coverage."
    )


def occupational_documentation(history: OccupationalHistory) -> None:
    with ui.surface("occupational-documentation"):
        ui.section_title("Documentation limitations")
        for item in history.missing_information:
            ui.compact_line(item.text)
            if item.event_ids:
                with st.container(key=f"occupational-evidence-{item.code}", horizontal=True):
                    for event_id in item.event_ids:
                        if st.button(event_id, key=f"occupational-{item.code}-{event_id}"):
                            open_review(event_id)
        excluded = history.excluded
        st.caption(
            f"{excluded.drafts} drafts awaiting review · "
            f"{excluded.rejected} rejected records, not part of history"
        )
        with st.expander("Report limitations"):
            for limitation in history.limitations:
                ui.compact_line(limitation)


def occupational_records(history: OccupationalHistory, provenance: Mapping[str, str]) -> None:
    ui.section_title("Records")
    if not history.records:
        subject = "matching approved" if history.filters else "approved"
        st.caption(f"No {subject} records available in this reporting period.")
        return
    with st.container(key="occupational-roster"):
        st.markdown(ui.OCCUPATIONAL_RECORD_HEADER, unsafe_allow_html=True)
        for record in reversed(history.records):
            with st.container(key=f"occupational-record-{record.event_id}"):
                st.markdown(
                    ui.occupational_record_cells(record, provenance[record.event_id]),
                    unsafe_allow_html=True,
                )
                with st.container(horizontal=True, horizontal_alignment="right", width="content"):
                    if st.button(
                        "Open record", key=f"occupational-open-{record.event_id}", type="tertiary"
                    ):
                        open_review(record.event_id)


def clear_history_filters(keys: tuple[str, ...]) -> None:
    for key in keys:
        st.session_state[key] = None


def history_filter_keys(person_id: str) -> tuple[str, ...]:
    fields = ("weapon", "role", "count", "source")
    return tuple(f"history-filter-{person_id}-{field}" for field in fields)


def occupational_filter_controls(
    history: OccupationalHistory, weapon_names: Mapping[str, str]
) -> OccupationalHistory:
    keys = history_filter_keys(history.person.person_id)
    roles = sorted({record.participation_role for record in history.records})
    sources = sorted({record.record_source for record in history.records})
    with st.container(key="occupational-filters", horizontal=True, wrap=True, width="content"):
        weapon = st.selectbox(
            "Weapon system",
            (None, *sorted(weapon_names, key=weapon_names.__getitem__)),
            format_func=lambda value: weapon_names.get(value, value) if value else "All",
            width=155,
            key=keys[0],
        )
        role = st.selectbox(
            "Participation role",
            (None, *roles),
            format_func=lambda value: label(value) if value else "All",
            width=155,
            key=keys[1],
        )
        count = st.selectbox(
            "Activity count",
            (None, "known", "unknown"),
            format_func=lambda value: value.capitalize() if value else "All",
            width=155,
            key=keys[2],
        )
        source = st.selectbox(
            "Record source",
            (None, *sources),
            format_func=lambda value: record_source_label(value) if value else "All",
            width=155,
            key=keys[3],
        )
    selected = HistoryFilters(
        weapon_system_id=weapon,
        weapon_name=weapon_names.get(weapon) if weapon is not None else None,
        participation_role=role,
        activity_count=count,
        record_source=source,
    )
    return filter_history(history, selected)


def occupational_history() -> None:
    ui.page_layout("wide")
    person_id = st.session_state.get("occupational_person_id")
    if person_id not in PEOPLE:
        st.caption("Choose a person to view their occupational history.")
        st.page_link(PAGES["history"], label="People")
        return
    with st.container(key="occupational-history"):
        person = PEOPLE[person_id]
        from_unit = st.session_state.get("occupational_origin") == "unit"

        def back_to_profile() -> None:
            open_history(person_id)

        origin = ("Unit Intelligence", PAGES["unit"]) if from_unit else ("People", PAGES["history"])
        ui.page_header(
            "Occupational history",
            f"{person.display_name} · {person.section} · {person.unit}",
            eyebrow="Longitudinal record",
            breadcrumb=(
                origin,
                (person.display_name, back_to_profile),
                ("Occupational history", None),
            ),
        )
        with st.container(key="occupational-controls", horizontal=True, wrap=True):
            months = st.segmented_control(
                "Reporting period",
                (6, 12, 24),
                default=12,
                format_func=lambda value: f"{value} months",
                key="occupational-months",
                required=True,
            )
            period = trailing_period(ANALYSIS_AS_OF, months)
            history = build_person_history(
                CONN, person_id, period=period, generated_on=date.today()
            )
            weapon_names = {
                record.weapon_system_id: record.weapon_name for record in history.records
            }
            view = occupational_filter_controls(history, weapon_names)
        is_filtered = view.filters is not None
        if view.filters is not None:
            labels = " · ".join(view.filters.labels())
            with st.container(key="occupational-filter-banner", horizontal=True, border=True):
                count = f"{len(view.records)} of {len(history.records)} records"
                ui.compact_line(f"Filtered view: {count} · {labels}")
                st.button(
                    "Clear filters",
                    type="tertiary",
                    on_click=clear_history_filters,
                    args=(history_filter_keys(person_id),),
                )
        st.markdown(
            ui.occupational_summary_html(view.summary, view.period.end, filtered=is_filtered),
            unsafe_allow_html=True,
        )
        provenance = {
            record.event_id: history_record_provenance(
                record.event_id, record.intake_source, record.provenance
            )
            for record in view.records
        }
        with ui.layout_columns("occupational", (0.64, 0.36)) as (activity, context):
            with activity, ui.surface("occupational-activity"):
                occupational_timeline(view, provenance)
            with context:
                occupational_documentation(view)
                filename = f"blastbridge-occupational-history-{person_id}-{history.period.end}"
                with st.container(key="occupational-export", border=True):
                    ui.section_title("Export")
                    export_history = history
                    if is_filtered:
                        export_scope = st.radio(
                            "Export scope",
                            ("Export filtered view", "Export full period"),
                            horizontal=True,
                            key=f"occupational-export-scope-{person_id}",
                        )
                        if export_scope == "Export filtered view":
                            export_history = view
                            filename += "-filtered"
                    else:
                        st.caption("Full-period export")
                    st.caption(
                        f"Report generated: {history.generated_on:%d %b %Y} · "
                        f"Records through: {history.period.end:%d %b %Y} (analysis date)"
                    )
                    with st.container(horizontal=True, wrap=True):
                        st.download_button(
                            "Download PDF report",
                            data=render_history_pdf(export_history),
                            file_name=f"{filename}.pdf",
                            mime="application/pdf",
                            on_click="ignore",
                            type="primary",
                        )
                        st.download_button(
                            "Download JSON",
                            data=history_json(export_history),
                            file_name=f"{filename}.json",
                            mime="application/json",
                            on_click="ignore",
                            type="secondary",
                        )
                    st.caption(
                        "Both files are generated from the same report. "
                        f"JSON schema {export_history.schema_id} v{export_history.schema_version}."
                    )

        with ui.surface("occupational-records"):
            occupational_records(view, provenance)


def person_selected_day(
    selected: date | None,
    person_id: str,
    entries: Sequence[HistoryEntry],
    reports: Sequence[SymptomReport],
) -> None:
    if selected:
        with st.container(key="person-selected-day"):
            with st.container(key="selected-day-heading-person"):
                heading_column, log_column = st.columns([4, 1.5], vertical_alignment="center")
                with heading_column:
                    ui.section_title(f"{selected:%A} {selected.day} {selected:%B}")
                with log_column:
                    if can_record_on(selected, date.today()):
                        if ui.action("+ Log symptom", "symptom-log", primary=True):
                            clear_symptom_state()
                            st.session_state["sym_person"] = person_id
                            st.session_state["sym_open"] = True
                            st.session_state["sym_restore"] = {"sym_w_date": selected}
            day_entries = [entry for entry in entries if entry.event_date == selected]
            day_reports = [report for report in reports if report.draft.report_date == selected]
            if not day_entries and not day_reports:
                st.caption("Nothing recorded on this day.")
            for entry in day_entries:
                st.write(f"**{entry.weapon_name}** · {entry.position.label}")
                st.caption(f"Physical events: {count_text(entry.physical_event_count)}")
                fallback = short_provenance(entry.intake_source, EventStatus.APPROVED)
                ui.compact_line(
                    history_record_provenance(entry.event_id, entry.intake_source, fallback),
                    muted=True,
                )
            for report in day_reports:
                st.write("**Symptom report**")
                st.write(
                    ", ".join(item.label for item in report.draft.symptoms)
                    or "No symptoms recorded"
                )
                st.caption(report.draft.temporal_relationship.label)
                st.caption(
                    f"{report.draft.persistence.label} · {report.draft.functional_impact.label}"
                )
                followup_card(evaluate(report.draft))


def person_insights(
    assessment: ReadinessAssessment, visible_reports: Sequence[SymptomReport]
) -> None:
    pattern = assessment.ml_pattern
    ui.section_title("Insights")
    status = assessment.overall_readiness_status
    if status is ReadinessStatus.ROUTINE_MONITORING:
        st.caption(status.label)
    else:
        with st.container(key=f"attention-band-{ui.attention_tone(status)}"):
            st.write(f"**{status.label}**")
            st.write(readiness_reason(status))
            if assessment.symptom_followup_status in (
                FollowUpState.FOLLOW_UP_SUGGESTED,
                FollowUpState.URGENT_EVALUATION_RECOMMENDED,
            ):
                st.caption("This guidance comes from BlastBridge's deterministic follow-up rules.")
                with st.container(key="followup-action-person"):
                    if st.button("View Follow-up"):
                        st.switch_page(PAGES["followup"])
    with st.container(key="insight-exposure"):
        if pattern is None or pattern.status is PatternStatus.PATTERN_NOT_AVAILABLE:
            summary = PatternStatus.PATTERN_NOT_AVAILABLE.label
        elif pattern.status is PatternStatus.ATYPICAL_ELEVATED_ACTIVITY:
            summary = "Atypical elevated occupational cadence"
        elif pattern.status is PatternStatus.ATYPICAL_REDUCED_ACTIVITY:
            summary = "No elevated-cadence signal"
        else:
            summary = "Recorded HIMARS cadence within the scenario reference"
        with ui.insight("Exposure pattern", summary, "violet"):
            if pattern is None or pattern.status is PatternStatus.PATTERN_NOT_AVAILABLE:
                st.caption(pattern.reason if pattern else "pattern reference unavailable")
            elif pattern.status is PatternStatus.ATYPICAL_REDUCED_ACTIVITY:
                st.caption(
                    "An unusual lower-activity pattern is noted under 'Why was this surfaced?' "
                    "(informational)."
                )
            elif pattern.status is not PatternStatus.ATYPICAL_ELEVATED_ACTIVITY:
                st.write("Recorded HIMARS training cadence within the prototype scenario reference")
            st.caption("See Why was this surfaced? for evidence and comparison details.")
    with st.container(key="insight-symptoms"):
        if visible_reports:
            latest = visible_reports[0].draft
            summary = ", ".join(item.label for item in latest.symptoms) or "No structured symptoms"
        else:
            summary = "No confirmed symptom reports"
        with ui.insight("Symptoms", summary, "primary"):
            if visible_reports:
                st.caption(f"{latest.persistence.label} · reported {latest.report_date:%d %b %Y}")
            else:
                st.write(summary)
    with st.container(key="insight-followup"):
        if assessment.symptom_followup_status is FollowUpState.URGENT_EVALUATION_RECOMMENDED:
            summary, tone = "Urgent medical evaluation recommended", "red"
        elif assessment.symptom_followup_status is FollowUpState.FOLLOW_UP_SUGGESTED:
            summary, tone = "Medical follow-up recommended", "orange"
        else:
            summary, tone = "No rule-based follow-up signal", "gray"
        with ui.insight("Follow-up", summary, tone):
            st.caption("See Follow-up guidance & sources for confirmed reports and guidance.")


def history() -> None:
    ui.page_layout("wide")
    chosen = st.session_state.pop("history_person_id", None)
    if chosen:
        st.session_state["people_person"] = chosen
    person_id = st.session_state.get("people_person")
    if person_id not in PEOPLE:
        ui.page_header("People", "Personnel roster")
        query = (
            st.text_input(
                "Search people",
                key="people_search",
                placeholder="Search people",
                label_visibility="collapsed",
            )
            .strip()
            .casefold()
        )
        assessments = all_readiness(ANALYSIS_AS_OF)
        matches = [
            p
            for p in PEOPLE.values()
            if query in f"{p.display_name} {p.callsign} {p.section}".casefold()
        ]
        if not matches:
            st.caption("No personnel match your search.")
        for p in matches:
            status = assessments[p.person_id].overall_readiness_status
            if ui.row(
                p.display_name,
                p.section,
                state="" if status is ReadinessStatus.ROUTINE_MONITORING else status.label,
                tone=ui.attention_tone(status),
                key=f"people-{p.person_id}",
                avatar=True,
            ):
                open_history(p.person_id)
        ui.demo_details(DEMO_ARRANGEMENT_NOTE)
        return

    p = PEOPLE[person_id]
    entries = store.member_history(CONN, person_id)
    reports = store.list_symptom_reports(CONN, person_id)
    visible_reports = [report for report in reports if report.draft.report_date <= ANALYSIS_AS_OF]
    assessment = readiness_for(person_id, ANALYSIS_AS_OF)
    pattern = assessment.ml_pattern

    def back_to_people() -> None:
        st.session_state.pop("people_person", None)
        clear_symptom_state()
        st.switch_page(PAGES["history"])

    def person_actions() -> None:
        if st.button("Occupational history", key="person-occupational-history", type="primary"):
            open_occupational_history(person_id)

    recorded = [entry for entry in entries if entry.event_date <= ANALYSIS_AS_OF]
    occupational = (
        f"{len(recorded)} approved {'record' if len(recorded) == 1 else 'records'} · "
        f"last {max(entry.event_date for entry in recorded):%d %b %Y}"
        if recorded
        else "No approved records"
    )
    ui.page_header(
        p.display_name,
        f"{p.home_position.label} · {p.section} · {p.unit} · {occupational} · "
        f"analysis as of {ANALYSIS_AS_OF:%d %b %Y}",
        eyebrow=f"Personnel record · {p.callsign}",
        breadcrumb=(("People", back_to_people), (p.display_name, None)),
        actions=person_actions,
        avatar=p.display_name,
    )
    with st.container(key="person-status-tags", horizontal=True):
        pattern_status = pattern.status if pattern else PatternStatus.PATTERN_NOT_AVAILABLE
        elevated = pattern_status is PatternStatus.ATYPICAL_ELEVATED_ACTIVITY
        pattern_tone = "review" if elevated else ""
        st.markdown(
            ui.status_tag(f"Occupational pattern · {pattern_status.label}", pattern_tone),
            unsafe_allow_html=True,
        )
        followup_status = assessment.symptom_followup_status
        if followup_status is FollowUpState.URGENT_EVALUATION_RECOMMENDED:
            tone = "urgent"
        elif followup_status is FollowUpState.FOLLOW_UP_SUGGESTED:
            tone = "followup"
        else:
            tone = ""
        followup_text = followup_status.label if followup_status else "No confirmed symptom reports"
        st.markdown(
            ui.status_tag(f"Medical follow-up · {followup_text}", tone),
            unsafe_allow_html=True,
        )
    with ui.layout_columns("person", (0.62, 0.38)) as (calendar, context):
        with calendar:
            with ui.surface("person"):
                selected = render_calendar(
                    "person", person_marks(entries, reports, ANALYSIS_AS_OF), person=True
                )
            ask_workspace(person_id)
        with context:
            with ui.surface("person-day"):
                person_selected_day(selected, person_id, entries, reports)
            with ui.surface("person-insights"):
                person_insights(assessment, visible_reports)
    if st.session_state.get("sym_open"):
        with ui.surface("symptom-form"):
            symptom_form(person_id)
    else:
        symptom_form(person_id)
    ask_results(person_id)
    with st.expander("Why was this surfaced?"):
        for evidence in assessment.evidence_lines:
            st.write(evidence)
        st.caption(PATTERN_DISCLAIMER)
        st.caption(ELEVATION_RULE_TEXT)
        if pattern and pattern.status is PatternStatus.ATYPICAL_REDUCED_ACTIVITY:
            st.write(REDUCED_TEXT)
            st.caption(OBSERVATION_NOTE)
        elif pattern and pattern.status is PatternStatus.ATYPICAL_ELEVATED_ACTIVITY:
            st.write("Elevated features")
            for name in pattern.elevated_features:
                st.write(FEATURE_LABELS[name])
        if pattern and pattern.comparisons:
            st.dataframe(
                [
                    {
                        "Feature": item.label,
                        "Recorded": item.value,
                        "Reference median": comparison_number(item.median),
                        "IQR q25–q75": (
                            f"{comparison_number(item.q25)}–{comparison_number(item.q75)}"
                        ),
                    }
                    for item in pattern.comparisons
                ],
                hide_index=True,
                width="stretch",
            )
            st.write(DIFFERING_HEADING)
            for item in pattern.differing:
                st.write(
                    f"{item.label}: {item.value:g} "
                    "(prototype scenario reference median "
                    f"{comparison_number(item.median)})"
                )
            if not pattern.differing:
                st.caption(
                    "No features outside the prototype scenario reference's percentile ranges."
                )
        elif pattern:
            st.caption(pattern.reason)
        st.caption(CONTEXT_NOTE)
        for note in assessment.data_quality_notes:
            st.caption(note)
        st.caption(
            "IsolationForest · 100 trees · prototype analytic threshold: "
            "5th percentile of reference scores"
        )
    with st.expander("Research details"):
        st.caption(DEMO_ARRANGEMENT_NOTE)
        st.write(REFERENCE_LABEL)
        model = pattern_model()
        if model is None:
            st.caption("Occupational-pattern model unavailable (reference not built)")
        else:
            metadata = model.metadata
            st.write(f"Evidence: {metadata.get('evidence_id', 'Not documented')}")
            for limitation in metadata.get("source_limitations", []):
                st.write(limitation)
            st.write("Scenario assumptions")
            for name, assumption in metadata.get("scenario_assumptions", {}).items():
                st.caption(f"{name}: {assumption['value']} · {assumption['basis']}")
            st.write(
                f"{metadata.get('independent_fictional_careers')} independent synthetic careers · "
                f"{metadata.get('repeated_analysis_windows')} repeated analysis windows"
            )
            st.caption(metadata.get("observation_note", ""))
            st.write("Fingerprint")
            st.json(metadata.get("fingerprint", {}))
            st.caption(f"scikit-learn {metadata.get('sklearn_version_pinned')}")
    with st.expander("Follow-up guidance & sources"):
        st.page_link(PAGES["followup"], label="Open Follow-up")
        st.caption(
            "Deterministic guidance from TBICoE/CDC sources; "
            "independent of the occupational-pattern model."
        )
        if not visible_reports:
            st.caption("No confirmed symptom reports.")
        for report in visible_reports:
            st.write(f"Report: {report.draft.report_date:%d %b %Y}")
            report_fields(report.draft)
            followup_card(evaluate(report.draft))
        guidance_resources()

    with st.expander("Chronological detail"):
        training_by_id = {entry.event_id: entry for entry in entries}
        reports_by_id = {report.report_id: report for report in reports}
        timeline = [(entry.event_date, "", "training", entry.event_id) for entry in entries]
        timeline.extend(
            (report.draft.report_date, report.confirmed_at, "report", report.report_id)
            for report in reports
        )
        for _, _, kind, record_id in sorted(timeline, reverse=True):
            with st.container(key=f"row-timeline-{kind}-{record_id}"):
                if kind == "training":
                    entry = training_by_id[record_id]
                    st.write(f"**{entry.event_date:%d %b %Y} · {entry.weapon_name}**")
                    st.write(f"{label(entry.training_context)} · {entry.position.label}")
                    st.write(
                        f"Physical events: {count_text(entry.physical_event_count)} · "
                        f"{entry.crew_name}"
                    )
                    fallback = provenance_text(entry.intake_source, EventStatus.APPROVED)
                    ui.compact_line(
                        history_record_provenance(entry.event_id, entry.intake_source, fallback),
                        muted=True,
                    )
                else:
                    report = reports_by_id[record_id]
                    st.write(f"**{report.draft.report_date:%d %b %Y} · Symptom report**")
                    report_fields(report.draft)
                    followup_card(evaluate(report.draft))


PAGES = {
    "dashboard": st.Page(dashboard, title="Home", icon=":material/calendar_month:", default=True),
    "unit": st.Page(
        unit_intelligence, title="Unit Intelligence", url_path="unit", icon=":material/monitoring:"
    ),
    "history": st.Page(people_list, title="People", icon=":material/groups:", url_path="history"),
    "person": st.Page(history, title="Person", url_path="person", visibility="hidden"),
    "occupational": st.Page(
        occupational_history,
        title="Occupational history",
        url_path="occupational-history",
        visibility="hidden",
    ),
    "inbox": st.Page(inbox, title="Review", icon=":material/inbox:"),
    "new": st.Page(
        new_event, title="Log training event", icon=":material/add_circle:", visibility="hidden"
    ),
    "review": st.Page(
        review, title="Training record", icon=":material/fact_check:", visibility="hidden"
    ),
    "resolve": st.Page(
        resolve_evidence,
        title="Resolve supplemental evidence",
        url_path="resolve",
        visibility="hidden",
    ),
    "import": st.Page(
        import_external_records,
        title="Import external records",
        url_path="import",
        visibility="hidden",
    ),
    "followup": st.Page(
        followup, title="Follow-up", icon=":material/assignment_ind:", visibility="hidden"
    ),
}

try:
    page = st.navigation(list(PAGES.values()), position="hidden")
    current_page = next(key for key, target in PAGES.items() if target.url_path == page.url_path)
    previous_page = st.session_state.get("previous_page")
    if current_page == "new" and previous_page not in ("new", "resolve"):
        st.session_state.pop("manual_supplement_for", None)
    if current_page == "new" and previous_page != "new":
        for session_key in (
            "event_decision",
            "event_proposal",
            "event_proposal_metadata",
            "event_proposal_image",
        ):
            st.session_state.pop(session_key, None)
    st.session_state["previous_page"] = current_page
    pending_count = len(store.list_events(CONN, EventStatus.DRAFT, limit=-1))
    ui.navigation(PAGES, current_page, pending_count, ANALYSIS_AS_OF)
    page.run()
finally:
    CONN.close()
