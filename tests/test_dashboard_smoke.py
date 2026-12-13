"""Exercise the viewer in memory. No server, local market data or GPU required."""

from pathlib import Path

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]


def test_missing_warehouse_shows_setup_hint(tmp_path, monkeypatch):
    monkeypatch.setenv("QL_HOME", str(tmp_path))
    app = AppTest.from_file(str(ROOT / "dashboard/app.py"), default_timeout=20).run()
    assert not app.exception
    assert "QL_HOME" in app.info[0].value
    assert not (tmp_path / "warehouse/quantlake.duckdb").exists()


def _render_warning_summary():
    from pathlib import Path

    from dashboard.warning_page import show_warnings

    show_warnings("BTCUSDT", Path("unused.duckdb"), Path.cwd())


def test_warning_tabs_render_from_repository_only(monkeypatch):
    monkeypatch.setenv("QL_WARNING_RUNS", str(ROOT / "reports/early-warning"))
    app = AppTest.from_function(_render_warning_summary, default_timeout=20).run()
    assert not app.exception and not app.error
    assert "4318 synchronized hours" in app.caption[0].value
    assert len(app.radio[0].options) == 4
    for question in app.radio[0].options[1:]:
        app.radio[0].set_value(question).run()
        assert not app.exception and not app.error
        assert app.radio[0].value == question
