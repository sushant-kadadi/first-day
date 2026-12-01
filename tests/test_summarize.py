import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "summarize", Path(__file__).parents[1] / "scripts" / "summarize.py"
)
summarize = importlib.util.module_from_spec(spec)
spec.loader.exec_module(summarize)


def write(dirpath: Path, target: str, score: int, outcome: str, friction: list) -> None:
    dirpath.mkdir(parents=True)
    (dirpath / "onboarding_report.json").write_text(
        json.dumps(
            {
                "target": target,
                "score": score,
                "outcome": outcome,
                "friction": friction,
                "milestones": {"tests_passed": 120.0},
                "model": "claude-test",
            }
        )
    )


def test_summary_table(tmp_path: Path):
    write(
        tmp_path / "a__low",
        "https://github.com/a/low.git",
        40,
        "blocked",
        [{"severity": "blocker", "summary": "missing env var"}],
    )
    write(tmp_path / "b__high", "https://github.com/b/high.git", 90, "success", [])
    rows = summarize.load(tmp_path)
    assert [r["score"] for r in rows] == [90, 40]
    md = summarize.render(rows, "2026-12-01")
    assert "| `b/high` | 90 | ✅ success | 2.0 min | 0 / 0 / 0 / 0 |" in md
    assert "[report](a__low/ONBOARDING_REPORT.md)" in md
