"""Turn one onboarding run into metrics, mapped onto SPACE and Core 4.

An onboarding run is a single, synthetic developer journey, so these are
*signals*, not replacements for org-wide DORA numbers or a DXI survey. Each
metric says so in its `source` and `note`.
"""

from __future__ import annotations

from ..models import SEVERITIES, Session
from ..report import onboarding_score
from .model import Metric, MetricsSnapshot


def _hours(seconds: float | None) -> float | None:
    return None if seconds is None else round(seconds / 3600, 3)


def from_session(session: Session) -> MetricsSnapshot:
    steps = session.steps
    failed = sum(1 for s in steps if not s.ok)
    first_build = session.milestones.get("build_passed", session.milestones.get("tests_passed"))
    blockers = sum(1 for f in session.friction if f.severity == "blocker")

    snap = MetricsSnapshot(repo=session.target)
    snap.add(
        Metric(
            "onboarding.score",
            onboarding_score(session),
            "score",
            "onboarding",
            "overall",
            "onboarding",
            "0-100; 100 = docs got a new hire to green with no friction",
        ),
        Metric(
            "onboarding.time_to_first_build",
            _hours(first_build),
            "hours",
            "onboarding",
            "speed",
            "onboarding",
            "Agent time until the project first built (or tests passed)",
        ),
        Metric(
            "onboarding.time_to_tests_passing",
            _hours(session.milestones.get("tests_passed")),
            "hours",
            "onboarding",
            "speed",
            "onboarding",
        ),
        Metric(
            "onboarding.success",
            1.0 if session.outcome == "success" else 0.0,
            "ratio",
            "onboarding",
            "outcome",
            "onboarding",
        ),
        Metric(
            "onboarding.commands_run",
            float(len(steps)),
            "count",
            "onboarding",
            "activity",
            "onboarding",
        ),
    )
    for sev in SEVERITIES:
        count = sum(1 for f in session.friction if f.severity == sev)
        snap.add(
            Metric(
                f"onboarding.friction.{sev}",
                float(count),
                "count",
                "onboarding",
                "friction",
                "onboarding",
            )
        )

    # SPACE mapping: onboarding is mostly an Efficiency & flow and Activity story.
    snap.add(
        Metric(
            "space.efficiency_flow.onboarding_interruptions",
            float(len(session.friction)),
            "count",
            "space",
            "efficiency_and_flow",
            "onboarding",
            "Friction points a newcomer hit while following the docs",
        ),
        Metric(
            "space.efficiency_flow.failed_step_ratio",
            round(failed / len(steps), 3) if steps else None,
            "ratio",
            "space",
            "efficiency_and_flow",
            "onboarding",
            "Share of documented commands that failed",
        ),
        Metric(
            "space.activity.setup_commands",
            float(len(steps)),
            "count",
            "space",
            "activity",
            "onboarding",
            "Commands needed to get going; fewer is better",
        ),
    )
    # Core 4 Effectiveness: onboarding friction is a driver behind the DXI, but
    # it is not the DXI itself, which needs a developer survey.
    snap.add(
        Metric(
            "core4.effectiveness.onboarding_blockers",
            float(blockers),
            "count",
            "core4",
            "effectiveness",
            "onboarding",
            "Onboarding blockers; a DXI driver signal, not the survey-based DXI",
        ),
    )
    return snap
