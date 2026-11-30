from conftest import FakeClient, text, tool_use

from first_day.agent import OnboardingAgent


def scripted_day_one() -> list[list[dict]]:
    return [
        [text("Let me look around."), tool_use("t1", "list_dir", path=".")],
        [tool_use("t2", "read_file", path="README.md")],
        [tool_use("t3", "run_command", command="pip install -r requirements.txt")],
        [
            tool_use(
                "t4",
                "log_friction",
                category="missing_docs",
                severity="major",
                summary="README asks for requirements.txt, which doesn't exist",
                suggestion="Add requirements.txt with pytest, or update the README.",
            )
        ],
        [tool_use("t5", "run_command", command="python -m pytest -q")],
        [tool_use("t6", "record_milestone", milestone="tests_passed")],
        [
            tool_use(
                "t7",
                "finish",
                outcome="partial",
                summary="Tests pass, but the documented install step fails.",
                suggestions=["Add requirements.txt"],
            )
        ],
    ]


def test_full_session(toolbox, session):
    client = FakeClient(scripted_day_one())
    events = []
    agent = OnboardingAgent(client, toolbox, session, on_event=lambda k, t: events.append(k))
    result = agent.run()

    assert result.outcome == "partial"
    assert result.turns == 7
    assert len(result.steps) == 2 and not result.steps[0].ok
    assert result.friction[0].severity == "major"
    assert result.suggestions == ["Add requirements.txt"]
    assert result.input_tokens == 700
    assert "think" in events and "finish" in events

    # Every tool_use got a matching tool_result in the next request.
    second = client.requests[1]["messages"]
    assert second[-1]["content"][0]["tool_use_id"] == "t1"
    # System prompt is sent with prompt caching enabled.
    assert client.requests[0]["system"][0]["cache_control"] == {"type": "ephemeral"}


def test_nudges_then_stops_when_agent_goes_quiet(toolbox, session):
    client = FakeClient([[text("Hmm.")], [text("Still thinking.")], [text("...")]])
    result = OnboardingAgent(client, toolbox, session).run()
    assert result.outcome == "incomplete"
    assert result.turns == 3
    assert "Keep going" in client.requests[1]["messages"][-1]["content"]


def test_respects_max_turns(toolbox, session):
    turns = [[tool_use(f"t{i}", "list_dir", path=".")] for i in range(10)]
    result = OnboardingAgent(FakeClient(turns), toolbox, session, max_turns=3).run()
    assert result.turns == 3
    assert result.outcome == "incomplete"
