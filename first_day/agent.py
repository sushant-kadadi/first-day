"""The agent loop: Claude explores the repo through tools until it calls `finish`."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any, Protocol

from .models import Session
from .prompts import SYSTEM_PROMPT, kickoff_message
from .tools import TOOL_SCHEMAS, ToolBox

DEFAULT_MODEL = "claude-sonnet-5-5"
MAX_NUDGES = 2
NUDGE = "Keep going with the onboarding steps, or call `finish` if you are done or blocked."


class MessagesClient(Protocol):
    """The subset of `anthropic.Anthropic().messages` the agent uses."""

    def create(self, **kwargs: Any) -> Any: ...


def _block_to_dict(block: Any) -> dict:
    if isinstance(block, dict):
        return block
    if hasattr(block, "model_dump"):
        return block.model_dump(exclude_none=True)
    raise TypeError(f"Unexpected content block: {block!r}")


def _short(args: dict) -> str:
    if "command" in args:
        return args["command"]
    if "path" in args:
        return args["path"]
    if "summary" in args:
        return args["summary"]
    return json.dumps(args)[:100]


class OnboardingAgent:
    def __init__(
        self,
        client: MessagesClient,
        toolbox: ToolBox,
        session: Session,
        model: str = DEFAULT_MODEL,
        max_turns: int = 60,
        max_tokens: int = 4096,
        on_event: Callable[[str, str], None] | None = None,
        skills_index: str = "",
    ):
        self.client = client
        self.toolbox = toolbox
        self.session = session
        self.model = model
        self.max_turns = max_turns
        self.max_tokens = max_tokens
        self.on_event = on_event or (lambda kind, text: None)
        self.skills_index = skills_index

    def run(self, goal: str | None = None) -> Session:
        messages: list[dict] = [
            {"role": "user", "content": kickoff_message(self.session.target, goal)}
        ]
        # The persona is identical across runs, so it's cached; the skills index depends on
        # the repo, so it goes after the cache breakpoint.
        system = [{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}]
        if self.skills_index:
            system.append({"type": "text", "text": self.skills_index})
        nudges = 0

        while self.session.turns < self.max_turns and not self.toolbox.finished:
            self.session.turns += 1
            turn_start = time.monotonic()
            response = self.client.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                system=system,
                tools=TOOL_SCHEMAS,
                messages=messages,
            )
            model_ms = round((time.monotonic() - turn_start) * 1000)
            usage = getattr(response, "usage", None)
            tin = (getattr(usage, "input_tokens", 0) or 0) if usage is not None else 0
            tout = (getattr(usage, "output_tokens", 0) or 0) if usage is not None else 0
            tcache = (getattr(usage, "cache_read_input_tokens", 0) or 0) if usage else 0
            self.session.input_tokens += tin
            self.session.output_tokens += tout
            self.session.cache_read_tokens += tcache
            span = {
                "turn": self.session.turns,
                "model_ms": model_ms,
                "input_tokens": tin,
                "output_tokens": tout,
                "cache_read_tokens": tcache,
                "tools": [],
            }
            self.session.trace.append(span)

            blocks = [_block_to_dict(b) for b in response.content]
            messages.append({"role": "assistant", "content": blocks})

            tool_results = []
            for block in blocks:
                if block.get("type") == "text" and block.get("text", "").strip():
                    self.on_event("think", block["text"].strip())
                elif block.get("type") == "tool_use":
                    name, args = block["name"], block.get("input") or {}
                    self.on_event(name, _short(args))
                    tool_start = time.monotonic()
                    output = self.toolbox.call(name, args)
                    span["tools"].append(
                        {
                            "name": name,
                            "ms": round((time.monotonic() - tool_start) * 1000),
                            "error": output.startswith(("Error:", "BLOCKED")),
                        }
                    )
                    tool_results.append(
                        {"type": "tool_result", "tool_use_id": block["id"], "content": output}
                    )

            if tool_results:
                messages.append({"role": "user", "content": tool_results})
                nudges = 0
                continue

            if self.toolbox.finished:
                break
            if nudges >= MAX_NUDGES:
                break
            nudges += 1
            messages.append(
                {
                    "role": "user",
                    "content": NUDGE,
                }
            )

        if not self.toolbox.finished:
            self.session.outcome = "incomplete"
            self.session.summary = self.session.summary or (
                f"The agent stopped after {self.session.turns} turns without finishing."
            )
            self.session.finished_at = time.time()
        return self.session
