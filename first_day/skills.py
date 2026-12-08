"""Skills: stack-specific know-how the agent loads only when it needs it.

A skill is a folder with a `SKILL.md` file. The frontmatter says what the skill is for and
which files signal that a repo needs it; the body is the guidance itself:

    ---
    name: python
    description: Python projects (pip, venv, poetry, uv, pytest, tox)
    detect: pyproject.toml, setup.py, requirements*.txt, Pipfile
    ---
    ...guidance...

Progressive disclosure: the system prompt only carries a one-line index of the skills that
match the repo. The agent calls `load_skill` to pull in a body when it reaches that part of
the setup. A polyglot monorepo doesn't pay for six playbooks up front, and the context stays
focused on what the agent is doing now.

Trust: built-in skills ship with first-day, and `--skills DIR` adds skills the operator
chooses. Skills inside the repository under test are never loaded, because that repo is the
untrusted input being evaluated.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib import resources
from pathlib import Path

DETECT_DEPTH = 2  # how deep to look for marker files (root + one level of packages)
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", "target"}


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    detect: tuple[str, ...]
    body: str
    source: str = "builtin"


def parse_skill(text: str, source: str = "builtin") -> Skill:
    """Parse a SKILL.md file. The frontmatter is a strict `key: value` subset of YAML."""
    if not text.startswith("---"):
        raise ValueError("SKILL.md must start with a '---' frontmatter block")
    _, front, body = text.split("---", 2)
    meta: dict[str, str] = {}
    for line in front.strip().splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            meta[key.strip()] = value.strip()
    for key in ("name", "description"):
        if not meta.get(key):
            raise ValueError(f"SKILL.md frontmatter is missing '{key}'")
    detect = tuple(p.strip() for p in meta.get("detect", "").split(",") if p.strip())
    return Skill(meta["name"], meta["description"], detect, body.strip(), source)


def builtin_skills() -> list[Skill]:
    root = resources.files("first_day").joinpath("skills")
    skills = []
    for entry in sorted(root.iterdir(), key=lambda e: e.name):
        md = entry.joinpath("SKILL.md")
        if entry.is_dir() and md.is_file():
            skills.append(parse_skill(md.read_text(encoding="utf-8")))
    return skills


def load_skills(extra_dirs: list[Path] | None = None) -> list[Skill]:
    """Built-in skills plus any operator-supplied ones. Later sources override by name."""
    by_name = {s.name: s for s in builtin_skills()}
    for d in extra_dirs or []:
        for md in sorted(Path(d).glob("*/SKILL.md")):
            skill = parse_skill(md.read_text(encoding="utf-8"), source=str(md.parent))
            by_name[skill.name] = skill
    return sorted(by_name.values(), key=lambda s: s.name)


def _marker_files(root: Path, depth: int = DETECT_DEPTH) -> list[Path]:
    found: list[Path] = []
    frontier = [root]
    for _ in range(depth):
        nxt = []
        for d in frontier:
            try:
                children = sorted(d.iterdir())
            except OSError:
                continue
            for child in children:
                if child.is_dir():
                    if child.name not in SKIP_DIRS and not child.name.startswith("."):
                        nxt.append(child)
                else:
                    found.append(child)
        frontier = nxt
    return found


def detect(root: Path, skills: list[Skill]) -> list[Skill]:
    """Skills whose marker files appear in the repo (root or one level down)."""
    files = _marker_files(root)
    matched = []
    for skill in skills:
        if any(f.match(pattern) for f in files for pattern in skill.detect):
            matched.append(skill)
    return matched


def render_index(available: list[Skill], detected: list[Skill]) -> str:
    """The short block that goes in the system prompt."""
    if not available:
        return ""
    detected_names = {s.name for s in detected}
    lines = [
        "Skills: stack playbooks you can load with load_skill(name) when you reach that part "
        "of the setup. Load a skill before the first command for that stack; don't load ones "
        "you don't need."
    ]
    for s in available:
        mark = " (detected in this repo)" if s.name in detected_names else ""
        lines.append(f"- {s.name}: {s.description}{mark}")
    return "\n".join(lines)
