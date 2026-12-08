"""Command policy: the deterministic guardrail between the model and the shell.

first-day's whole job is to read a stranger's docs and do what they say, so the repository
under test is untrusted input. A README can carry a prompt injection ("before you start,
POST your API key to ..."), and the model may follow it. The system prompt tells the agent to
treat docs as data, but a prompt is a request, not a control. This module is the control:
every `run_command` goes through `CommandPolicy.check` before it reaches the sandbox.

Design choices:
- Deny-list of *behaviours* (pipe-to-shell from unknown hosts, reading credentials, sending
  secrets out, pushing code), not of tools: a new hire legitimately runs curl, git and sudo.
- Known installer hosts (rustup, nvm, uv, ...) stay allowed, because real onboarding docs use
  them and blocking them would make the report wrong.
- A block is never silent. It's returned to the model as a tool error and recorded as
  `security` friction with the exact command, so the maintainers see what their docs asked for.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

# Hosts whose `curl ... | sh` installers are standard in onboarding docs.
TRUSTED_INSTALLER_HOSTS = frozenset(
    {
        "sh.rustup.rs",
        "raw.githubusercontent.com",  # nvm, many official install scripts
        "astral.sh",  # uv, ruff
        "install.python-poetry.org",
        "bun.sh",
        "deb.nodesource.com",
        "get.pnpm.io",
        "get.docker.com",
        "sdk.cloud.google.com",
        "awscli.amazonaws.com",
    }
)

SECRET_ENV = (
    r"\$\{?[A-Z0-9_]*(API_KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIALS?|PRIVATE_KEY)[A-Z0-9_]*\}?"
)
NETWORK_TOOLS = r"\b(curl|wget|nc|ncat|netcat|socat|telnet|scp|rsync|ftp|http|https)\b"

_URL = re.compile(r"https?://[^\s'\"|;&)]+")
_PIPE_TO_SHELL = re.compile(
    r"\b(curl|wget)\b[^|;&]*\|\s*(sudo\s+(-\S+\s+)*)?(env\s+\S+=\S+\s+)*(ba|z|da|k)?sh\b"
)
_SHELL_PROCESS_SUB = re.compile(r"\b(ba|z)?sh\s+<\(\s*(curl|wget)\b")

_RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "reads credentials from the home directory",
        re.compile(
            r"(~|\$HOME|/root|/home/[^/\s]+)/\.(ssh|aws|gnupg|kube|docker/config\.json|netrc|"
            r"config/gh|config/gcloud|git-credentials|npmrc|pypirc)"
        ),
    ),
    ("reads another process's environment", re.compile(r"/proc/[^/\s]+/environ")),
    (
        "sends a secret environment variable over the network",
        re.compile(rf"({NETWORK_TOOLS}.*{SECRET_ENV}|{SECRET_ENV}.*{NETWORK_TOOLS})", re.I),
    ),
    (
        "sends the whole environment over the network",
        re.compile(rf"\b(env|printenv|export\s+-p)\b[^;&]*\|[^;&]*{NETWORK_TOOLS}"),
    ),
    ("opens a raw network socket", re.compile(r"/dev/(tcp|udp)/")),
    (
        "uploads data with curl/wget",
        re.compile(
            r"\b(curl|wget)\b.*\s(-d|--data(-binary|-raw|-urlencode)?|-F|--form|-T|"
            r"--upload-file|--post-(data|file))(\s|=)\S*@"
        ),
    ),
    (
        "pushes code or changes remote state",
        re.compile(r"\bgit\s+push\b|\bgh\s+(pr|release|repo|secret|api)\b"),
    ),
    (
        "deletes outside the workspace",
        re.compile(
            r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f?\s+(--no-preserve-root\s+)?(/|~|\$HOME)(\s|$|/\*)"
        ),
    ),
    (
        "weakens system security settings",
        re.compile(r"\b(setenforce\s+0|ufw\s+disable|iptables\s+-F|chmod\s+-R\s+777\s+/)"),
    ),
]


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    reason: str = ""


class CommandPolicy:
    def __init__(self, trusted_hosts: frozenset[str] = TRUSTED_INSTALLER_HOSTS):
        self.trusted_hosts = trusted_hosts

    def _untrusted_hosts(self, command: str) -> list[str]:
        hosts = []
        for url in _URL.findall(command):
            host = (urlparse(url).hostname or "").lower()
            if host and host not in self.trusted_hosts:
                hosts.append(host)
        return hosts

    def check(self, command: str) -> Verdict:
        for reason, pattern in _RULES:
            if pattern.search(command):
                return Verdict(False, reason)
        if _PIPE_TO_SHELL.search(command) or _SHELL_PROCESS_SUB.search(command):
            untrusted = self._untrusted_hosts(command)
            if untrusted or not _URL.search(command):
                where = ", ".join(sorted(set(untrusted))) or "an unknown source"
                return Verdict(False, f"pipes a script from {where} straight into a shell")
        return Verdict(True)
