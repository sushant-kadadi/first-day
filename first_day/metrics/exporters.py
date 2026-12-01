"""Send a MetricsSnapshot somewhere: a file, a webhook, Splunk, or OpenTelemetry.

Built-in exporters are configured with environment variables so secrets never
end up on the command line:

    webhook   FIRST_DAY_WEBHOOK_URL
    splunk    SPLUNK_HEC_URL (e.g. https://splunk:8088), SPLUNK_HEC_TOKEN,
              optional SPLUNK_HEC_INDEX
    otel      OTEL_EXPORTER_OTLP_ENDPOINT (e.g. http://localhost:4318),
              optional OTEL_EXPORTER_OTLP_HEADERS ("key=value,key2=value2")

Third-party exporters plug in through the `first_day.exporters` entry-point
group: a callable that takes no arguments and returns an object with an
`export(snapshot)` method.
"""

from __future__ import annotations

import json
import os
import urllib.request
from collections.abc import Callable
from importlib.metadata import entry_points
from pathlib import Path
from typing import Protocol

from .. import __version__
from .model import MetricsSnapshot

Post = Callable[[str, bytes, dict], int]


class Exporter(Protocol):
    def export(self, snapshot: MetricsSnapshot) -> None: ...


class ExportError(RuntimeError):
    pass


def http_post(url: str, body: bytes, headers: dict) -> int:
    req = urllib.request.Request(url, data=body, method="POST", headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.status


def _require(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise ExportError(f"Set {name} to use this exporter.")
    return value


class JsonFileExporter:
    """Append one JSON line per snapshot; the dashboard reads this history."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def export(self, snapshot: MetricsSnapshot) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as f:
            f.write(json.dumps(snapshot.to_dict()) + "\n")


class WebhookExporter:
    def __init__(self, url: str | None = None, post: Post = http_post):
        self.url = url or _require("FIRST_DAY_WEBHOOK_URL")
        self.post = post

    def export(self, snapshot: MetricsSnapshot) -> None:
        body = json.dumps({"source": "first-day", **snapshot.to_dict()}).encode()
        self.post(self.url, body, {"Content-Type": "application/json"})


class SplunkHecExporter:
    """One HEC event per metric, so each one can be charted with `timechart`."""

    def __init__(
        self,
        url: str | None = None,
        token: str | None = None,
        index: str | None = None,
        post: Post = http_post,
    ):
        self.url = (url or _require("SPLUNK_HEC_URL")).rstrip("/") + "/services/collector/event"
        self.token = token or _require("SPLUNK_HEC_TOKEN")
        self.index = index or os.environ.get("SPLUNK_HEC_INDEX")
        self.post = post

    def export(self, snapshot: MetricsSnapshot) -> None:
        events = []
        for m in snapshot.metrics:
            event = {
                "time": snapshot.collected_at,
                "sourcetype": "first_day:metric",
                "source": "first-day",
                "event": {
                    "repo": snapshot.repo,
                    "window_days": snapshot.window_days,
                    **m.to_dict(),
                },
            }
            if self.index:
                event["index"] = self.index
            events.append(json.dumps(event))
        self.post(
            self.url,
            "\n".join(events).encode(),
            {"Authorization": f"Splunk {self.token}", "Content-Type": "application/json"},
        )


class OtlpHttpExporter:
    """Gauges over OTLP/HTTP JSON; no OpenTelemetry SDK needed.

    Metric names become e.g. `first_day.dora.lead_time_for_changes`, with the
    repo, framework, dimension and source as attributes.
    """

    def __init__(
        self, endpoint: str | None = None, headers: dict | None = None, post: Post = http_post
    ):
        base = endpoint or _require("OTEL_EXPORTER_OTLP_ENDPOINT")
        self.url = base.rstrip("/") + (
            "" if base.rstrip("/").endswith("/v1/metrics") else "/v1/metrics"
        )
        self.headers = (
            headers
            if headers is not None
            else _parse_headers(os.environ.get("OTEL_EXPORTER_OTLP_HEADERS", ""))
        )
        self.post = post

    def payload(self, snapshot: MetricsSnapshot) -> dict:
        ts = str(int(snapshot.collected_at * 1e9))

        def attr(key: str, value: str) -> dict:
            return {"key": key, "value": {"stringValue": value}}

        metrics = [
            {
                "name": f"first_day.{m.name}",
                "unit": m.unit,
                "description": m.note,
                "gauge": {
                    "dataPoints": [
                        {
                            "timeUnixNano": ts,
                            "asDouble": float(m.value),
                            "attributes": [
                                attr("repo", snapshot.repo),
                                attr("framework", m.framework),
                                attr("dimension", m.dimension),
                                attr("source", m.source),
                            ],
                        }
                    ]
                },
            }
            for m in snapshot.metrics
            if m.value is not None
        ]
        return {
            "resourceMetrics": [
                {
                    "resource": {"attributes": [attr("service.name", "first-day")]},
                    "scopeMetrics": [
                        {"scope": {"name": "first-day", "version": __version__}, "metrics": metrics}
                    ],
                }
            ]
        }

    def export(self, snapshot: MetricsSnapshot) -> None:
        self.post(
            self.url,
            json.dumps(self.payload(snapshot)).encode(),
            {"Content-Type": "application/json", **self.headers},
        )


def _parse_headers(raw: str) -> dict:
    pairs = (p.split("=", 1) for p in raw.split(",") if "=" in p)
    return {k.strip(): v.strip() for k, v in pairs}


BUILTIN: dict[str, Callable[[], Exporter]] = {
    "webhook": WebhookExporter,
    "splunk": SplunkHecExporter,
    "otel": OtlpHttpExporter,
}


def get_exporter(name: str) -> Exporter:
    if name in BUILTIN:
        return BUILTIN[name]()
    for ep in entry_points(group="first_day.exporters"):
        if ep.name == name:
            return ep.load()()
    available = sorted(set(BUILTIN) | {ep.name for ep in entry_points(group="first_day.exporters")})
    raise ExportError(f"Unknown exporter '{name}'. Available: {', '.join(available)}")


def export_all(snapshot: MetricsSnapshot, names: list[str]) -> list[str]:
    """Run each named exporter; return error messages instead of failing the run."""
    errors = []
    for name in names:
        try:
            get_exporter(name).export(snapshot)
        except Exception as e:  # noqa: BLE001 - one broken exporter shouldn't stop the rest
            errors.append(f"{name}: {e}")
    return errors
