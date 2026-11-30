"""Command-line entry point: `first-day <repo>`."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from importlib import resources
from pathlib import Path

from . import __version__
from .agent import DEFAULT_MODEL, OnboardingAgent
from .models import Session
from .report import onboarding_score, write_reports
from .sandbox import DockerSandbox, LocalSandbox, Sandbox
from .tools import ToolBox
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
    "finish": "✅",
}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="first-day",
        description="Onboard an AI agent to a repo like a new hire, and get a report of everything "
        "that got in its way.",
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
    p.add_argument("--yes", action="store_true", help="Skip the confirmation for --sandbox local")
    p.add_argument("--quiet", action="store_true", help="Only print the final summary")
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


def main(argv: list[str] | None = None) -> int:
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

    def on_event(kind: str, text: str) -> None:
        if args.quiet:
            return
        first_line = text.splitlines()[0] if text else ""
        print(f"{ICONS.get(kind, '•')} {first_line[:140]}", flush=True)

    try:
        with make_sandbox(args, workdir) as sandbox:
            toolbox = ToolBox(workdir, sandbox, session)
            agent = OnboardingAgent(
                anthropic.Anthropic(),
                toolbox,
                session,
                model=args.model,
                max_turns=args.max_turns,
                on_event=on_event,
            )
            agent.run(args.goal)
    except KeyboardInterrupt:
        print("\nInterrupted; writing a partial report.", file=sys.stderr)
        session.outcome = "incomplete"
    finally:
        shutil.rmtree(workdir.parent, ignore_errors=True)

    md_path, json_path = write_reports(session, Path(args.out))
    print()
    print(
        f"Outcome: {session.outcome} · score {onboarding_score(session)}/100 · "
        f"{len(session.friction)} friction items · {session.elapsed()}s"
    )
    print(f"Report:  {md_path}")
    print(f"JSON:    {json_path}")
    return 0 if session.outcome == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main())
