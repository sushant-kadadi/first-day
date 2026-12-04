"""Build a static, single-file HTML dashboard from metrics history.

Reads the JSON-lines history written by `JsonFileExporter` and renders the
latest DORA, Core 4, SPACE and onboarding numbers for each repo, plus trends.
The output is one self-contained page, ready for GitHub Pages.
"""

from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from pathlib import Path

from .metrics.model import MetricsSnapshot

SECTIONS = [
    (
        "DX Core 4",
        [
            ("core4.speed.diffs_per_engineer", "Speed · diffs per engineer", "/wk"),
            ("core4.effectiveness.dxi", "Effectiveness · DXI", ""),
            ("core4.quality.change_failure_rate", "Quality · change failure rate", "%"),
            ("core4.impact.pct_time_new_capabilities", "Impact · time on new capabilities", "%"),
        ],
    ),
    (
        "DORA",
        [
            ("dora.deployment_frequency", "Deployment frequency", "/wk"),
            ("dora.lead_time_for_changes", "Lead time for changes", "h"),
            ("dora.change_failure_rate", "Change failure rate", "%"),
            ("dora.failed_deployment_recovery_time", "Failed deployment recovery", "h"),
        ],
    ),
    (
        "Onboarding (first-day run)",
        [
            ("onboarding.score", "Onboarding score", "/100"),
            ("onboarding.time_to_first_build", "Time to first build", "h"),
            ("space.efficiency_flow.onboarding_interruptions", "SPACE · friction points", ""),
            ("core4.effectiveness.onboarding_blockers", "Onboarding blockers", ""),
        ],
    ),
]


def load_history(path: str | Path) -> list[MetricsSnapshot]:
    p = Path(path)
    if not p.exists():
        return []
    return [
        MetricsSnapshot.from_dict(json.loads(line))
        for line in p.read_text().splitlines()
        if line.strip()
    ]


def latest_by_repo(history: list[MetricsSnapshot]) -> dict[str, MetricsSnapshot]:
    """Merge snapshots per repo in time order so each metric keeps its newest value."""
    merged: dict[str, MetricsSnapshot] = {}
    for snap in sorted(history, key=lambda s: s.collected_at):
        key = _repo_key(snap.repo)
        merged[key] = merged[key].merge(snap) if key in merged else snap
    return merged


def _repo_key(repo: str) -> str:
    return repo.removeprefix("https://github.com/").removesuffix(".git").strip("/")


def _fmt(value: float | None, unit: str) -> str:
    if value is None:
        return "—"
    if unit == "%":
        return f"{value * 100:.1f}%"
    if unit == "h" and value >= 48:
        return f"{value / 24:.1f}d"
    if unit == "h" and value < 1:
        return f"{value * 60:.0f}m"
    return f"{value:g}{unit if unit not in ('/100',) else ''}"


def _tile(snap: MetricsSnapshot, name: str, label: str, unit: str) -> str:
    m = snap.get(name)
    value = _fmt(m.value if m else None, unit)
    badge = ""
    if m and m.source in ("proxy", "survey", "onboarding"):
        badge = f'<span class="badge {m.source}">{m.source}</span>'
    title = html.escape(m.note) if m and m.note else ""
    return (
        f'<div class="tile" title="{title}"><div class="label">{html.escape(label)}</div>'
        f'<div class="value">{value}</div>{badge}</div>'
    )


def _series(history: list[MetricsSnapshot], metric: str) -> dict[str, list[list]]:
    out: dict[str, list[list]] = {}
    for snap in sorted(history, key=lambda s: s.collected_at):
        v = snap.value(metric)
        if v is not None:
            day = datetime.fromtimestamp(snap.collected_at, timezone.utc).strftime("%Y-%m-%d")
            out.setdefault(_repo_key(snap.repo), []).append([day, v])
    return out


PALETTE = ["#0969da", "#1a7f37", "#bf3989", "#9a6700", "#8250df", "#cf222e", "#0a7c86"]


def _svg_chart(series: dict[str, list[list]], width: int = 360, height: int = 170) -> str:
    """A small multi-series line chart as inline SVG (no JavaScript, no CDN)."""
    days = sorted({p[0] for pts in series.values() for p in pts})
    values = [p[1] for pts in series.values() for p in pts]
    if not days:
        return '<p class="empty">No data yet.</p>'
    left, right, top, bottom = 34, 8, 8, 22
    lo, hi = min(0.0, min(values)), max(values) or 1.0
    span_x = max(len(days) - 1, 1)

    def x(day: str) -> float:
        return left + (width - left - right) * days.index(day) / span_x

    def y(v: float) -> float:
        return top + (height - top - bottom) * (1 - (v - lo) / (hi - lo or 1))

    parts = [f'<svg viewBox="0 0 {width} {height}" class="chart" role="img">']
    for frac in (0, 0.5, 1):
        v = lo + (hi - lo) * frac
        parts.append(
            f'<line x1="{left}" x2="{width - right}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="grid"/>'
        )
        parts.append(
            f'<text x="{left - 4}" y="{y(v) + 3:.1f}" class="axis" text-anchor="end">{v:.3g}</text>'
        )
    for d in (days[0], days[-1]):
        parts.append(
            f'<text x="{x(d):.1f}" y="{height - 6}" class="axis" '
            f'text-anchor="{"start" if d == days[0] else "end"}">{d[5:]}</text>'
        )
    legend = []
    for i, (repo, pts) in enumerate(sorted(series.items())):
        color = PALETTE[i % len(PALETTE)]
        coords = " ".join(f"{x(d):.1f},{y(v):.1f}" for d, v in pts)
        parts.append(f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="2"/>')
        parts += [
            f'<circle cx="{x(d):.1f}" cy="{y(v):.1f}" r="2.5" fill="{color}">'
            f"<title>{html.escape(repo)} · {d}: {v:g}</title></circle>"
            for d, v in pts
        ]
        legend.append(f'<span><i style="background:{color}"></i>{html.escape(repo)}</span>')
    parts.append("</svg>")
    return "".join(parts) + f'<div class="legend">{"".join(legend)}</div>'


def render(history: list[MetricsSnapshot], title: str = "first-day metrics") -> str:
    latest = latest_by_repo(history)
    cards = []
    for repo, snap in sorted(latest.items()):
        sections = "".join(
            f'<h3>{html.escape(name)}</h3><div class="tiles">'
            + "".join(_tile(snap, *t) for t in tiles)
            + "</div>"
            for name, tiles in SECTIONS
            # Skip a section with no data at all (e.g. no onboarding runs for this repo),
            # except Core 4, whose empty survey tiles are shown on purpose.
            if name == "DX Core 4" or any(snap.value(t[0]) is not None for t in tiles)
        )
        window = f" · last {snap.window_days} days" if snap.window_days else ""
        cards.append(
            f'<section class="card"><h2>{html.escape(repo)}</h2>'
            f'<div class="meta">GitHub data{window}</div>{sections}</section>'
        )

    # Only draw trend charts that have data (e.g. no onboarding runs -> no onboarding chart).
    trend_specs = [
        ("onboarding.score", "Onboarding score"),
        ("dora.deployment_frequency", "Deployment frequency (per week)"),
        ("core4.speed.diffs_per_engineer", "Diffs per engineer (per week)"),
        ("dora.lead_time_for_changes", "Lead time for changes (hours)"),
    ]
    series = [(label, _series(history, metric)) for metric, label in trend_specs]
    charts = (
        "".join(f"<div><h3>{label}</h3>{_svg_chart(data)}</div>" for label, data in series if data)
        or '<p class="empty">No data yet.</p>'
    )
    updated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    body = "".join(cards) or '<p class="empty">No metrics yet. Run the benchmark workflow.</p>'
    return TEMPLATE.format(
        title=html.escape(title),
        updated=updated,
        cards=body,
        charts=charts,
    )


def write_site(history_path: str | Path, out_dir: str | Path, title: str = "first-day metrics"):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    index = out / "index.html"
    index.write_text(render(load_history(history_path), title))
    return index


TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  :root {{ --bg:#f6f8fa; --card:#fff; --ink:#1f2328; --muted:#656d76; --line:#d0d7de;
          --accent:#0969da; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;
          background:var(--bg); color:var(--ink); }}
  header {{ padding:28px 32px 8px; max-width:1200px; margin:auto; }}
  h1 {{ margin:0; font-size:26px; }}
  header p {{ color:var(--muted); margin:6px 0 0; }}
  main {{ max-width:1200px; margin:auto; padding:16px 32px 48px; }}
  .card {{ background:var(--card); border:1px solid var(--line); border-radius:10px;
           padding:18px 22px; margin-bottom:20px; }}
  .card h2 {{ margin:0; font-size:19px; }}
  .meta {{ color:var(--muted); font-size:13px; }}
  h3 {{ font-size:13px; text-transform:uppercase; letter-spacing:.05em; color:var(--muted);
        margin:16px 0 8px; }}
  .tiles {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:10px; }}
  .tile {{ border:1px solid var(--line); border-radius:8px; padding:10px 12px; position:relative; }}
  .label {{ font-size:12.5px; color:var(--muted); }}
  .value {{ font-size:24px; font-weight:650; }}
  .badge {{ position:absolute; top:8px; right:8px; font-size:10.5px; padding:1px 6px;
            border-radius:10px; background:#eef1f4; color:var(--muted); }}
  .badge.proxy {{ background:#fff8c5; color:#7d4e00; }}
  .badge.survey {{ background:#ddf4ff; color:#0550ae; }}
  .charts {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(340px,1fr)); gap:20px; }}
  .empty {{ color:var(--muted); }}
  .chart {{ width:100%; height:auto; }}
  .chart .grid {{ stroke:#eaeef2; }}
  .chart .axis {{ font-size:10px; fill:var(--muted); }}
  .legend {{ font-size:12px; color:var(--muted); display:flex; flex-wrap:wrap; gap:4px 12px; }}
  .legend i {{ display:inline-block; width:10px; height:3px; margin-right:5px;
               vertical-align:middle; }}
  footer {{ color:var(--muted); font-size:13px; max-width:1200px; margin:auto;
            padding:0 32px 32px; }}
</style>
</head>
<body>
<header>
  <h1>{title}</h1>
  <p>DORA, DX Core 4, SPACE and onboarding signals · updated {updated}</p>
</header>
<main>
  <section class="card"><h2>Trends</h2><div class="charts">{charts}</div></section>
  {cards}
</main>
<footer>
  <b>proxy</b> = estimated from available data (e.g. releases instead of deployment records) ·
  <b>survey</b> = from a developer survey · <b>onboarding</b> = from a first-day agent run.
  Hover a tile for details. Generated by
  <a href="https://github.com/sushant-kadadi/first-day">first-day</a>.
</footer>
</body>
</html>
"""
