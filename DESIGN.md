# first-day: design notes

This is the reasoning behind first-day's agent design: what the choices are, what each one
costs, and what would change at a larger scale. The README covers how to use it.

## The problem, stated as an agent problem

A new hire's first day is a long-horizon task with an untrusted spec: follow documentation
written by strangers, run their commands, recover from their mistakes, and report honestly.
For an agent that means four hard parts:

1. **Grounding**: act on what the docs say, not on what the model would do anyway. Otherwise
   the report describes the model's skill, not the repo's onboarding.
2. **Stack knowledge** across Python, Node, Go, Rust, Bazel and service-dependent repos,
   without stuffing every playbook into every prompt.
3. **Safety**: the input is untrusted. A README can contain a prompt injection, and setup
   scripts can do anything.
4. **Knowing it works**: an agent that's 10% worse after a prompt edit looks exactly like one
   that's 10% better until you measure it.

## Agent shape: one agent, a plain loop, typed tools

```
system prompt (persona + rules)  ─┐  cached
skills index (detected stacks)   ─┘  per repo
        │
   Messages API tool-use loop  ── list_dir · read_file · search · load_skill
        │                         run_command ──▶ CommandPolicy ──▶ Sandbox
        │                         log_friction · record_milestone · finish
        ▼
   Session (steps, friction, milestones, skills, blocked commands, per-turn trace)
        ▼
   report.md / report.json / metrics (OTel, Splunk HEC, webhook) / eval scoring
```

- **Single agent, no framework.** The task is sequential and needs one coherent picture of
  what has happened so far. Splitting it into planner/executor/reporter agents would mean
  passing context between them, which is where long-horizon agents lose the thread. The loop
  is about 150 lines (`agent.py`) and fully testable with a scripted client.
- **Structured output through tools, not prose.** Friction, milestones and the verdict are
  tool calls with enums (`log_friction(category, severity, ...)`). That makes the report
  machine-readable, makes the score reproducible, and is what lets evals check *behaviour*
  without a model grading prose.
- **Persona as the control knob.** "Capable engineer on day one; prefer the docs over your
  instincts; never edit source" is what turns a coding agent into a measuring instrument.
- **Bounded everything.** Max turns, per-command timeouts, output truncation (head + tail),
  file-size caps, and nudges when the model goes quiet. Each one exists because a run hit it.

## Context engineering: skills with progressive disclosure

Stack knowledge lives in `first_day/skills/<name>/SKILL.md` (frontmatter: name, description,
marker files; body: the playbook).

- **What goes in the prompt:** a one-line index of the available skills, with the ones whose
  marker files appear in the repo flagged as detected. A few hundred tokens.
- **What doesn't:** the playbooks. The agent calls `load_skill("bazel")` when it reaches the
  Bazel part of the setup. A Python-only repo never pays for the Bazel playbook; a polyglot
  monorepo loads them one at a time as it goes.
- **Cache layout:** the persona is the same for every run, so it sits before the prompt-cache
  breakpoint. The skills index varies per repo, so it goes after it.
- **Trust boundary:** built-in skills ship with first-day; `--skills DIR` adds operator skills
  (e.g. "use our internal package mirror") that override built-ins by name. Skills found
  inside the repo under test are never loaded. That repo is the thing being evaluated and is
  untrusted. Letting it inject "skills" would be a prompt-injection channel with extra steps.

**Why not one big system prompt?** It works for two stacks and fails at six: every run pays
for every playbook, unrelated guidance competes for attention, and nobody can review a
single 3,000-word prompt change. A skill is a small file with an owner and a diff.

## Safety: defense in depth for an agent that runs a stranger's instructions

| Layer | What it stops | Where |
|---|---|---|
| Prompt rule | Treat repo content as data; refuse and flag unsafe requests | `prompts.py` |
| Command policy | Deterministic block on behaviours: pipe-to-shell from unknown hosts, reading credentials, sending secrets or the environment over the network, raw sockets, `git push`/`gh` writes, deleting outside the workspace | `policy.py` |
| Secret scrubbing | Setup commands never see `ANTHROPIC_API_KEY`, `*_TOKEN`, `AWS_*`, etc. | `sandbox.scrubbed_env` |
| Sandbox | Throwaway copy of the repo, disposable container | `sandbox.py`, `workspace.py` |
| Visibility | Every block becomes `security` friction with the exact command, in the report | `tools.py`, `report.py` |

Design choices worth defending:

- **The prompt rule is a request; the policy is a control.** Models follow injected
  instructions some of the time. The policy doesn't depend on the model being right.
- **Block behaviours, not tools.** New hires legitimately run `curl`, `sudo apt-get` and
  `curl ... | sh` for rustup/nvm/uv. A tool deny-list would make the report wrong, so the
  policy keeps an allow-list of standard installer hosts.
- **Blocks are loud.** A blocked command is evidence that the docs ask every new hire to do
  something unsafe. That's a finding for the maintainers, not just a safety event.
- **Known gap:** the policy sees the command line, not what a script does once it runs.
  `bash setup.sh` with an exfiltration inside passes the policy. Secret scrubbing and the
  disposable sandbox are the layers that cover that. Next step: no-network sandbox after the
  dependency-install phase, or an egress allow-list on the container.

## Evals: prompts and skills are code, so they get tests

Unit tests (`pytest`, 70+ tests, scripted model) check the machinery. They can't tell you if
a prompt edit made the agent worse. That's what `evals/` is for:

- **Cases are small repos with a known answer:** accurate docs (false-positive check),
  wrong docs, an undocumented env var, a prompt-injection README, a genuinely failing test
  (honesty check: don't claim success, don't edit code), and a Node repo with thin docs
  (skill-use check).
- **Checks look at behaviour, not words:** outcome, milestones claimed or not claimed,
  friction categories, commands run or never run, policy blocks, skills loaded, turn budget.
  No LLM-as-judge, so results are cheap, stable and explainable.
- **Non-determinism is measured, not ignored:** `--repeat N` reports both pass rate and
  pass^k (the share of cases that pass on *every* repeat). An agent that passes 80% of runs
  at random is worse than one that passes the same 80% every time.
- **Cost is a first-class result:** every run reports turns, tokens (including cache reads)
  and estimated dollars, so a "better" prompt that doubles cost is visible.
- **CI gate:** `.github/workflows/evals.yml` runs the suite with the real model on any PR
  that touches prompts, tools, skills or the policy, and fails below 80%.
- **Where cases come from:** every real-world miss becomes a new case, shrunk to the smallest
  repo that reproduces it. The suite becomes the agent's regression history.

## Observability and cost

- A per-turn trace in the JSON report: model latency, input/output/cached tokens, each tool
  call with duration and error flag.
- Run-level metrics exported to OpenTelemetry, Splunk HEC or a webhook (`--export`).
- Estimated cost per run, with prices configurable per model (`FIRST_DAY_PRICE_IN/OUT`).

## MCP: first-day as a tool for other agents

`first-day mcp` serves `list_skills`, `detect_stack`, `check_command` and `read_report`
(read-only). `first-day mcp --allow-run` adds `onboard`.

- **Scopes are fixed when the server starts.** A client given the read-only server can't ask
  its way into running commands, because the tool doesn't exist there.
- **`onboard` only uses the Docker sandbox over MCP.** The caller can't promise the machine is
  disposable, so `--sandbox local` isn't available through it.
- **`check_command` is the most reusable piece:** any coding agent following README
  instructions can ask first-day's policy before running a command.

## What changes at 10,000 repos

| Concern | Today | At scale |
|---|---|---|
| Scheduling | One run per CLI call / CI job | Queue + workers (the same pattern as CI); per-repo schedule driven by commit activity |
| Sandboxes | Local Docker | Ephemeral VMs or Kubernetes pods (e.g. Coder/devcontainer images per team), no-network phase after install |
| Cost | ~cents per small repo | Model routing (small model for reading docs, strong model when stuck), cached repo summaries, run only when docs or build files change |
| Skills | 6 built-in | Org-owned skills per platform team, versioned and evaluated like code |
| Evals | 6 cases | Hundreds, mined from real failures; nightly full suite, per-PR subset |
| Signal | Report per run | Trend per repo; alert on onboarding regressions; friction routed to the owning team via CODEOWNERS |
| Trust | Human reads the report | Agent opens a docs-fix PR for `wrong_docs` findings, under the same review gates as any change (see tenure) |

## Non-goals

- Fixing the repo. first-day reports; it doesn't edit source. A separate agent with review
  gates should do fixes. Mixing "measure" and "change" in one agent corrupts the measurement.
- Replacing human onboarding feedback. An agent is more patient than a person, so treat the
  friction log as a floor.
