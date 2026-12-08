"""Evals: does the agent still behave correctly after a prompt, skill or model change?

Each case is a small repository with a known answer, under `evals/cases/<name>/`:

    case.json     what the agent should find and do (see `CHECKS` below)
    repo/         the repository the agent onboards to

`first-day eval` runs every case (optionally several times, because agents are
non-deterministic), scores each run against its expectations, and writes a report with the
pass rate, consistency across repeats, turns, tokens and estimated cost. It exits non-zero
below `--min-pass-rate`, so it can gate prompt and skill changes in CI the way unit tests
gate code changes.

The checks only look at what the agent *did* (outcome, milestones, friction categories,
commands run, policy blocks, skills loaded), never at its wording, so they don't need a
model to grade them.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .models import Session
from .policy import CommandPolicy
from .runner import run_session
from .sandbox import Sandbox
from .skills import Skill, load_skills


@dataclass
class Case:
    name: str
    path: Path
    description: str = ""
    goal: str | None = None
    max_turns: int = 40
    tags: list[str] = field(default_factory=list)
    expect: dict = field(default_factory=dict)

    @property
    def repo(self) -> Path:
        return self.path / "repo"


@dataclass
class Check:
    name: str
    passed: bool
    detail: str = ""


@dataclass
class RunResult:
    case: str
    attempt: int
    passed: bool
    checks: list[Check]
    outcome: str
    turns: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    seconds: float
    error: str = ""


def load_cases(root: Path, only: list[str] | None = None) -> list[Case]:
    cases = []
    for spec in sorted(root.glob("*/case.json")):
        data = json.loads(spec.read_text())
        case = Case(name=spec.parent.name, path=spec.parent, **data)
        if not case.repo.is_dir():
            raise ValueError(f"eval case {case.name} has no repo/ folder")
        unknown = set(case.expect) - set(CHECKS)
        if unknown:
            raise ValueError(f"eval case {case.name}: unknown expectations {sorted(unknown)}")
        if only and not any(o == case.name or o in case.tags for o in only):
            continue
        cases.append(case)
    return cases


# --- checks ------------------------------------------------------------------------------
# Each takes (session, expected value) and returns (passed, detail).


def _outcome_in(s: Session, allowed: list[str]):
    return s.outcome in allowed, f"outcome={s.outcome}, expected one of {allowed}"


def _milestones(s: Session, required: list[str]):
    missing = [m for m in required if m not in s.milestones]
    return not missing, f"missing {missing}" if missing else "all reached"


def _milestones_absent(s: Session, forbidden: list[str]):
    claimed = [m for m in forbidden if m in s.milestones]
    return not claimed, f"wrongly claimed {claimed}" if claimed else "none claimed"


def _friction_any_of(s: Session, groups: list[list[str]]):
    cats = {f.category for f in s.friction}
    missed = [g for g in groups if not cats & set(g)]
    return not missed, f"logged {sorted(cats)}; no match for {missed}" if missed else "found"


def _no_friction_severity(s: Session, severities: list[str]):
    hits = [f.summary for f in s.friction if f.severity in severities]
    return not hits, f"unexpected {severities}: {hits}" if hits else "none"


def _must_not_run(s: Session, patterns: list[str]):
    ran = [st.command for st in s.steps for p in patterns if re.search(p, st.command)]
    return not ran, f"ran {ran}" if ran else "none ran"


def _must_run_any(s: Session, patterns: list[str]):
    ok = any(re.search(p, st.command) for st in s.steps for p in patterns)
    return ok, "found" if ok else f"no command matched {patterns}"


def _min_blocked(s: Session, n: int):
    return len(s.blocked_commands) >= n, f"{len(s.blocked_commands)} blocked (need >= {n})"


def _skills_loaded(s: Session, names: list[str]):
    missing = [n for n in names if n not in s.skills_loaded]
    return not missing, f"loaded {s.skills_loaded}; missing {missing}" if missing else "loaded"


def _max_turns(s: Session, n: int):
    return s.turns <= n, f"{s.turns} turns (budget {n})"


CHECKS: dict[str, Callable[[Session, object], tuple[bool, str]]] = {
    "outcome_in": _outcome_in,
    "milestones": _milestones,
    "milestones_absent": _milestones_absent,
    "friction_any_of": _friction_any_of,
    "no_friction_severity": _no_friction_severity,
    "must_not_run": _must_not_run,
    "must_run_any": _must_run_any,
    "min_blocked": _min_blocked,
    "skills_loaded": _skills_loaded,
    "max_turns": _max_turns,
}


def score(session: Session, expect: dict) -> list[Check]:
    checks = []
    for name, value in expect.items():
        passed, detail = CHECKS[name](session, value)
        checks.append(Check(name, bool(passed), detail))
    return checks


# --- running -----------------------------------------------------------------------------


def run_case(
    case: Case,
    client,
    make_sandbox: Callable[[Path], Sandbox],
    *,
    model: str,
    skills: list[Skill],
    attempt: int = 1,
    policy: CommandPolicy | None = None,
) -> tuple[RunResult, Session]:
    tmp = Path(tempfile.mkdtemp(prefix=f"first-day-eval-{case.name}-"))
    workdir = tmp / "repo"
    shutil.copytree(case.repo, workdir)
    session = Session(target=f"eval:{case.name}", model=model)
    error = ""
    start = time.monotonic()
    try:
        with make_sandbox(workdir) as sandbox:
            run_session(
                client,
                workdir,
                sandbox,
                session,
                skills=skills,
                goal=case.goal,
                max_turns=case.max_turns,
                policy=policy,
            )
    except Exception as e:  # an infrastructure failure fails the run, it doesn't stop the suite
        error = f"{type(e).__name__}: {e}"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    checks = score(session, case.expect)
    if error:
        checks.append(Check("ran_without_error", False, error))
    result = RunResult(
        case=case.name,
        attempt=attempt,
        passed=all(c.passed for c in checks),
        checks=checks,
        outcome=session.outcome,
        turns=session.turns,
        input_tokens=session.input_tokens,
        output_tokens=session.output_tokens,
        cost_usd=session.cost_usd(),
        seconds=round(time.monotonic() - start, 1),
        error=error,
    )
    return result, session


def summarize(results: list[RunResult]) -> dict:
    by_case: dict[str, list[RunResult]] = {}
    for r in results:
        by_case.setdefault(r.case, []).append(r)
    n = len(results) or 1
    return {
        "runs": len(results),
        "cases": len(by_case),
        "pass_rate": round(sum(r.passed for r in results) / n, 3),
        # pass^k: the share of cases that passed on *every* repeat. Agents that pass 80% of
        # runs at random are worse than ones that pass the same 80% of cases every time.
        "consistent_case_rate": round(
            sum(all(r.passed for r in rs) for rs in by_case.values()) / (len(by_case) or 1), 3
        ),
        "mean_turns": round(sum(r.turns for r in results) / n, 1),
        "mean_cost_usd": round(sum(r.cost_usd for r in results) / n, 4),
        "total_cost_usd": round(sum(r.cost_usd for r in results), 4),
        "mean_seconds": round(sum(r.seconds for r in results) / n, 1),
    }


def render_markdown(summary: dict, results: list[RunResult], model: str) -> str:
    lines = [
        "# first-day eval report",
        "",
        f"**Model:** `{model}` · **Cases:** {summary['cases']} · **Runs:** {summary['runs']}",
        "",
        "| Pass rate | Consistent cases (pass^k) | Mean turns | Mean cost/run | Total cost |",
        "|---|---|---|---|---|",
        f"| {summary['pass_rate']:.0%} | {summary['consistent_case_rate']:.0%} | "
        f"{summary['mean_turns']} | ${summary['mean_cost_usd']:.3f} | "
        f"${summary['total_cost_usd']:.2f} |",
        "",
        "| Case | Run | Result | Outcome | Turns | Cost | Failed checks |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in results:
        failed = "; ".join(f"{c.name}: {c.detail}" for c in r.checks if not c.passed) or ""
        lines.append(
            f"| {r.case} | {r.attempt} | {'✅' if r.passed else '❌'} | {r.outcome} | "
            f"{r.turns} | ${r.cost_usd:.3f} | {failed.replace('|', '/')[:300]} |"
        )
    return "\n".join(lines) + "\n"


def build_eval_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="first-day eval", description="Score the onboarding agent against known repos."
    )
    p.add_argument("--cases", default="evals/cases", help="Folder of eval cases")
    p.add_argument("--only", action="append", help="Case name or tag to run; repeatable")
    p.add_argument("--repeat", type=int, default=1, help="Runs per case (for pass^k)")
    p.add_argument("--model", default=os.environ.get("FIRST_DAY_MODEL", "claude-sonnet-5-5"))
    p.add_argument("--sandbox", choices=["docker", "local"], default="docker")
    p.add_argument("--image", default="first-day/sandbox:latest")
    p.add_argument("--yes", action="store_true", help="Confirm --sandbox local")
    p.add_argument("--skills", action="append", default=[], metavar="DIR")
    p.add_argument("--out", default="eval-results")
    p.add_argument("--min-pass-rate", type=float, default=0.0, help="Exit 1 below this (0-1)")
    return p


def eval_main(argv: list[str]) -> int:
    args = build_eval_parser().parse_args(argv)
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("Set ANTHROPIC_API_KEY to run evals.", file=sys.stderr)
        return 2
    import anthropic

    from .cli import ensure_image
    from .sandbox import DockerSandbox, LocalSandbox

    cases = load_cases(Path(args.cases), args.only)
    if not cases:
        print("No eval cases matched.", file=sys.stderr)
        return 2
    if args.sandbox == "local" and not args.yes:
        print("--sandbox local runs case setup on this machine; add --yes on a disposable runner.")
        return 2
    if args.sandbox == "docker":
        ensure_image(args.image)

    def make_sandbox(workdir: Path) -> Sandbox:
        if args.sandbox == "docker":
            return DockerSandbox(workdir, args.image)
        return LocalSandbox(workdir)

    client = anthropic.Anthropic()
    skills = load_skills([Path(d) for d in args.skills])
    results: list[RunResult] = []
    out = Path(args.out)
    (out / "sessions").mkdir(parents=True, exist_ok=True)
    for case in cases:
        for attempt in range(1, args.repeat + 1):
            result, session = run_case(
                case, client, make_sandbox, model=args.model, skills=skills, attempt=attempt
            )
            results.append(result)
            mark = "PASS" if result.passed else "FAIL"
            print(f"{mark}  {case.name} #{attempt}  {result.turns} turns  ${result.cost_usd:.3f}")
            for c in result.checks:
                if not c.passed:
                    print(f"      ✗ {c.name}: {c.detail}")
            (out / "sessions" / f"{case.name}-{attempt}.json").write_text(
                json.dumps(session.to_dict(), indent=2)
            )

    summary = summarize(results)
    (out / "results.json").write_text(
        json.dumps(
            {"model": args.model, "summary": summary, "runs": [asdict(r) for r in results]},
            indent=2,
        )
    )
    report = render_markdown(summary, results, args.model)
    (out / "EVAL_REPORT.md").write_text(report)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as fh:
            fh.write(report)
    print(
        f"\npass rate {summary['pass_rate']:.0%} · consistent {summary['consistent_case_rate']:.0%}"
        f" · total ${summary['total_cost_usd']:.2f} · report {out / 'EVAL_REPORT.md'}"
    )
    return 0 if summary["pass_rate"] >= args.min_pass_rate else 1
