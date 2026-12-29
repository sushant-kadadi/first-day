"""Command-line entry point: `first-day <repo>`."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from importlib import resources
from pathlib import Path

from . import __version__
from .agent import DEFAULT_MODEL
from .models import Session
from .report import onboarding_score, write_reports
from .runner import run_session
from .sandbox import DockerSandbox, LocalSandbox, Sandbox
from .skills import detect, load_skills
from .workspace import WorkspaceError, normalize_target, prepare

DEFAULT_IMAGE = "first-day/sandbox:latest"
ICONS = {
    "think": "💭",
    "list_dir": "📂",
    "read_file": "📖",
    "search": "🔎",
    "run_command": "▶️ ",
    "log_friction": "⚠️ ",
    "record_milestone": "🏁",
    "load_skill": "🧰",
    "finish": "✅",
}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="first-day",
        description="Onboard an AI agent to a repo like a new hire, and get a report of everything "
        "that got in its way.",
        epilog="Other commands: 'first-day metrics owner/repo' computes DORA and DX Core 4 from "
        "GitHub data; 'first-day dashboard' builds an HTML dashboard from metrics history; "
        "'first-day eval' scores the agent against known repos; 'first-day mcp' serves the "
        "tools over MCP.",
    )
    p.add_argument("target", help="GitHub URL, owner/repo shorthand, or local path")
    p.add_argument("--ref", help="Branch or tag to check out (remote repos only)")
    p.add_argument("--goal", help="Override the day-one goal given to the agent")
    p.add_argument(
        "--out", default="first-day-report", help="Output directory (default: %(default)s)"
    )
    p.add_argument("--model", default=os.environ.get("FIRST_DAY_MODEL", DEFAULT_MODEL))
    p.add_argument("--max-turns", type=int, default=60)
    p.add_argument(
        "--sandbox",
        choices=["docker", "local"],
        default="docker",
        help="Where commands run. 'local' runs on this machine; only use it on a "
        "disposable CI runner.",
    )
    p.add_argument("--image", default=DEFAULT_IMAGE, help="Docker image for the sandbox")
    p.add_argument(
        "--skills",
        action="append",
        default=[],
        metavar="DIR",
        help="Extra skills folder (DIR/<name>/SKILL.md); repeatable. Skills inside the target "
        "repo are never loaded.",
    )
    p.add_argument("--yes", action="store_true", help="Skip the confirmation for --sandbox local")
    p.add_argument("--quiet", action="store_true", help="Only print the final summary")
    p.add_argument("--export", default="", help="Comma-separated exporters: otel,splunk,webhook")
    p.add_argument("--history", help="Append this run's metrics to a JSON-lines history file")
    p.add_argument("--version", action="version", version=f"first-day {__version__}")
    return p


def ensure_image(image: str) -> None:
    if subprocess.run(["docker", "image", "inspect", image], capture_output=True).returncode == 0:
        return
    if image != DEFAULT_IMAGE:
        return  # let `docker run` pull it
    print(f"Building sandbox image {image} (first run only)...", file=sys.stderr)
    dockerfile = resources.files("first_day").joinpath("sandbox.Dockerfile")
    with resources.as_file(dockerfile) as path:
        subprocess.run(
            ["docker", "build", "-t", image, "-f", str(path), str(path.parent)], check=True
        )


def make_sandbox(args: argparse.Namespace, workdir: Path) -> Sandbox:
    if args.sandbox == "docker":
        if not DockerSandbox.available():
            sys.exit(
                "Docker isn't available. Start Docker, or use --sandbox local on a "
                "disposable machine."
            )
        ensure_image(args.image)
        return DockerSandbox(workdir, args.image)
    if not args.yes:
        answer = input(
            "--sandbox local runs the repo's setup commands directly on this "
            "machine. Continue? [y/N] "
        )
        if answer.strip().lower() not in {"y", "yes"}:
            sys.exit("Aborted.")
    return LocalSandbox(workdir)


def build_metrics_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="first-day metrics",
        description="Compute DORA and DX Core 4 metrics from a GitHub repo's history.",
    )
    p.add_argument("repo", help="owner/repo or GitHub URL")
    p.add_argument("--days", type=int, default=30, help="Time window (default: %(default)s)")
    p.add_argument("--environment", default="production", help="Deployment environment name")
    p.add_argument(
        "--survey",
        help="JSON file with survey results (dxi, "
        "pct_time_new_capabilities, perceived_rate_of_delivery, ...)",
    )
    p.add_argument("--export", default="", help="Comma-separated exporters: otel,splunk,webhook")
    p.add_argument("--history", help="Append the snapshot to a JSON-lines history file")
    p.add_argument("--out", help="Also write the snapshot to this JSON file")
    p.add_argument(
        "--backfill-weeks",
        type=int,
        default=1,
        help="Also compute weekly snapshots for this many past weeks (one data fetch)",
    )
    return p


def metrics_main(argv: list[str]) -> int:
    from .metrics.github import GitHubCollector

    args = build_metrics_parser().parse_args(argv)
    survey = json.loads(Path(args.survey).read_text()) if args.survey else None
    import urllib.error

    try:
        collector = GitHubCollector(args.repo, args.days, environment=args.environment)
        snaps = collector.collect_series(max(1, args.backfill_weeks), survey)
    except urllib.error.HTTPError as e:
        hint = " Set GITHUB_TOKEN to raise the API rate limit." if e.code in (403, 429) else ""
        print(f"GitHub API error {e.code} for {args.repo}.{hint}", file=sys.stderr)
        return 2
    snap = snaps[-1]
    for m in snap.metrics:
        value = "—" if m.value is None else f"{m.value:g}"
        flag = "" if m.source == "system" else f"  [{m.source}]"
        print(f"{m.name:46} {value:>10} {m.unit}{flag}")
    if args.out:
        Path(args.out).write_text(json.dumps(snap.to_dict(), indent=2))
    if args.history:
        from .metrics.exporters import JsonFileExporter

        for older in snaps[:-1]:
            JsonFileExporter(args.history).export(older)
    return _publish(snap, args.export, args.history)


def dashboard_main(argv: list[str]) -> int:
    from .dashboard import write_site

    p = argparse.ArgumentParser(
        prog="first-day dashboard", description="Build a static HTML metrics dashboard."
    )
    p.add_argument("--history", default="results/history.jsonl")
    p.add_argument("--out", default="site")
    p.add_argument("--title", default="first-day metrics")
    args = p.parse_args(argv)
    print(f"Dashboard: {write_site(args.history, args.out, args.title)}")
    return 0


def _publish(snap, export: str, history: str | None) -> int:
    from .metrics.exporters import JsonFileExporter, export_all

    if history:
        JsonFileExporter(history).export(snap)
    errors = export_all(snap, [e.strip() for e in export.split(",") if e.strip()])
    for err in errors:
        print(f"export failed: {err}", file=sys.stderr)
    return 1 if errors else 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "metrics":
        return metrics_main(argv[1:])
    if argv and argv[0] == "dashboard":
        return dashboard_main(argv[1:])
    if argv and argv[0] == "eval":
        from .evals import eval_main

        return eval_main(argv[1:])
    if argv and argv[0] == "mcp":
        from .mcp_server import mcp_main

        return mcp_main(argv[1:])
    args = build_parser().parse_args(argv)
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("Set ANTHROPIC_API_KEY to run first-day.", file=sys.stderr)
        return 2

    import anthropic  # imported late so --help works without the SDK configured

    try:
        workdir = prepare(args.target, args.ref)
    except WorkspaceError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    session = Session(target=normalize_target(args.target), model=args.model)
    skills = load_skills([Path(d) for d in args.skills])
    detected = detect(workdir, skills)
    if detected and not args.quiet:
        print(f"🧰 stack: {', '.join(s.name for s in detected)}", flush=True)

    def on_event(kind: str, text: str) -> None:
        if args.quiet:
            return
        first_line = text.splitlines()[0] if text else ""
        print(f"{ICONS.get(kind, '•')} {first_line[:140]}", flush=True)

    try:
        with make_sandbox(args, workdir) as sandbox:
            run_session(
                anthropic.Anthropic(),
                workdir,
                sandbox,
                session,
                skills=skills,
                goal=args.goal,
                max_turns=args.max_turns,
                on_event=on_event,
            )
    except KeyboardInterrupt:
        print("\nInterrupted; writing a partial report.", file=sys.stderr)
        session.outcome = "incomplete"
    finally:
        shutil.rmtree(workdir.parent, ignore_errors=True)

    md_path, json_path = write_reports(session, Path(args.out))
    from .metrics.onboarding import from_session

    snap = from_session(session)
    (Path(args.out) / "metrics.json").write_text(json.dumps(snap.to_dict(), indent=2))
    _publish(snap, args.export, args.history)
    print()
    print(
        f"Outcome: {session.outcome} · score {onboarding_score(session)}/100 · "
        f"{len(session.friction)} friction items · {session.elapsed()}s · "
        f"est. ${session.cost_usd():.2f}"
    )
    print(f"Report:  {md_path}")
    print(f"JSON:    {json_path}")
    return 0 if session.outcome == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main())
