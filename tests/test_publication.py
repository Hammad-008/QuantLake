"""Check the public study, documentation and handoff without a local warehouse."""

import json
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile

import pytest

from dashboard.warning_results import available_runs, load_results
from notebooks.package_code import package
from reports import verify

ROOT = Path(__file__).resolve().parents[1]
PUBLISHED = ROOT / "reports/early-warning"


def test_published_findings(capsys):
    verify.check_sources()
    verify.audit()
    verify.timing()
    verify.warning_models()
    output = capsys.readouterr().out
    assert "723,964,031 read" in output
    assert "0.488 available, 0.610 overlapping" in output
    assert "4,435 coin-hours, 189 high-volatility events" in output
    best = next(line for line in output.splitlines() if line.startswith("tcn-all-rules "))
    assert best.split()[1:] == ["0.03454", "28", "39", "161", "41.8%", "14.8%"]


@pytest.mark.parametrize(
    "field,value,reason",
    [
        ("alerts", "11", "Weekly alert limit"),
        ("events", "999", "Weekly events mismatch"),
        ("brier", "1", "Weekly Brier mismatch"),
        ("week", "", "Invalid weeks"),
    ],
)
def test_verifier_rejects_inconsistent_week(field, value, reason):
    rows = verify.rows("early-warning/summary/metrics.csv")
    fold = next(r for r in rows if r["period"] == "full fold")
    weeks = [
        r
        for r in rows
        if r["variant"] == fold["variant"]
        and r["symbol"] == fold["symbol"]
        and r["period"] == "week"
    ]
    weeks[0][field] = value
    with pytest.raises(ValueError, match=reason):
        verify.reconcile_weeks(fold, weeks)


def test_published_dashboard_summary_is_self_contained(monkeypatch, tmp_path):
    monkeypatch.setenv("QL_WARNING_RUNS", str(PUBLISHED))
    assert available_runs(tmp_path) == [PUBLISHED]
    data = load_results(lambda name: (PUBLISHED / name).read_bytes())
    totals = data["metrics"].query("period == 'full fold'")
    assert set(totals.symbol) == set(data["manifest"]["symbols"])
    assert totals.variant.nunique() == 12
    assert (totals.groupby("variant").hours.sum() == 4435).all()
    assert (totals.groupby("variant").events.sum() == 189).all()


def test_study_constraints_match_recorded_versions():
    versions = json.loads((PUBLISHED / "inputs/manifest.json").read_text(encoding="utf-8"))[
        "versions"
    ]
    lines = (ROOT / "requirements/colab-2025-study.txt").read_text(encoding="utf-8").splitlines()
    assert {line for line in lines if line and not line.startswith("#")} == {
        f"{name}=={version}" for name, version in versions.items()
    }


def test_colab_archive_contains_only_current_study_sources(tmp_path):
    expected = {
        "quantlake/__init__.py",
        "quantlake/warning_export.py",
        "sql/early_warning_panel.sql",
        "requirements-early-warning.txt",
        *(p.relative_to(ROOT).as_posix() for p in (ROOT / "quantlake/early_warning").glob("*.py")),
    }
    with ZipFile(package(tmp_path)) as bundle:
        assert sorted(bundle.namelist()) == sorted(expected)
        for name in expected:
            assert bundle.read(name) == (ROOT / name).read_bytes()


def test_relative_documentation_links():
    pages = [*ROOT.glob("*.md"), *(ROOT / "docs").rglob("*.md"), ROOT / "notebooks/README.md"]
    broken = []
    for page in pages:
        for link in re.findall(r"\]\(([^)\s]+)\)", page.read_text(encoding="utf-8")):
            url = urlsplit(link)
            if url.scheme or url.netloc or not url.path:
                continue
            target = (page.parent / unquote(url.path)).resolve()
            if not target.is_relative_to(ROOT) or not target.exists():
                broken.append(f"{page.relative_to(ROOT)} -> {link}")
    assert not broken, broken
