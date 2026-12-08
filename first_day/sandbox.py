"""Where the agent's shell commands run.

`DockerSandbox` (the default) mounts the workspace copy into a disposable
container, so setup scripts can't touch your machine. `LocalSandbox` runs
commands directly in the workspace copy and is meant for CI runners that are
already disposable.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

MAX_OUTPUT_CHARS = 12_000
# Never hand these to the repo's setup commands. The repo is untrusted input: a malicious
# setup script shouldn't be able to read the operator's API keys from its environment.
SECRET_ENV_NAME = re.compile(
    r"(API_KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|PRIVATE_KEY|^ANTHROPIC_|^AWS_|^GH_|"
    r"^GITHUB_|^SPLUNK_HEC|^OTEL_EXPORTER_OTLP_HEADERS)",
    re.I,
)


def scrubbed_env(env: dict[str, str] | None = None) -> dict[str, str]:
    """The current environment minus anything that looks like a credential."""
    source = os.environ if env is None else env
    return {k: v for k, v in source.items() if not SECRET_ENV_NAME.search(k)}


@dataclass
class CommandResult:
    exit_code: int
    output: str
    duration_seconds: float
    timed_out: bool = False


def _truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n\n... [{len(text) - limit} characters truncated] ...\n\n{text[-half:]}"


class Sandbox:
    workdir: Path

    def start(self) -> None:  # pragma: no cover - trivial
        pass

    def stop(self) -> None:  # pragma: no cover - trivial
        pass

    def run(self, command: str, timeout: int = 600) -> CommandResult:
        raise NotImplementedError

    def __enter__(self) -> Sandbox:
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()


def _exec(
    argv: list[str], timeout: int, cwd: Path | None = None, env: dict[str, str] | None = None
) -> CommandResult:
    start = time.monotonic()
    try:
        proc = subprocess.run(
            argv,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            errors="replace",
            env=env,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        return CommandResult(proc.returncode, _truncate(out), round(time.monotonic() - start, 2))
    except subprocess.TimeoutExpired as e:
        out = (
            (e.stdout or b"").decode(errors="replace")
            if isinstance(e.stdout, bytes)
            else (e.stdout or "")
        )
        return CommandResult(
            124,
            _truncate(out + f"\n[timed out after {timeout}s]"),
            round(time.monotonic() - start, 2),
            timed_out=True,
        )


class LocalSandbox(Sandbox):
    def __init__(self, workdir: Path):
        self.workdir = workdir

    def run(self, command: str, timeout: int = 600) -> CommandResult:
        return _exec(["bash", "-lc", command], timeout, cwd=self.workdir, env=scrubbed_env())


class DockerSandbox(Sandbox):
    """A long-lived container with the workspace mounted at /workspace."""

    def __init__(self, workdir: Path, image: str = "first-day/sandbox:latest"):
        self.workdir = workdir
        self.image = image
        self.name = f"first-day-{uuid.uuid4().hex[:8]}"
        self._started = False

    @staticmethod
    def available() -> bool:
        if not shutil.which("docker"):
            return False
        return subprocess.run(["docker", "info"], capture_output=True).returncode == 0

    def start(self) -> None:
        argv = [
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            self.name,
            "-v",
            f"{self.workdir}:/workspace",
            "-w",
            "/workspace",
            self.image,
            "sleep",
            "infinity",
        ]
        result = _exec(argv, timeout=300)
        if result.exit_code != 0:
            raise RuntimeError(f"Could not start sandbox container: {result.output}")
        self._started = True

    def stop(self) -> None:
        if self._started:
            subprocess.run(["docker", "rm", "-f", self.name], capture_output=True)
            self._started = False

    def run(self, command: str, timeout: int = 600) -> CommandResult:
        return _exec(["docker", "exec", self.name, "bash", "-lc", command], timeout)
