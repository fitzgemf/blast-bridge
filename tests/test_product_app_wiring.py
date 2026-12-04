"""Regression coverage for the app's evidence and history wiring."""

import ast
from contextlib import closing
from datetime import date
from pathlib import Path

from streamlit.testing.v1 import AppTest
from streamlit.util import calc_hash

from blastbridge.product import store
from blastbridge.product.models import EventStatus

ROOT = Path(__file__).resolve().parents[1]


def test_app_analyst_exposes_draft_and_approved_source_records(tmp_path, monkeypatch):
    monkeypatch.setenv("BLASTBRIDGE_DB", str(tmp_path / "app.sqlite"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.syspath_prepend(str(ROOT / "app"))
    at = AppTest.from_file(str(ROOT / "app/streamlit_app.py"), default_timeout=60)
    at.session_state["analysis_as_of"] = date(2026, 10, 19)

    at.run()
    assert not at.exception
    button = next(
        button for button in at.button if button.label == "Find possible duplicate records"
    )
    button.click().run()

    assert not at.exception
    assert "EVT-DEMO-S1+EVT-DEMO-S2" in at.session_state["reconstructions"]


def test_occupational_history_page_is_hidden_and_linked_from_profile() -> None:
    source = (ROOT / "app/streamlit_app.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    pages = next(
        node.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "PAGES" for target in node.targets)
    )
    assert isinstance(pages, ast.Dict)
    page = next(
        value
        for key, value in zip(pages.keys, pages.values, strict=True)
        if isinstance(key, ast.Constant) and key.value == "occupational"
    )
    assert isinstance(page, ast.Call)
    assert ast.unparse(page.func) == "st.Page"
    assert ast.unparse(page.args[0]) == "occupational_history"
    assert {arg.arg: ast.literal_eval(arg.value) for arg in page.keywords} == {
        "title": "Occupational history",
        "url_path": "occupational-history",
        "visibility": "hidden",
    }

    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    assert "open_occupational_history(person_id)" in ast.unparse(functions["history"])
    opener = ast.unparse(functions["open_occupational_history"])
    assert "st.session_state['occupational_person_id'] = person_id" in opener
    assert "st.session_state['occupational_origin'] = origin" in opener
    assert "st.switch_page(PAGES['occupational'])" in opener
    history_page = ast.unparse(functions["occupational_history"])
    assert "open_history(person_id)" in history_page
    assert "'Unit Intelligence', PAGES['unit']" in history_page
    for name in ("unit_person_row", "unit_finding_details"):
        assert "open_occupational_history(row.person_id, origin='unit')" in ast.unparse(
            functions[name]
        )
    assert "overview.shared_candidates" in ast.unparse(functions["unit_shared_events"])


def test_occupational_downloads_share_the_displayed_history() -> None:
    source = (ROOT / "app/streamlit_app.py").read_text(encoding="utf-8")
    page = next(
        node
        for node in ast.parse(source).body
        if isinstance(node, ast.FunctionDef) and node.name == "occupational_history"
    )
    history_builds = [
        node
        for node in ast.walk(page)
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "build_person_history"
    ]
    assert len(history_builds) == 1
    assert any(
        isinstance(node, ast.Assign)
        and node.value is history_builds[0]
        and [ast.unparse(target) for target in node.targets] == ["history"]
        for node in ast.walk(page)
    )
    downloads = [
        arg
        for node in ast.walk(page)
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "st.download_button"
        for arg in node.keywords
        if arg.arg == "data"
    ]
    assert [ast.unparse(arg.value) for arg in downloads] == [
        "render_history_pdf(export_history)",
        "history_json(export_history)",
    ]
    display = ast.unparse(page)
    summary_call = (
        "ui.occupational_summary_html(view.summary, view.period.end, filtered=is_filtered)"
    )
    assert summary_call in display
    assert "occupational_filter_controls(history, weapon_names)" in display
    assert "export_history = history" in display
    assert "export_history = view" in display
    assert "Report generated: {history.generated_on" in display
    assert "Records through: {history.period.end" in display


def test_unit_page_is_visible_after_home_and_shares_the_unit_overview() -> None:
    source = (ROOT / "app/streamlit_app.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    pages = next(
        node.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "PAGES" for target in node.targets)
    )
    assert isinstance(pages, ast.Dict)
    assert [ast.literal_eval(key) for key in pages.keys if key is not None][:3] == [
        "dashboard",
        "unit",
        "history",
    ]
    home, unit = pages.values[:2]
    assert isinstance(home, ast.Call)
    assert any(arg.arg == "default" and ast.literal_eval(arg.value) for arg in home.keywords)
    assert isinstance(unit, ast.Call)
    assert ast.unparse(unit.func) == "st.Page"
    assert ast.unparse(unit.args[0]) == "unit_intelligence"
    assert {arg.arg: ast.literal_eval(arg.value) for arg in unit.keywords} == {
        "title": "Unit Intelligence",
        "url_path": "unit",
        "icon": ":material/monitoring:",
    }
    dashboard = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "unit_intelligence"
    )
    calls = [ast.unparse(node.func) for node in ast.walk(dashboard) if isinstance(node, ast.Call)]
    assert calls.count("build_unit_overview") == 1
    assert "all_readiness" in calls
    assert "trailing_period" in calls
    assert "unit_report_export(overview)" in ast.unparse(dashboard)
    export = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "unit_report_export"
    )
    rendered = ast.unparse(export)
    assert "build_unit_report(overview," in rendered
    assert "render_unit_report_pdf(report)" in rendered
    assert "unit_report_json(report)" in rendered


def _demo_app(tmp_path, monkeypatch):
    db_path = tmp_path / "resolution.sqlite"
    monkeypatch.setenv("BLASTBRIDGE_DB", str(db_path))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.syspath_prepend(str(ROOT / "app"))
    at = AppTest.from_file(str(ROOT / "app/streamlit_app.py"), default_timeout=60)
    at.session_state["analysis_as_of"] = date(2026, 10, 19)
    at.run()
    assert not at.exception
    return at, db_path


def _show_callable_page(at, path):
    # AppTest.switch_page accepts file-based pages. Callable pages use the URL-path hash.
    at._page_hash = calc_hash(path)
    at.run()
    at._page_hash = ""
    assert not at.exception


def _button(at, label):
    return next(button for button in at.button if button.label == label)


def _import_sample(at):
    _button(at, "Use fictional sample file").click().run()
    assert not at.exception
    preview = " ".join(item.value for item in at.markdown)
    assert 'Ready for review</div><div class="bb-history-value">3' in preview
    assert 'Needs attention</div><div class="bb-history-value">1' in preview
    assert "participant &quot;Jordan Pyke&quot; — no unique roster match" in preview
    _button(at, "Create 3 review drafts").click().run()
    assert not at.exception


def test_resolution_pages_registered_and_return_to_entry_points():
    tree = ast.parse((ROOT / "app/streamlit_app.py").read_text(encoding="utf-8"))
    pages = next(
        node.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "PAGES" for target in node.targets)
    )
    assert isinstance(pages, ast.Dict)
    registered = {
        key.value: value
        for key, value in zip(pages.keys, pages.values, strict=True)
        if isinstance(key, ast.Constant)
    }
    for path in ("resolve", "import"):
        page = registered[path]
        assert isinstance(page, ast.Call)
        options = {arg.arg: ast.literal_eval(arg.value) for arg in page.keywords}
        assert options["url_path"] == path
        assert options["visibility"] == "hidden"
    callbacks = {
        node.name: ast.unparse(node) for node in tree.body if isinstance(node, ast.FunctionDef)
    }
    assert "PAGES['unit']" in callbacks["go_back_from_resolution"]
    assert "PAGES['person']" in callbacks["go_back_from_resolution"]
    assert "open_review(" in callbacks["go_back_from_resolution"]
    assert "'resolve' if from_resolution else 'inbox'" in callbacks["import_external_records"]


def test_sample_import_and_correction_approval_update_history(tmp_path, monkeypatch):
    at, db_path = _demo_app(tmp_path, monkeypatch)
    at.session_state["resolve_original_id"] = "EVT-DEMO-03"
    at.session_state["resolve_origin"] = "unit"
    _show_callable_page(at, "resolve")
    assert _button(at, "← Unit Intelligence")
    _button(at, "Import external records").click().run()
    assert _button(at, "← Resolve supplemental evidence")

    _import_sample(at)
    _button(at, "Resolve EVT-DEMO-03").click().run()
    assert not at.exception
    assert _button(at, "← Unit Intelligence")
    assert any("Documented by Demo Range Control" in item.value for item in at.markdown)
    _button(at, "Create correction draft").click().run()
    assert not at.exception
    _button(at, "Approve correction").click().run()
    assert not at.exception
    assert all(button.label != "Resolve with supplemental evidence" for button in at.button)
    with closing(store.connect(db_path)) as conn:
        original = store.get_event(conn, "EVT-DEMO-03")
        assert original.status is EventStatus.SUPERSEDED
        history = store.member_history(conn, "FIC-010")
        corrected = next(entry for entry in history if entry.event_id == original.superseded_by)
        assert corrected.physical_event_count == 10


def test_duplicate_requires_review_checkbox(tmp_path, monkeypatch):
    at, db_path = _demo_app(tmp_path, monkeypatch)
    _show_callable_page(at, "inbox")
    _button(at, "Import external records").click().run()
    _import_sample(at)
    with closing(store.connect(db_path)) as conn:
        event_id = store.find_external_event(conn, "Demo Range Control (fictional):RANGE-0623-L3")
    assert event_id is not None
    at.session_state["review_event_id"] = event_id
    _show_callable_page(at, "review")
    _button(at, "Approve").click().run()
    assert not at.exception
    assert _button(at, "Approve").proto.disabled
    next(
        widget for widget in at.checkbox if widget.label == "This is a separate training event"
    ).check().run()
    assert not _button(at, "Approve").proto.disabled
    with closing(store.connect(db_path)) as conn:
        original = store.get_event(conn, "EVT-DEMO-03")
        additional = store.save_draft(conn, original.draft)
        acknowledged = (original.event_id,)
        assert store.approve_event(conn, additional, 1, acknowledged_duplicates=acknowledged)
    _button(at, "Approve").click().run()
    assert not at.exception
    assert _button(at, "Approve").proto.disabled
    refreshed = next(
        widget for widget in at.checkbox if widget.label == "This is a separate training event"
    )
    assert not refreshed.value
    assert additional in at.session_state["duplicate_review"][2]
    refreshed.check().run()
    _button(at, "Approve").click().run()
    with closing(store.connect(db_path)) as conn:
        assert store.get_event(conn, event_id).status is EventStatus.APPROVED


def test_unrelated_entry_and_cancel_clear_manual_supplement_context():
    tree = ast.parse((ROOT / "app/streamlit_app.py").read_text(encoding="utf-8"))
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    clearing = "st.session_state.pop('manual_supplement_for', None)"
    assert ast.unparse(functions["open_proposed_draft"].body[0]) == clearing
    cancel = next(
        node
        for node in ast.walk(functions["new_event"])
        if isinstance(node, ast.If) and ast.unparse(node.test) == "right.button('Cancel')"
    )
    assert clearing in ast.unparse(cancel)
    entry_condition = "current_page == 'new' and previous_page not in ('new', 'resolve')"
    navigation = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.If) and ast.unparse(node.test) == entry_condition
    )
    assert clearing in ast.unparse(navigation)
