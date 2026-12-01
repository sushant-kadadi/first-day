"""Build results/README.md from every results/<repo>/onboarding_report.json."""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

OUTCOME = {
    "success": "✅ success",
    "partial": "🟡 partial",
    "blocked": "⛔ blocked",
    "incomplete": "⚪ incomplete",
}


def _mins(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    return f"{seconds / 60:.1f} min"


def load(results_dir: Path) -> list[dict]:
    rows = []
    for path in sorted(results_dir.glob("*/onboarding_report.json")):
        data = json.loads(path.read_text())
        friction = data.get("friction", [])
        sev = {
            s: sum(1 for f in friction if f.get("severity") == s)
            for s in ("blocker", "major", "minor", "nit")
        }
        rows.append(
            {
                "dir": path.parent.name,
                "target": data.get("target", path.parent.name),
                "score": data.get("score", 0),
                "outcome": data.get("outcome", "incomplete"),
                "tests_at": data.get("milestones", {}).get("tests_passed"),
                "elapsed": data.get("elapsed_seconds"),
                "sev": sev,
                "top": friction[0]["summary"] if friction else "",
                "model": data.get("model", ""),
            }
        )
    return sorted(rows, key=lambda r: -r["score"])


def render(rows: list[dict], run_date: str) -> str:
    lines = [
        "# Onboarding benchmark results",
        "",
        f"_Last run: {run_date}. Each repo was onboarded by first-day with no prior context, "
        "following only its own docs, on a fresh Ubuntu GitHub Actions runner._",
        "",
        "These scores reflect one automated run and an agent's view of the docs, not the "
        "quality of the projects. Many friction items are small and easy to fix.",
        "",
        "| Repo | Score | Result | Tests passing after "
        "| Friction (blocker/major/minor/nit) | Report |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        s = r["sev"]
        counts = f"{s['blocker']} / {s['major']} / {s['minor']} / {s['nit']}"
        name = r["target"].removeprefix("https://github.com/").removesuffix(".git")
        lines.append(
            f"| `{name}` | {r['score']} | {OUTCOME.get(r['outcome'], r['outcome'])} | "
            f"{_mins(r['tests_at'])} | {counts} | [report]({r['dir']}/ONBOARDING_REPORT.md) |"
        )
    if rows:
        lines += ["", f"_Model: {rows[0]['model']}_", ""]
    return "\n".join(lines)


def main(results_dir: str = "results") -> None:
    root = Path(results_dir)
    rows = load(root)
    (root / "README.md").write_text(render(rows, date.today().isoformat()))
    print(f"Summarized {len(rows)} reports into {root / 'README.md'}")


if __name__ == "__main__":
    main(*sys.argv[1:])
