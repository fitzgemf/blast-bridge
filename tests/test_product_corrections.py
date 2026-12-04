"""Approved corrections replace counting, while preserving the original evidence."""

from contextlib import closing
from datetime import date
from pathlib import Path

import pytest

from blastbridge.data.catalog import load_weapon_catalog
from blastbridge.product import store
from blastbridge.product.evidence import (
    correction_block_reason,
    prepare_correction,
    proposed_changes,
    resolve,
    to_draft,
)
from blastbridge.product.external_import import commit_import, parse_import
from blastbridge.product.models import EventStatus
from blastbridge.product.occupational_history import trailing_period
from blastbridge.product.seed import DEMO_EVENTS, DEMO_PEOPLE
from blastbridge.product.unit_overview import build_unit_overview

ROOT = Path(__file__).resolve().parents[1]
ORIGINAL = "EVT-DEMO-03"
TODAY = date(2026, 11, 15)


@pytest.fixture
def conn(tmp_path):
    with closing(store.connect(tmp_path / "corrections.sqlite")) as connection:
        store.init_db(connection)
        store.seed_people(connection, DEMO_PEOPLE)
        store.seed_demo_events(connection, DEMO_EVENTS)
        yield connection


@pytest.fixture
def imported(conn):
    sample = ROOT / "docs/demo/sample-external-training-records.csv"
    preview = parse_import(
        sample.read_bytes(),
        sample.name,
        people=DEMO_PEOPLE,
        catalog=load_weapon_catalog(ROOT / "data/reference/weapons.json"),
        existing=store.list_events(conn, EventStatus.APPROVED, limit=-1),
        today=TODAY,
    )
    return tuple(event_id for _, _, event_id in commit_import(conn, preview))


def _start(conn, supplement_id):
    original = store.get_event(conn, ORIGINAL)
    supplement = store.get_event(conn, supplement_id)
    proposal = prepare_correction(original, supplement)
    assert correction_block_reason(proposal, original, supplement) is None
    draft = to_draft(proposal)
    correction = store.save_correction_draft(
        conn,
        original_id=ORIGINAL,
        supplement_id=supplement_id,
        supplement_revision=supplement.revision,
        draft=draft,
    )
    return correction, draft


def test_correction_replaces_history_and_keeps_original_evidence(conn, imported):
    supplement_id = imported[0]
    original = store.get_event(conn, ORIGINAL)
    period = trailing_period(TODAY, 12)
    before = build_unit_overview(conn, period=period, assessments={})
    before_history = store.member_history(conn, "FIC-010")
    query = "SELECT * FROM participant_exposures WHERE event_id = ? ORDER BY person_id"
    before_exposures = list(conn.execute(query, (ORIGINAL,)))
    correction, _ = _start(conn, supplement_id)
    assert store.approve_event(conn, correction, 1)
    assert not store.approve_event(conn, correction, 1)
    for retired in (ORIGINAL, supplement_id):
        event = store.get_event(conn, retired)
        assert event.status is EventStatus.SUPERSEDED and event.superseded_by == correction
    assert store.get_event(conn, ORIGINAL).draft == original.draft
    assert list(conn.execute(query, (ORIGINAL,))) == before_exposures

    after = build_unit_overview(conn, period=period, assessments={})
    history = store.member_history(conn, "FIC-010")
    assert after.metrics.approved_events == before.metrics.approved_events
    assert after.metrics.unknown_count_records == before.metrics.unknown_count_records - 1
    assert len(history) == len(before_history)
    assert next(row for row in history if row.event_id == correction).physical_event_count == 10
    assert ORIGINAL not in {row.event_id for row in history}
    chain = store.record_history(conn, supplement_id)
    assert [entry.event_id for entry in chain.entries] == [ORIGINAL, supplement_id, correction]
    assert chain.entries[1].external_ref is not None
    assert [(item.field, item.before, item.after) for item in chain.entries[-1].changes] == [
        ("count:Launcher 3", None, 10)
    ]
    assert store.record_history(conn, ORIGINAL) == store.record_history(conn, correction) == chain


def test_conflicting_counts_require_a_human_choice(conn, imported):
    original = store.get_event(conn, "EVT-DEMO-06")
    supplement = store.get_event(conn, imported[1])
    proposal = prepare_correction(original, supplement)
    count = next(field for field in proposal.fields if field.field == "count:Launcher 1")
    assert count.state == "UNRESOLVED"
    assert correction_block_reason(proposal, original, supplement)
    with pytest.raises(ValueError, match="human resolution"):
        to_draft(proposal)
    resolved = resolve(proposal, count.field, supplement.event_id)
    draft = to_draft(resolved)
    change = next(
        item for item in proposed_changes(original, draft, resolved) if item.field == count.field
    )
    assert (change.before, change.after, change.kind) == (10, 9, "CHANGED_BY_HUMAN_CHOICE")
    assert change.contributing_source_ids == (supplement.event_id,)


def test_correction_guards_and_rejection(conn, imported):
    supplement_id = imported[0]
    original = store.get_event(conn, ORIGINAL)
    supplement = store.get_event(conn, supplement_id)
    draft = to_draft(prepare_correction(original, supplement))
    first = draft.crews[0]
    dropped = first.members[-1].person_id
    incomplete_crew = first.model_copy(update={"members": first.members[:-1]})
    incomplete = draft.model_copy(update={"crews": (incomplete_crew, *draft.crews[1:])})
    args = {"original_id": ORIGINAL, "supplement_id": supplement_id}
    with pytest.raises(store.StoreError, match=dropped):
        store.save_correction_draft(conn, **args, supplement_revision=1, draft=incomplete)
    with pytest.raises(store.StoreError, match="changed"):
        store.save_correction_draft(conn, **args, supplement_revision=2, draft=draft)
    correction, _ = _start(conn, supplement_id)
    with pytest.raises(store.CorrectionExists) as error:
        store.save_correction_draft(conn, **args, supplement_revision=1, draft=draft)
    assert error.value.existing_id == correction
    with pytest.raises(store.StoreError, match=f"decide correction {correction} first"):
        store.approve_event(conn, supplement_id, 1, acknowledged_duplicates=(ORIGINAL,))
    with pytest.raises(store.StoreError, match=f"decide correction {correction} first"):
        store.reject_event(conn, supplement_id, 1)
    with pytest.raises(store.StoreError, match="changed"):
        store.approve_event(conn, correction, 2)
    store.reject_event(conn, correction, 1)
    assert store.get_event(conn, ORIGINAL) == original
    assert store.get_event(conn, supplement_id) == supplement
    store.reject_event(conn, supplement_id, 1)
    assert store.get_event(conn, supplement_id).status is EventStatus.REJECTED


def test_duplicate_requires_explicit_confirmation(conn, imported):
    supplement = imported[0]
    with pytest.raises(store.PossibleDuplicateOfApproved) as error:
        store.approve_event(conn, supplement, 1)
    assert error.value.event_ids == (ORIGINAL,)
    assert store.get_event(conn, supplement).status is EventStatus.DRAFT
    draft = store.get_event(conn, ORIGINAL).draft
    additional = store.save_draft(conn, draft)
    assert store.approve_event(conn, additional, 1, acknowledged_duplicates=(ORIGINAL,))
    with pytest.raises(store.PossibleDuplicateOfApproved) as refreshed:
        store.approve_event(conn, supplement, 1, acknowledged_duplicates=(ORIGINAL,))
    assert set(refreshed.value.event_ids) == {ORIGINAL, additional}
    assert store.get_event(conn, supplement).status is EventStatus.DRAFT
    acknowledged = refreshed.value.event_ids
    assert store.approve_event(conn, supplement, 1, acknowledged_duplicates=acknowledged)


def test_v4_upgrade_preserves_records_and_exposures(conn):
    draft = DEMO_EVENTS[0][1]
    store.save_draft(conn, draft, "DRAFT-V4")
    store.save_draft(conn, draft, "REJECTED-V4")
    store.reject_event(conn, "REJECTED-V4", 1)
    # Recreate the version 4 parent table around realistic child rows.
    conn.execute("PRAGMA foreign_keys = OFF")
    definition = """
        CREATE TABLE training_events_v4 (
            event_id TEXT PRIMARY KEY,
            status TEXT NOT NULL CHECK (status IN ('draft', 'approved', 'rejected')),
            event_date TEXT NOT NULL, event_type TEXT NOT NULL, training_context TEXT NOT NULL,
            weapon_system_id TEXT NOT NULL, weapon_name TEXT NOT NULL, location_unit TEXT,
            created_at TEXT NOT NULL, decided_at TEXT, revision INTEGER NOT NULL,
            intake_source TEXT NOT NULL CHECK (intake_source IN ('manual', 'ai_live', 'ai_replay')),
            reconstructed_from TEXT
        )
    """
    conn.execute(definition)
    columns = ", ".join(store._LEGACY_COLUMNS)
    conn.execute(f"INSERT INTO training_events_v4 SELECT {columns} FROM training_events")
    conn.execute("DROP TABLE training_events")
    conn.execute("ALTER TABLE training_events_v4 RENAME TO training_events")
    conn.execute("PRAGMA user_version = 4")
    conn.execute("PRAGMA foreign_keys = ON")
    queries = [
        f"SELECT {columns} FROM training_events ORDER BY event_id",
        "SELECT * FROM crews ORDER BY crew_id",
        "SELECT * FROM crew_members ORDER BY crew_id, person_id",
        "SELECT * FROM participant_exposures ORDER BY event_id, person_id",
    ]
    before = [list(conn.execute(query)) for query in queries]
    store.init_db(conn)
    assert [list(conn.execute(query)) for query in queries] == before
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 5
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
