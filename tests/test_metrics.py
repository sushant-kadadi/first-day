import json
from datetime import datetime, timedelta, timezone

import pytest

from first_day.dashboard import latest_by_repo, load_history, render, write_site
from first_day.metrics.exporters import (
    ExportError,
    JsonFileExporter,
    OtlpHttpExporter,
    SplunkHecExporter,
    WebhookExporter,
    export_all,
)
from first_day.metrics.github import GitHubCollector, survey_metrics
from first_day.metrics.model import Metric, MetricsSnapshot
from first_day.metrics.onboarding import from_session
from first_day.models import FrictionItem, Session, StepRecord

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def iso(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).isoformat().replace("+00:00", "Z")


def pr(n, opened, merged, title="Add feature", login="alice", labels=()):
    return {
        "number": n,
        "title": title,
        "created_at": iso(opened),
        "merged_at": iso(merged),
        "updated_at": iso(merged),
        "user": {"login": login, "type": "User"},
        "labels": [{"name": lbl} for lbl in labels],
    }


class FakeGitHub:
    def __init__(self, pulls=(), releases=(), deployments=(), statuses=None):
        self.data = {
            "pulls": list(pulls),
            "releases": list(releases),
            "deployments": list(deployments),
        }
        self.statuses = statuses or {}
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        if url.startswith("status:"):
            return self.statuses.get(url, [])
        for key, items in self.data.items():
            if f"/{key}?" in url:
                return items if "page=1&" in url or url.endswith("page=1") else []
        raise AssertionError(url)


# -- onboarding ---------------------------------------------------------------


def test_onboarding_metrics_map_to_frameworks():
    s = Session(target="acme/widgets", model="m")
    s.outcome = "success"
    s.milestones = {"build_passed": 1800.0, "tests_passed": 2700.0}
    s.steps = [StepRecord("make", 0, 1.0), StepRecord("make test", 2, 1.0)]
    s.friction = [
        FrictionItem("environment", "blocker", "no docker"),
        FrictionItem("wrong_docs", "minor", "typo"),
    ]
    snap = from_session(s)
    assert snap.value("onboarding.time_to_first_build") == 0.5
    assert snap.value("space.efficiency_flow.failed_step_ratio") == 0.5
    assert snap.value("core4.effectiveness.onboarding_blockers") == 1
    assert snap.value("onboarding.friction.minor") == 1
    assert {m.source for m in snap.metrics} == {"onboarding"}


# -- GitHub collector ---------------------------------------------------------


def test_dora_from_releases_and_prs_uses_proxies():
    gh = FakeGitHub(
        pulls=[
            pr(1, 10, 9),
            pr(2, 6, 5, login="bob"),
            pr(3, 4, 3, title='Revert "Add x"'),
            pr(4, 2, 1, login="dependabot[bot]"),
        ],
        releases=[
            {"published_at": iso(8), "draft": False},
            {"published_at": iso(2), "draft": False},
        ],
    )
    snap = GitHubCollector("acme/widgets", days=14, fetch=gh, now=NOW).collect()
    assert snap.value("dora.deployment_frequency") == 1.0  # 2 releases / 2 weeks
    assert snap.get("dora.deployment_frequency").source == "proxy"
    assert snap.value("dora.change_failure_rate") == 0.25  # 1 revert / 4 merged PRs
    assert snap.get("dora.lead_time_for_changes").source == "system"
    # 3 human PRs from alice and bob over 2 weeks.
    assert snap.value("core4.speed.diffs_per_engineer") == 0.75
    assert snap.value("core4.quality.change_failure_rate") == 0.25


def test_dora_from_deployments():
    deps = [
        {"created_at": iso(6), "statuses_url": "status:1"},
        {"created_at": iso(5), "statuses_url": "status:2"},
        {"created_at": iso(4.5), "statuses_url": "status:3"},
        {"created_at": iso(1), "statuses_url": "status:4"},
    ]
    statuses = {
        "status:1": [{"state": "success"}],
        "status:2": [{"state": "failure"}],
        "status:3": [{"state": "success"}],
        "status:4": [{"state": "success"}],
    }
    gh = FakeGitHub(pulls=[pr(1, 3, 2)], deployments=deps, statuses=statuses)
    snap = GitHubCollector("acme/widgets", days=7, fetch=gh, now=NOW).collect()
    assert snap.value("dora.deployment_frequency") == 4.0
    assert snap.get("dora.deployment_frequency").source == "system"
    assert snap.value("dora.change_failure_rate") == 0.25
    assert snap.value("dora.failed_deployment_recovery_time") == 12.0


def test_old_prs_are_ignored_and_pagination_stops():
    gh = FakeGitHub(pulls=[pr(1, 3, 2), pr(2, 60, 50)])
    snap = GitHubCollector(
        "https://github.com/acme/widgets.git", days=7, fetch=gh, now=NOW
    ).collect()
    assert snap.repo == "acme/widgets"
    assert "1 merged PRs" in snap.get("core4.speed.diffs_per_engineer").note


def test_survey_hook():
    metrics = {m.name: m for m in survey_metrics({"dxi": 71, "pct_time_new_capabilities": 0.45})}
    assert metrics["core4.effectiveness.dxi"].value == 71
    assert metrics["core4.impact.pct_time_new_capabilities"].source == "survey"


# -- exporters ----------------------------------------------------------------


def snapshot():
    s = MetricsSnapshot("acme/widgets", 30, collected_at=1_764_547_200.0)
    s.add(
        Metric("dora.lead_time_for_changes", 20.5, "hours", "dora", "throughput"),
        Metric("core4.effectiveness.dxi", None, "score", "core4", "effectiveness", "survey"),
    )
    return s


class Capture:
    def __init__(self):
        self.calls = []

    def __call__(self, url, body, headers):
        self.calls.append((url, body, headers))
        return 200


def test_splunk_hec_one_event_per_metric():
    cap = Capture()
    SplunkHecExporter("https://splunk:8088/", "tok", "devex", post=cap).export(snapshot())
    url, body, headers = cap.calls[0]
    assert url == "https://splunk:8088/services/collector/event"
    assert headers["Authorization"] == "Splunk tok"
    events = [json.loads(line) for line in body.decode().splitlines()]
    assert len(events) == 2 and events[0]["index"] == "devex"
    assert events[0]["event"]["name"] == "dora.lead_time_for_changes"


def test_otlp_payload_skips_missing_values():
    cap = Capture()
    OtlpHttpExporter("http://collector:4318", headers={"x-key": "1"}, post=cap).export(snapshot())
    url, body, headers = cap.calls[0]
    assert url == "http://collector:4318/v1/metrics" and headers["x-key"] == "1"
    metrics = json.loads(body)["resourceMetrics"][0]["scopeMetrics"][0]["metrics"]
    assert [m["name"] for m in metrics] == ["first_day.dora.lead_time_for_changes"]
    point = metrics[0]["gauge"]["dataPoints"][0]
    assert point["asDouble"] == 20.5 and point["timeUnixNano"] == "1764547200000000000"


def test_webhook_and_missing_config(monkeypatch):
    cap = Capture()
    WebhookExporter("https://hooks.example/x", post=cap).export(snapshot())
    assert json.loads(cap.calls[0][1])["source"] == "first-day"
    monkeypatch.delenv("SPLUNK_HEC_URL", raising=False)
    with pytest.raises(ExportError):
        SplunkHecExporter()
    errors = export_all(snapshot(), ["splunk", "nope"])
    assert errors[0].startswith("splunk: Set SPLUNK_HEC_URL")
    assert "Unknown exporter 'nope'" in errors[1]


# -- history and dashboard ----------------------------------------------------


def test_history_and_dashboard(tmp_path):
    hist = tmp_path / "history.jsonl"
    older = MetricsSnapshot("acme/widgets", collected_at=1_764_000_000.0)
    older.add(Metric("onboarding.score", 55, "score", "onboarding", "overall", "onboarding"))
    JsonFileExporter(hist).export(older)
    JsonFileExporter(hist).export(snapshot())
    history = load_history(hist)
    assert len(history) == 2
    merged = latest_by_repo(history)["acme/widgets"]
    assert merged.value("onboarding.score") == 55
    assert merged.value("dora.lead_time_for_changes") == 20.5

    page = render(history)
    assert "acme/widgets" in page and "20.5h" in page and "55" in page
    assert "<polyline" in page  # trend chart rendered
    index = write_site(hist, tmp_path / "site")
    assert index.read_text().startswith("<!DOCTYPE html>")


def test_weekly_series_from_one_fetch():
    gh = FakeGitHub(
        pulls=[pr(1, 20, 19), pr(2, 10, 9), pr(3, 3, 2)],
        releases=[{"published_at": iso(1), "draft": False}],
    )
    collector = GitHubCollector("acme/widgets", days=7, fetch=gh, now=NOW)
    snaps = collector.collect_series(3)
    assert len(snaps) == 3
    assert [s.collected_at for s in snaps] == sorted(s.collected_at for s in snaps)
    # Each weekly window only counts PRs merged inside it.
    notes = [s.get("core4.speed.diffs_per_engineer").note for s in snaps]
    assert notes == ["1 merged PRs from 1 contributors; team level"] * 3
    # The release only exists for the latest window.
    assert snaps[-1].get("dora.lead_time_for_changes").source == "system"
    assert snaps[0].get("dora.lead_time_for_changes").source == "proxy"
    # One fetch per endpoint, regardless of weeks.
    assert len([u for u in gh.urls if "/pulls?" in u]) == 1


def test_dashboard_hides_empty_onboarding_section(tmp_path):
    s = snapshot()
    page = render([s])
    assert "Onboarding (first-day run)" not in page
    assert "DX Core 4" in page


def test_dashboard_hides_empty_trend_charts():
    from first_day.dashboard import render
    from first_day.metrics.model import Metric, MetricsSnapshot

    snap = MetricsSnapshot(repo="o/r", window_days=30)
    snap.add(Metric("dora.deployment_frequency", 1.0, "per_week", "dora", "throughput", "proxy"))
    page = render([snap], "t")
    assert "Deployment frequency" in page
    assert "<h3>Onboarding score</h3>" not in page
