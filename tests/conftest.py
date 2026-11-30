from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from first_day.models import Session
from first_day.sandbox import LocalSandbox
from first_day.tools import ToolBox

FIXTURE = Path(__file__).parent / "fixtures" / "sample_repo"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    dest = tmp_path / "repo"
    shutil.copytree(FIXTURE, dest)
    return dest


@pytest.fixture
def session() -> Session:
    return Session(target="sample_repo", model="test-model")


@pytest.fixture
def toolbox(repo: Path, session: Session) -> ToolBox:
    return ToolBox(repo, LocalSandbox(repo), session)


def tool_use(id_: str, name: str, **args) -> dict:
    return {"type": "tool_use", "id": id_, "name": name, "input": args}


def text(t: str) -> dict:
    return {"type": "text", "text": t}


class FakeClient:
    """Replays scripted assistant turns and records every request it receives."""

    def __init__(self, turns: list[list[dict]]):
        self._turns = list(turns)
        self.requests: list[dict] = []
        self.messages = self

    def create(self, **kwargs):
        # Snapshot the messages: the agent keeps appending to the same list.
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        content = self._turns.pop(0) if self._turns else [text("I'm done.")]
        stop = "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn"
        return SimpleNamespace(
            content=content,
            stop_reason=stop,
            usage=SimpleNamespace(input_tokens=100, output_tokens=20),
        )
