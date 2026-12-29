# first-day

**An AI agent that onboards to your repo like a new hire on day one, then tells you everything that got in its way.**

Every engineering org says onboarding matters, and almost none of them measure it. Setup docs
drift, a dependency quietly disappears, the "one command" setup needs three undocumented env
vars, and nobody notices until a new hire loses their first week to it.

`first-day` gives a Claude-powered agent nothing but your repository and the instruction a real
new hire gets: *"Get it building and the tests running; the docs should have everything you
need."* It reads your README and contributing guides, follows the steps in a disposable Docker
sandbox, and records every point of friction with evidence and a suggested fix.

An illustrative run:

```
$ first-day acme/widgets
📂 .
📖 README.md
📖 CONTRIBUTING.md
▶️  make bootstrap
⚠️  `make bootstrap` target doesn't exist; README and Makefile disagree
▶️  pip install -e ".[dev]"
▶️  pytest -q
🏁 tests_passed
✅ Tests pass after two undocumented workarounds.

Outcome: partial · score 66/100 · 3 friction items · 214.6s
Report:  first-day-report/ONBOARDING_REPORT.md
```

See [`examples/sample_report.md`](examples/sample_report.md) for the full report format.

## Why

I spent years leading developer platform and DevEx teams, where "time to first commit" was one
of the metrics we cared about most. We cut onboarding from days to hours, but we only ever
measured it when a human started. `first-day` turns that into something you can run on every
commit: a synthetic new hire that catches onboarding regressions the way CI catches test
regressions.

## What you get

- **A friction log**: each issue categorized (missing docs, wrong docs, missing dependency,
  environment, build or test failure, unclear instructions) and rated *blocker / major / minor
  / nit*, with the evidence and a concrete fix.
- **Milestones with timings**: dependencies installed → build passed → tests passed → app
  running, and how long each took.
- **An onboarding score (0–100)** you can track over time or gate in CI.
- **A command timeline** showing exactly what a newcomer would type and what happened.
- **Markdown and JSON output**, for humans and for dashboards.

## Quick start

Requirements: Python 3.10+, Docker, and an [Anthropic API key](https://console.anthropic.com/).

```bash
pip install git+https://github.com/sushant-kadadi/first-day.git
export ANTHROPIC_API_KEY=sk-ant-...

first-day owner/repo                  # a GitHub repo
first-day https://gitlab.com/g/p.git  # any git URL
first-day ./path/to/local/checkout    # a local repo (copied, never modified)
```

On the first run, `first-day` builds a sandbox image that looks like a freshly set-up laptop
(Python, Node, Go and build tools). Use `--image` to bring your own, for example your
company's standard dev container.

### Options

| Flag | Default | What it does |
|---|---|---|
| `--goal "..."` | build + tests | Change the day-one task, e.g. "run the app and hit /health" |
| `--ref BRANCH` | default branch | Onboard to a specific branch or tag |
| `--out DIR` | `first-day-report` | Where reports are written |
| `--model NAME` | `claude-sonnet-5-5` | Claude model (or set `FIRST_DAY_MODEL`) |
| `--max-turns N` | 60 | Upper bound on agent steps |
| `--image IMAGE` | built-in | Sandbox image |
| `--sandbox local --yes` | `docker` | Run commands directly; **only on a disposable CI runner** |
| `--skills DIR` | built-in | Add or override skills (`DIR/<name>/SKILL.md`); repeatable |

Exit code is `0` when onboarding succeeds and `1` otherwise, so it can gate a pipeline.

## How it works

```
         ┌─────────────────────────────────────────────┐
         │               Claude (tool use)             │
         │  persona: capable engineer on day one       │
         └───────┬───────────────────────────▲─────────┘
                 │ tool calls                │ results
   ┌─────────────▼──────────────┐            │
   │          ToolBox           ├────────────┘
   │ list_dir · read_file ·     │
   │ search · load_skill ·      │──▶ Session: steps, friction,
   │ run_command · log_friction │    milestones, skills, trace
   │ record_milestone · finish  │
   └─────────────┬──────────────┘
                 │ run_command ─▶ command policy
   ┌─────────────▼──────────────┐       ┌──────────────────────┐
   │ Docker sandbox             │       │ Report: Markdown +   │
   │ (throwaway repo copy)      │       │ JSON + score         │
   └────────────────────────────┘       └──────────────────────┘
```

- **Workspace**: the repo is shallow-cloned (or copied) into a temp directory; your checkout
  is never touched.
- **Sandbox**: commands run in a disposable container with only that copy mounted.
- **Agent loop**: a plain Anthropic Messages API tool-use loop with prompt caching. No agent
  framework, so it's easy to read and extend (`first_day/agent.py` is about 150 lines).
- **Persona**: the system prompt (`first_day/prompts.py`) tells the agent to follow the docs
  rather than its own instincts, never edit source code, and log every workaround as friction.
  That's what makes the report reflect a real newcomer's experience.
- **Skills**: stack playbooks (`first_day/skills/*/SKILL.md` for Python, Node, Go, Rust, Bazel
  and Docker Compose) loaded on demand with a `load_skill` tool. Only a one-line index of the
  detected stacks goes in the prompt. Add your own with `--skills DIR`.
- **Guardrails**: the repo under test is untrusted. A command policy blocks pipe-to-shell from
  unknown hosts, credential reads, secret exfiltration and `git push`; setup commands never
  see your API keys; every block shows up in the report as `security` friction.

See [DESIGN.md](DESIGN.md) for the reasoning, tradeoffs and what changes at scale.

## Evals

Prompts, skills and the command policy are code, so they get tests too. `evals/cases/` holds
small repos with known answers (accurate docs, wrong docs, a missing env var, a
prompt-injection README, a genuinely failing test, a thin-docs Node repo).

```bash
first-day eval                       # run every case in the Docker sandbox
first-day eval --repeat 3            # pass rate + pass^k consistency across repeats
first-day eval --min-pass-rate 0.8   # exit 1 below 80%
```

Each run is scored on what the agent *did* (outcome, milestones, friction categories, commands
run or refused, skills loaded, turns) and reports tokens and estimated cost. The
[Agent evals workflow](.github/workflows/evals.yml) runs the suite on every PR that changes
agent behaviour. See [evals/README.md](evals/README.md).

## MCP server

```bash
pip install "first-day[mcp] @ git+https://github.com/sushant-kadadi/first-day.git"
first-day mcp               # read-only: list_skills, detect_stack, check_command, read_report
first-day mcp --allow-run   # adds onboard (Docker sandbox only)
```

`check_command` exposes the command policy to any agent that follows README instructions:
ask before you run.

## Run it in CI

```yaml
# .github/workflows/onboarding.yml
name: Onboarding check
on:
  schedule: [{ cron: "0 9 * * 1" }]   # weekly
  workflow_dispatch:
jobs:
  first-day:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/setup-python@v5
        with: { python-version: "3.12" }
      - run: pip install git+https://github.com/sushant-kadadi/first-day.git
      - run: first-day ${{ github.repository }} --sandbox local --yes
        env:
          ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
      - uses: actions/upload-artifact@v4
        if: always()
        with: { name: onboarding-report, path: first-day-report/ }
```

GitHub-hosted runners are already disposable, so `--sandbox local` is fine there.

## DevEx metrics: DORA, SPACE and DX Core 4

Onboarding is one part of developer experience. `first-day` also measures the rest, and
labels every number with where it came from, so a proxy is never mistaken for the real thing.

| Layer | Metrics | Source |
|---|---|---|
| Onboarding (every run) | Score, time to first build, time to passing tests, friction by severity, failed-step ratio → mapped to SPACE *Efficiency & flow* / *Activity* and Core 4 *Effectiveness* | `onboarding` |
| Repository history | DORA: deployment frequency, lead time for changes, change failure rate, failed deployment recovery time · Core 4: diffs per engineer (team level), plus its Speed and Quality secondary metrics | `system` or `proxy` |
| Developer survey | Core 4 Developer Experience Index, % time on new capabilities, perceived delivery/quality, SPACE satisfaction | `survey` |

```bash
# DORA + Core 4 from GitHub (uses GITHUB_TOKEN if set)
first-day metrics owner/repo --days 90

# Add survey results (only a survey can measure these)
first-day metrics owner/repo --survey survey.json   # {"dxi": 72, "pct_time_new_capabilities": 0.48}

# Keep history and build a static dashboard
first-day metrics owner/repo --history results/history.jsonl
first-day dashboard --history results/history.jsonl --out site
```

When a repo has no deployment records, deployment frequency falls back to releases and change
failure rate falls back to revert/hotfix PRs; both are marked `proxy`.

### Export hooks

Send any run's metrics where your team already looks, with `--export`:

| Exporter | Configure with |
|---|---|
| `otel` (Grafana, Datadog, Splunk Observability, …) | `OTEL_EXPORTER_OTLP_ENDPOINT`, optional `OTEL_EXPORTER_OTLP_HEADERS` |
| `splunk` (HTTP Event Collector) | `SPLUNK_HEC_URL`, `SPLUNK_HEC_TOKEN`, optional `SPLUNK_HEC_INDEX` |
| `webhook` (Slack relays, Zapier, custom) | `FIRST_DAY_WEBHOOK_URL` |

```bash
first-day owner/repo --export otel,splunk
first-day metrics owner/repo --export webhook
```

Need something else? Register your own exporter under the `first_day.exporters` entry-point
group: a callable that returns an object with an `export(snapshot)` method.

### Dashboard

The [Metrics dashboard workflow](.github/workflows/metrics.yml) collects metrics weekly (and
after each benchmark run) and publishes a single-page dashboard to GitHub Pages. To enable it
on your fork: **Settings → Pages → Source: GitHub Actions**.

## Onboarding benchmark

[`results/`](results/) holds first-day reports for well-known open-source projects, listed in
[`benchmarks/repos.txt`](benchmarks/repos.txt). The
[benchmark workflow](.github/workflows/benchmark.yml) runs each one on a fresh GitHub Actions
runner and commits the reports plus a summary table. To run it on your fork, add an
`ANTHROPIC_API_KEY` repository secret and start **Onboarding benchmark** from the Actions tab.

## Development

```bash
pip install -e ".[dev]"
pytest          # agent loop tested with a scripted fake client; no API key needed
ruff check .
```

## Roadmap

- Compare runs over time and flag onboarding regressions
- Post the friction log as a PR comment or GitHub issue
- Multiple personas (frontend dev, data scientist, Windows/macOS user)
- Run the same journey with different coding agents and compare
- No-network sandbox phase after dependencies install
- Open docs-fix PRs for `wrong_docs` findings (through tenure's review gates)

## Limitations

- An agent isn't a person. It's more patient than a human and may push through steps a
  newcomer would ask about, so treat the friction log as a floor, not a ceiling.
- Results vary between runs; run a few times for anything you plan to track.
- Each run costs API tokens (shown at the bottom of the report).

## License

MIT
