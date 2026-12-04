"""Compute DORA and DX Core 4 metrics from a GitHub repository's history.

Uses only the GitHub REST API (pull requests, releases, deployments). Where a
repo doesn't record what a metric strictly needs (for example, no deployment
records), a clearly labelled proxy is used instead and marked `source="proxy"`.

Survey-based Core 4 metrics (Developer Experience Index, % time on new
capabilities) can't be derived from Git data; pass them in with `survey=`.
"""

from __future__ import annotations

import json
import os
import re
import statistics
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from .model import Metric, MetricsSnapshot

API = "https://api.github.com"
MAX_PAGES = 30
MAX_STATUS_LOOKUPS = 60  # keeps API usage bounded for busy repos
FAILED_STATES = {"failure", "error"}
REVERT = re.compile(r"^revert\b", re.IGNORECASE)
HOTFIX = re.compile(r"\b(hotfix|hot-fix)\b", re.IGNORECASE)

Fetch = Callable[[str], list | dict]


def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def http_fetch(token: str | None = None) -> Fetch:
    token = token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")

    def fetch(url: str):
        req = urllib.request.Request(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "first-day-metrics",
                **({"Authorization": f"Bearer {token}"} if token else {}),
            },
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())

    return fetch


class GitHubCollector:
    def __init__(
        self,
        repo: str,
        days: int = 30,
        fetch: Fetch | None = None,
        now: datetime | None = None,
        environment: str = "production",
    ):
        self.repo = repo.removeprefix("https://github.com/").removesuffix(".git").strip("/")
        self.days = days
        self.fetch = fetch or http_fetch()
        self.now = now or datetime.now(timezone.utc)
        self.since = self.now - timedelta(days=days)
        self.environment = environment

    # -- data -----------------------------------------------------------------
    def _pages(self, path: str, params: dict, stop: Callable[[dict], bool] | None = None):
        for page in range(1, MAX_PAGES + 1):
            query = urllib.parse.urlencode({**params, "per_page": 100, "page": page})
            items = self.fetch(f"{API}/repos/{self.repo}/{path}?{query}")
            if not items:
                return
            for item in items:
                if stop and stop(item):
                    return
                yield item
            if len(items) < 100:
                return

    def merged_prs(self, since: datetime | None = None) -> list[dict]:
        since = since or self.since

        def too_old(pr: dict) -> bool:
            updated = _parse(pr.get("updated_at"))
            return updated is not None and updated < since

        prs = self._pages(
            "pulls", {"state": "closed", "sort": "updated", "direction": "desc"}, stop=too_old
        )
        return [p for p in prs if (m := _parse(p.get("merged_at"))) and m >= since]

    def releases(self, since: datetime | None = None) -> list[dict]:
        since = since or self.since

        def too_old(rel: dict) -> bool:  # newest first
            t = _parse(rel.get("published_at") or rel.get("created_at"))
            return t is not None and t < since - timedelta(days=30)

        rels = self._pages("releases", {}, stop=too_old)
        return [
            r
            for r in rels
            if not r.get("draft") and (t := _parse(r.get("published_at"))) and t >= since
        ]

    def deployments(self, since: datetime | None = None) -> list[dict]:
        since = since or self.since

        def too_old(dep: dict) -> bool:  # newest first
            t = _parse(dep.get("created_at"))
            return t is not None and t < since

        recent = list(self._pages("deployments", {"environment": self.environment}, stop=too_old))
        for d in recent[:MAX_STATUS_LOOKUPS]:
            statuses = self.fetch(d["statuses_url"]) if d.get("statuses_url") else []
            d["_state"] = statuses[0]["state"] if statuses else None  # newest first
        # Only deployments whose outcome we looked up count toward failure rates.
        return recent

    # -- metrics --------------------------------------------------------------
    def collect(self, survey: dict | None = None) -> MetricsSnapshot:
        """Metrics for the window ending now."""
        return self.collect_series(1, survey)[-1]

    def collect_series(self, weeks: int = 1, survey: dict | None = None) -> list[MetricsSnapshot]:
        """One snapshot per week for the last `weeks` weeks, from a single fetch of the data.

        Fetching once and slicing locally keeps API usage flat no matter how many
        weeks of history are backfilled.
        """
        earliest = self.now - timedelta(days=self.days + 7 * (weeks - 1))
        prs = self.merged_prs(earliest)
        releases = self.releases(earliest)
        deployments = self.deployments(earliest)
        snaps = []
        for k in range(weeks - 1, -1, -1):
            as_of = self.now - timedelta(weeks=k)
            snap = self._compute(prs, releases, deployments, as_of)
            snap.add(*survey_metrics(survey or {}))
            snaps.append(snap)
        return snaps

    def _compute(self, all_prs, all_releases, all_deployments, now: datetime) -> MetricsSnapshot:
        since = now - timedelta(days=self.days)

        def within(ts: str | None) -> bool:
            t = _parse(ts)
            return t is not None and since <= t <= now

        prs = [p for p in all_prs if within(p.get("merged_at"))]
        releases = [r for r in all_releases if within(r.get("published_at"))]
        deployments = [d for d in all_deployments if within(d.get("created_at"))]
        # A PR merged in the window may ship in a release after it, up to `now`.
        shipped_releases = [
            r for r in all_releases if (t := _parse(r.get("published_at"))) and since <= t <= now
        ]
        weeks = self.days / 7
        snap = MetricsSnapshot(repo=self.repo, window_days=self.days, collected_at=now.timestamp())

        # Deployment frequency (DORA; Core 4 Speed secondary)
        if deployments:
            snap.add(
                Metric(
                    "dora.deployment_frequency",
                    round(len(deployments) / weeks, 2),
                    "per_week",
                    "dora",
                    "throughput",
                    "system",
                    f"'{self.environment}' deployments",
                )
            )
        else:
            snap.add(
                Metric(
                    "dora.deployment_frequency",
                    round(len(releases) / weeks, 2),
                    "per_week",
                    "dora",
                    "throughput",
                    "proxy",
                    "No deployment records; using published releases",
                )
            )

        # Lead time for changes: PR opened -> first release after merge (or merge).
        release_times = sorted(_parse(r["published_at"]) for r in shipped_releases)
        lead_hours, used_release = [], False
        for pr in prs:
            opened, merged = _parse(pr["created_at"]), _parse(pr["merged_at"])
            shipped = next((t for t in release_times if t >= merged), None)
            used_release = used_release or shipped is not None
            lead_hours.append(((shipped or merged) - opened).total_seconds() / 3600)
        snap.add(
            Metric(
                "dora.lead_time_for_changes",
                round(statistics.median(lead_hours), 2) if lead_hours else None,
                "hours",
                "dora",
                "throughput",
                "system" if used_release else "proxy",
                "Median PR open -> release"
                if used_release
                else "Median PR open -> merge (no releases)",
            )
        )

        # Change failure rate and recovery time.
        reverts = [
            p
            for p in prs
            if REVERT.match(p.get("title", ""))
            or HOTFIX.search(p.get("title", ""))
            or any(HOTFIX.search(lbl.get("name", "")) for lbl in p.get("labels", []))
        ]
        checked = [d for d in deployments if "_state" in d]
        if checked:
            failed = [d for d in checked if d.get("_state") in FAILED_STATES]
            cfr = Metric(
                "dora.change_failure_rate",
                round(len(failed) / len(checked), 3),
                "ratio",
                "dora",
                "stability",
                "system",
                "Failed / total deployments",
            )
            recovery = self._recovery_hours(checked)
        else:
            cfr = Metric(
                "dora.change_failure_rate",
                round(len(reverts) / len(prs), 3) if prs else None,
                "ratio",
                "dora",
                "stability",
                "proxy",
                "Revert or hotfix PRs / merged PRs",
            )
            recovery = None
        snap.add(cfr)
        snap.add(
            Metric(
                "dora.failed_deployment_recovery_time",
                recovery,
                "hours",
                "dora",
                "stability",
                "system" if recovery is not None else "proxy",
                "" if recovery is not None else "Needs deployment status records",
            )
        )

        # Core 4 Speed key metric: diffs per engineer, at team level only.
        authors = {
            p["user"]["login"]
            for p in prs
            if p.get("user")
            and p["user"].get("type") != "Bot"
            and not p["user"]["login"].endswith("[bot]")
        }
        human_prs = [p for p in prs if p.get("user", {}).get("login") in authors]
        snap.add(
            Metric(
                "core4.speed.diffs_per_engineer",
                round(len(human_prs) / len(authors) / weeks, 2) if authors else None,
                "per_week",
                "core4",
                "speed",
                "system",
                f"{len(human_prs)} merged PRs from {len(authors)} contributors; team level",
            ),
            Metric(
                "core4.speed.lead_time",
                snap.value("dora.lead_time_for_changes"),
                "hours",
                "core4",
                "speed",
                snap.get("dora.lead_time_for_changes").source,
            ),
            Metric(
                "core4.speed.deployment_frequency",
                snap.value("dora.deployment_frequency"),
                "per_week",
                "core4",
                "speed",
                snap.get("dora.deployment_frequency").source,
            ),
            Metric(
                "core4.quality.change_failure_rate",
                cfr.value,
                "ratio",
                "core4",
                "quality",
                cfr.source,
                cfr.note,
            ),
        )
        return snap

    def _recovery_hours(self, deployments: list[dict]) -> float | None:
        ordered = sorted(deployments, key=lambda d: d["created_at"])
        gaps = []
        for i, d in enumerate(ordered):
            if d.get("_state") not in FAILED_STATES:
                continue
            fix = next((n for n in ordered[i + 1 :] if n.get("_state") == "success"), None)
            if fix:
                gaps.append(
                    (_parse(fix["created_at"]) - _parse(d["created_at"])).total_seconds() / 3600
                )
        return round(statistics.median(gaps), 2) if gaps else None


SURVEY_FIELDS = {
    "dxi": ("core4.effectiveness.dxi", "score", "effectiveness", "Developer Experience Index"),
    "pct_time_new_capabilities": (
        "core4.impact.pct_time_new_capabilities",
        "ratio",
        "impact",
        "Share of engineering time on new capabilities",
    ),
    "perceived_rate_of_delivery": ("core4.speed.perceived_rate_of_delivery", "score", "speed", ""),
    "perceived_software_quality": (
        "core4.quality.perceived_software_quality",
        "score",
        "quality",
        "",
    ),
    "satisfaction": (
        "space.satisfaction.developer_satisfaction",
        "score",
        "satisfaction_and_wellbeing",
        "",
    ),
}


def survey_metrics(survey: dict) -> list[Metric]:
    """Hook for numbers only a developer survey can provide."""
    out = []
    for key, (name, unit, dimension, note) in SURVEY_FIELDS.items():
        if survey.get(key) is not None:
            framework = name.split(".")[0]
            out.append(Metric(name, float(survey[key]), unit, framework, dimension, "survey", note))
    return out
