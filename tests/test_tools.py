from first_day.tools import TOOL_SCHEMAS


def test_schemas_have_unique_names():
    names = [t["name"] for t in TOOL_SCHEMAS]
    assert len(names) == len(set(names))
    assert {"run_command", "log_friction", "finish"} <= set(names)


def test_list_and_read(toolbox, session):
    listing = toolbox.call("list_dir", {"path": "."})
    assert "README.md" in listing and "app.py" in listing
    readme = toolbox.call("read_file", {"path": "README.md"})
    assert "pip install -r requirements.txt" in readme
    assert session.docs_read == ["README.md"]


def test_paths_cannot_escape_repo(toolbox):
    assert toolbox.call("read_file", {"path": "../../etc/passwd"}).startswith("Error:")
    assert toolbox.call("list_dir", {"path": "/"}).startswith("Error:")


def test_search(toolbox):
    out = toolbox.call("search", {"pattern": r"def add", "glob": "*.py"})
    assert "app.py:1" in out
    assert toolbox.call("search", {"pattern": "("}).startswith("Error: Invalid regex")


def test_run_command_records_steps(toolbox, session):
    ok = toolbox.call("run_command", {"command": "echo hello"})
    assert "exit code 0" in ok and "hello" in ok
    bad = toolbox.call("run_command", {"command": "cat requirements.txt"})
    assert "exit code 1" in bad
    assert [s.ok for s in session.steps] == [True, False]


def test_run_command_timeout(toolbox, session):
    out = toolbox.call("run_command", {"command": "sleep 5", "timeout_seconds": 1})
    assert "TIMED OUT" in out
    assert session.steps[-1].timed_out


def test_friction_and_milestones(toolbox, session):
    toolbox.call(
        "log_friction",
        {"category": "missing_docs", "severity": "major", "summary": "requirements.txt is missing"},
    )
    assert toolbox.call(
        "log_friction", {"category": "other", "severity": "huge", "summary": "x"}
    ).startswith("Error:")
    toolbox.call("record_milestone", {"milestone": "tests_passed"})
    assert len(session.friction) == 1
    assert "tests_passed" in session.milestones


def test_unknown_tool_and_bad_args(toolbox):
    assert toolbox.call("rm_rf", {}).startswith("Error: unknown tool")
    assert toolbox.call("read_file", {"nope": 1}).startswith("Error: bad arguments")
