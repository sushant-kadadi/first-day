import asyncio
import json

import pytest

pytest.importorskip("mcp")

from first_day.mcp_server import build_server  # noqa: E402


def _tools(server) -> dict:
    tools = server.list_tools()
    tools = asyncio.run(tools) if asyncio.iscoroutine(tools) else tools
    return {t.name: t for t in tools}


def _call(server, name, args) -> dict:
    result = asyncio.run(server.call_tool(name, args))
    content = result.content if hasattr(result, "content") else result[0]
    return json.loads(content[0].text)


def test_read_only_server_has_no_run_tool():
    tools = _tools(build_server(allow_run=False))
    assert set(tools) == {"list_skills", "detect_stack", "check_command", "read_report"}
    for t in tools.values():
        assert t.annotations.read_only_hint is True


def test_run_scope_adds_onboard_marked_not_read_only():
    tools = _tools(build_server(allow_run=True))
    assert "onboard" in tools
    assert tools["onboard"].annotations.read_only_hint is False


def test_check_command_and_detect_stack(tmp_path):
    server = build_server()
    assert _call(server, "check_command", {"command": "pytest -q"}) == {
        "allowed": True,
        "reason": "",
    }
    blocked = _call(server, "check_command", {"command": "cat ~/.ssh/id_rsa"})
    assert blocked["allowed"] is False and "credentials" in blocked["reason"]
    (tmp_path / "go.mod").write_text("module x\n")
    assert _call(server, "detect_stack", {"path": str(tmp_path)})["skills"] == ["go"]


def test_read_report(tmp_path):
    (tmp_path / "onboarding_report.json").write_text(
        json.dumps({"target": "a/b", "outcome": "partial", "score": 66, "friction": []})
    )
    out = _call(build_server(), "read_report", {"path": str(tmp_path)})
    assert out["outcome"] == "partial" and out["score"] == 66
    assert "error" in _call(build_server(), "read_report", {"path": "/etc/passwd"})
