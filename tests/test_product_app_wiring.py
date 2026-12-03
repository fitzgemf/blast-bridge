"""Regression coverage for the app's evidence and history wiring."""

import ast
from datetime import date
from pathlib import Path

from streamlit.testing.v1 import AppTest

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
    assert "st.switch_page(PAGES['unit'])" in history_page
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
        "render_history_pdf(history)",
        "history_json(history)",
    ]
    display = ast.unparse(page)
    assert "ui.occupational_summary_html(history.summary, history.period.end)" in display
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
