import json
from pathlib import Path

from first_day.cli import build_parser
from first_day.models import FrictionItem, Session, StepRecord
from first_day.report import onboarding_score, render_markdown, write_reports
from first_day.workspace import normalize_target, prepare


def make_session() -> Session:
    s = Session(target="acme/widgets", model="test-model")
    s.outcome = "partial"
    s.summary = "Got tests running after a detour."
    s.steps = [
        StepRecord("make setup", 2, 3.0, "No rule to make target"),
        StepRecord("pytest", 0, 12.5),
    ]
    s.friction = [
        FrictionItem(
            "wrong_docs", "major", "`make setup` doesn't exist", evidence="make: *** No rule"
        ),
        FrictionItem("environment", "nit", "Python version not stated"),
    ]
    s.milestones = {"tests_passed": 95.0}
    s.suggestions = ["Fix the Makefile reference"]
    return s


def test_score():
    s = make_session()
    assert onboarding_score(s) == 70  # 100 - 12 - 1 = 87, capped at 70 for partial
    s.outcome = "success"
    assert onboarding_score(s) == 87


def test_markdown_sections():
    md = render_markdown(make_session())
    for heading in (
        "## Summary",
        "## Milestones",
        "## Friction log",
        "## Top recommendations",
        "## Command timeline",
    ):
        assert heading in md
    assert md.index("`make setup` doesn't exist") < md.index("Python version not stated")
    assert "| Tests passed | 1m 35s |" in md


def test_write_reports(tmp_path: Path):
    md, js = write_reports(make_session(), tmp_path)
    data = json.loads(js.read_text())
    assert data["score"] == 70
    assert data["steps"][1]["ok"] is True
    assert md.read_text().startswith("# first-day onboarding report")


def test_normalize_target(tmp_path: Path):
    assert normalize_target("acme/widgets") == "https://github.com/acme/widgets.git"
    assert normalize_target("https://gitlab.com/a/b") == "https://gitlab.com/a/b"
    assert normalize_target(str(tmp_path)) == str(tmp_path)


def test_prepare_copies_local_repo(repo: Path):
    copy = prepare(str(repo))
    assert (copy / "README.md").exists()
    assert copy != repo


def test_cli_parser_defaults():
    args = build_parser().parse_args(["acme/widgets"])
    assert args.sandbox == "docker" and args.max_turns == 60
