"""One incident as a self-contained HTML page: the timeline of the metrics, the leads as markers.

Built from the same payload the agent reads (`payloads.incident`), so the page says no more than
the answer: its sources, window and blind spots are shown, leads are hypotheses. The chart is
SVG drawn here, no script and nothing loaded: the file can be attached to a ticket or a postmortem.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from html import escape
from typing import Any

WIDTH = 1000
LEFT, RIGHT = 64, 20
LABEL_ROW, LABEL_ROWS = 15, 4
BARS, LATENCY, INSTANCES, GAP, AXIS = 130, 70, 50, 16, 26
_TICKS_MINUTES = (1, 2, 5, 10, 15, 30, 60, 120, 180, 360, 720, 1440, 2880, 10080)
_MAX_TICKS = 10
_MARKED = ("strong", "possible", "excluded")
_VERSION_SUFFIXES = ("/versions/", "/revisions/", "/executions/")


def render(payload: dict[str, Any], version: str) -> str:
    """The page of one incident, from `payloads.incident`."""
    title = payload.get("workload") or payload["project"]
    parts = [
        _header(payload, title),
        _metrics_sections(payload),
        _leads(payload),
        _failures(payload),
        _access(payload),
        _episodes(payload),
        _gaps(payload),
    ]
    body = "\n".join(part for part in parts if part)
    return _PAGE.format(
        title=escape(f"Incident: {title}"),
        style=_STYLE,
        body=body,
        footer=escape(f"Orbee {version}, read-only. Leads are hypotheses to check, never causes."),
    )


# --- Sections -------------------------------------------------------------------------------


def _header(payload: dict[str, Any], title: str) -> str:
    status = (
        '<span class="badge ok">complete</span>'
        if payload["complete"]
        else '<span class="badge partial">partial</span>'
    )
    first, last = payload.get("first_failure"), payload.get("last_failure")
    summary = (
        "No failure in the window."
        if first is None
        else (
            f"First failure logged {_when(first)}, last {_when(last)} UTC · "
            f"{sum(item['entries'] for item in payload['failures']):,} entries in {payload['failure_groups_total']} "
            f"{'group' if payload['failure_groups_total'] == 1 else 'groups'} · "
            f"{len(payload['episodes'])} {'episode' if len(payload['episodes']) == 1 else 'episodes'} in the window"
        )
    )
    rows = [
        ("Project", payload["project"]),
        ("Failures read", f"{_when(payload['failures_since'])} → {_when(payload['until'])} UTC"),
        ("Collected", f"{_when(payload['collected_at'])} UTC"),
        ("Sources", " · ".join(payload["sources"])),
    ]
    meta = "".join(f"<dt>{escape(name)}</dt><dd>{escape(value)}</dd>" for name, value in rows)
    return (
        f'<header><h1>{escape(title)} {status}</h1><p class="summary">{escape(summary)}</p>'
        f"<dl>{meta}</dl>{_partial_reasons(payload)}</header>"
    )


def _partial_reasons(payload: dict[str, Any]) -> str:
    reasons = [f"{item['project_id']}: {item['reason']}" for item in payload["unreachable"]]
    if payload["failures_truncated"]:
        reasons.append("failures cut at the read limit: earlier ones may be missing")
    if payload["changes_truncated"]:
        reasons.append("changes cut at the read limit")
    if payload["start_uncertain"] and payload.get("start_between"):
        low, high = payload["start_between"]
        reasons.append(f"the start may be earlier: between {_when(low)} and {_when(high)} UTC")
    if payload["failing_at_window_start"]:
        reasons.append("already failing when the window opens: widen --since")
    if not reasons:
        return ""
    return '<ul class="warn">' + "".join(f"<li>{escape(reason)}</li>" for reason in reasons) + "</ul>"


def _metrics_sections(payload: dict[str, Any]) -> str:
    metrics = payload.get("metrics")
    services = metrics["services"] if metrics else []
    markers = [lead for lead in payload["leads"] if lead["strength"] in _MARKED]
    if not services:
        if payload.get("first_failure") is None:
            return ""
        if metrics and metrics["errors"]:
            # Not readable is not the same as not applicable: say why.
            errors = "".join(f"<li>{escape(error)}</li>" for error in metrics["errors"])
            note = f'<p class="warn">Metrics could not be read:</p><ul class="warn">{errors}</ul>'
        else:
            text = "No Cloud Run service metrics for this workload." if metrics else "Metrics not read."
            note = f'<p class="muted">{escape(text)}</p>'
        chart = _events_chart(payload, markers)
        return f"<section><h2>Timeline</h2>{note}{chart}</section>"
    sections = []
    for service in services:
        source = escape(metrics["source"])
        sections.append(
            f"<section><h2>Timeline · {escape(service['service'])}</h2>"
            f'<p class="muted">{source}, one step every {service["step_seconds"] // 60} min. '
            "Bars: requests, 5xx in red. Shaded: the failures logged.</p>"
            f"{_phases(service)}{_metrics_chart(payload, service, markers)}{_legend()}</section>"
        )
    errors = "".join(f"<li>{escape(error)}</li>" for error in metrics["errors"])
    return "\n".join(sections) + (f'<ul class="warn">{errors}</ul>' if errors else "")


def _phases(service: dict[str, Any]) -> str:
    def cells(phase: dict[str, Any] | None) -> str:
        if phase is None:
            return '<td colspan="4" class="muted">no step</td>'
        p95 = phase["latency_p95_ms"]
        instances = phase["max_instances"]
        return (
            f"<td>{phase['requests_per_minute']:,}</td><td>{phase['server_errors']:,}</td>"
            f"<td>{'-' if p95 is None else f'{p95:,.0f} ms'}</td><td>{'-' if instances is None else instances}</td>"
        )

    note = ""
    if service.get("errors_start"):
        note = f"<p>5xx started at {_when(service['errors_start'])} UTC per the metrics"
        note += (
            ", or earlier: already failing at the first step read.</p>"
            if service["failing_from_first_step"]
            else ".</p>"
        )
    return (
        '<table class="phases"><thead><tr><th></th><th>requests/min</th><th>5xx</th><th>p95 max</th>'
        "<th>instances max</th></tr></thead><tbody>"
        f"<tr><th>before the start</th>{cells(service['before'])}</tr>"
        f"<tr><th>after the start</th>{cells(service['after'])}</tr></tbody></table>{note}"
    )


def _leads(payload: dict[str, Any]) -> str:
    if not payload["leads"]:
        if payload.get("first_failure") is None:
            return ""
        return "<section><h2>Leads</h2><p>No change found before the start in what was read.</p></section>"
    items = []
    for lead in payload["leads"]:
        seconds = lead["seconds_before_first_failure"]
        when = f"{_duration(abs(seconds))} {'before' if seconds >= 0 else 'after'} the first failure"
        link = _link(lead.get("evidence_url"), "audit entry")
        more = f" · {lead['changes_to_this_resource']} changes to it" if lead["changes_to_this_resource"] > 1 else ""
        items.append(
            f'<li><span class="badge {escape(lead["strength"])}">{escape(lead["strength"])}</span> '
            f"<strong>{escape(_short_method(lead['method']))}</strong> {escape(_short_resource(lead['resource_name']))}"
            f'<div class="muted">{escape(_when(lead["timestamp"]))} UTC, {escape(when)} · '
            f"by {escape(lead.get('actor') or 'unknown')}{escape(more)} · {link}</div>"
            f"<div>{escape(lead['reason'])}</div></li>"
        )
    return (
        '<section><h2>Leads</h2><p class="muted">Changes ranked by a stated rule. '
        "Hypotheses to check, never causes.</p>"
        f'<ol class="leads">{"".join(items)}</ol>'
        f"<details><summary>The rule</summary><p>{escape(payload['lead_rule'])}</p></details></section>"
    )


def _failures(payload: dict[str, Any]) -> str:
    if not payload["failures"]:
        return ""
    rows = "".join(
        f"<tr><td>{escape(_when(item['first_seen']))}</td><td>{escape(_when(item['last_seen']))}</td>"
        f"<td>{escape(item.get('workload') or '')}</td><td>{escape(item.get('subject') or item['kind'])}</td>"
        f'<td class="num">{item["entries"]:,}</td><td>{escape(item.get("headline") or "")}</td>'
        f"<td>{_link(item.get('evidence_url'), 'log')}</td></tr>"
        for item in payload["failures"]
    )
    shown = len(payload["failures"])
    more = f" ({shown} of {payload['failure_groups_total']} shown)" if shown < payload["failure_groups_total"] else ""
    return (
        f"<section><h2>Failures{escape(more)}</h2><table><thead><tr><th>First seen</th><th>Last seen</th>"
        "<th>Workload</th><th>What</th><th>Entries</th><th>Error</th><th></th></tr></thead>"
        f"<tbody>{rows}</tbody></table></section>"
    )


def _access(payload: dict[str, Any]) -> str:
    if payload.get("access_error"):
        return f'<section><h2>Access</h2><p class="warn">{escape(payload["access_error"])}</p></section>'
    if not payload.get("access"):
        return ""
    rows = "".join(
        f"<tr><td>{escape(grant['member'])}</td><td>{escape(grant['role'])}</td>"
        f"<td>{escape(', '.join(grant['risks']))}</td><td>{escape(_short_resource(grant['resource']))}</td></tr>"
        for grant in payload["access"]
    )
    return (
        "<section><h2>Who can reach it</h2><table><thead><tr><th>Member</th><th>Role</th><th>Risks</th>"
        f"<th>Resource</th></tr></thead><tbody>{rows}</tbody></table></section>"
    )


def _episodes(payload: dict[str, Any]) -> str:
    others = [episode for episode in payload["episodes"] if not episode["investigated"]]
    if not others:
        return ""
    rows = []
    for episode in others:
        lead = episode.get("top_lead")
        top = "-" if lead is None else f"{lead['strength']}: {lead['reason']}"
        if not episode["analyzed"]:
            top = "not analyzed (older): rerun with --at"
        rows.append(
            f"<tr><td>{escape(_when(episode['start']))}</td><td>{escape(_when(episode['end']))}</td>"
            f'<td class="num">{episode["entries"]:,}</td><td>{escape(top)}</td></tr>'
        )
    return (
        "<section><h2>Other episodes in the window</h2><table><thead><tr><th>Start</th><th>End</th>"
        f"<th>Entries</th><th>Top lead</th></tr></thead><tbody>{''.join(rows)}</tbody></table></section>"
    )


def _gaps(payload: dict[str, Any]) -> str:
    items = "".join(f"<li>{escape(item)}</li>" for item in payload["not_checked"])
    return f"<section><h2>Not checked</h2><ul>{items}</ul></section>" if items else ""


# --- Charts ---------------------------------------------------------------------------------


class _Scale:
    def __init__(self, start: datetime, end: datetime) -> None:
        self.start, self.end = start, end
        self.span = max((end - start).total_seconds(), 60.0)

    def x(self, moment: datetime) -> float:
        ratio = (moment - self.start).total_seconds() / self.span
        return LEFT + min(max(ratio, 0.0), 1.0) * (WIDTH - LEFT - RIGHT)

    def contains(self, moment: datetime) -> bool:
        return self.start <= moment <= self.end


def _metrics_chart(payload: dict[str, Any], service: dict[str, Any], markers: list[dict[str, Any]]) -> str:
    scale = _Scale(_parse(service["since"]), _parse(service["until"]))
    step = timedelta(seconds=service["step_seconds"])
    points = [
        (_parse(at), requests, errors, p95, instances) for at, requests, errors, p95, instances in service["points"]
    ]
    top = LABEL_ROW * LABEL_ROWS + 6
    bars_top, latency_top = top, top + BARS + GAP
    instances_top = latency_top + LATENCY + GAP
    height = instances_top + INSTANCES + AXIS
    out = [_svg_open(height, f"Requests, 5xx, p95 latency and instances of {service['service']}")]
    out.append(_failure_band(payload, scale, top, instances_top + INSTANCES))

    peak = max([point[1] for point in points] + [1])
    out.append(_panel_frame(bars_top, BARS, f"{peak:,} req"))
    for at, requests, errors, _, _ in points:
        x0, x1 = scale.x(at - step), scale.x(at)
        width = max(x1 - x0 - 0.5, 0.8)
        for value, css in ((requests, "req"), (errors, "err")):
            if value:
                h = BARS * value / peak
                out.append(
                    f'<rect class="{css}" x="{x0:.1f}" y="{bars_top + BARS - h:.1f}" width="{width:.1f}" '
                    f'height="{h:.1f}"><title>{escape(_when(at.isoformat()))}: {requests:,} requests, '
                    f"{errors:,} 5xx</title></rect>"
                )

    latencies = [point[3] for point in points if point[3] is not None]
    out.append(_panel_frame(latency_top, LATENCY, f"{max(latencies):,.0f} ms" if latencies else "p95"))
    out.append(_line(scale, [(point[0], point[3]) for point in points], latency_top, LATENCY, "lat", "ms p95"))
    counts = [point[4] for point in points if point[4] is not None]
    out.append(_panel_frame(instances_top, INSTANCES, f"{max(counts)} inst." if counts else "instances"))
    out.append(
        _line(scale, [(point[0], point[4]) for point in points], instances_top, INSTANCES, "inst", "instances", True)
    )
    if service.get("errors_start"):
        out.append(
            _vertical(
                scale, _parse(service["errors_start"]), top, instances_top + INSTANCES, "start", "5xx start (metrics)"
            )
        )
    out.append(_markers(scale, markers, top, instances_top + INSTANCES))
    out.append(_axis(scale, instances_top + INSTANCES))
    out.append("</svg>")
    return "".join(out)


def _events_chart(payload: dict[str, Any], markers: list[dict[str, Any]]) -> str:
    moments = [_parse(payload["first_failure"]), _parse(payload["last_failure"])]
    moments += [_parse(lead["timestamp"]) for lead in markers]
    start, end = min(moments), max(moments)
    margin = max((end - start) * 0.08, timedelta(minutes=5))
    scale = _Scale(start - margin, end + margin)
    top = LABEL_ROW * LABEL_ROWS + 6
    bottom = top + 60
    return "".join(
        [
            _svg_open(bottom + AXIS, "Failures and changes"),
            _failure_band(payload, scale, top, bottom),
            f'<line class="frame" x1="{LEFT}" y1="{bottom}" x2="{WIDTH - RIGHT}" y2="{bottom}"/>',
            _markers(scale, markers, top, bottom),
            _axis(scale, bottom),
            "</svg>",
        ]
    )


def _svg_open(height: int, label: str) -> str:
    return (
        f'<svg class="chart" viewBox="0 0 {WIDTH} {height}" role="img" aria-label="{escape(label)}" '
        'xmlns="http://www.w3.org/2000/svg">'
    )


def _panel_frame(top: int, height: int, label: str) -> str:
    return (
        f'<line class="frame" x1="{LEFT}" y1="{top + height}" x2="{WIDTH - RIGHT}" y2="{top + height}"/>'
        f'<text class="tick" x="{LEFT - 6}" y="{top + 10}" text-anchor="end">{escape(label)}</text>'
    )


def _line(
    scale: _Scale,
    values: list[tuple[datetime, float | None]],
    top: int,
    height: int,
    css: str,
    unit: str,
    steps: bool = False,
) -> str:
    known = [value for _, value in values if value is not None]
    if not known:
        return ""
    peak = max(max(known), 1)
    runs: list[list[str]] = [[]]
    previous: float | None = None
    for moment, value in values:
        if value is None:
            if runs[-1]:
                runs.append([])
            previous = None
            continue
        x, y = scale.x(moment), top + height - height * value / peak
        if steps and previous is not None:
            runs[-1].append(f"{x:.1f},{previous:.1f}")
        runs[-1].append(f"{x:.1f},{y:.1f}")
        previous = y
    title = f"<title>{escape(unit)}</title>"
    out = []
    for run in runs:
        if len(run) > 1:
            out.append(f'<polyline class="{css}" points="{" ".join(run)}">{title}</polyline>')
        elif run:
            # A value between two gaps: a dot, or it would not show.
            x, y = run[0].split(",")
            out.append(f'<circle class="{css}" cx="{x}" cy="{y}" r="1.8">{title}</circle>')
    return "".join(out)


def _failure_band(payload: dict[str, Any], scale: _Scale, top: int, bottom: int) -> str:
    if not payload.get("first_failure"):
        return ""
    first, last = _parse(payload["first_failure"]), _parse(payload["last_failure"])
    x0, x1 = scale.x(first), scale.x(last)
    return (
        f'<rect class="band" x="{x0:.1f}" y="{top}" width="{max(x1 - x0, 2):.1f}" height="{bottom - top}">'
        f"<title>Failures logged: {escape(_when(first.isoformat()))} → {escape(_when(last.isoformat()))} UTC</title>"
        "</rect>"
    )


def _vertical(scale: _Scale, moment: datetime, top: int, bottom: int, css: str, title: str) -> str:
    if not scale.contains(moment):
        return ""
    x = scale.x(moment)
    return (
        f'<line class="{css}" x1="{x:.1f}" y1="{top}" x2="{x:.1f}" y2="{bottom}">'
        f"<title>{escape(title)}: {escape(_when(moment.isoformat()))} UTC</title></line>"
    )


def _markers(scale: _Scale, leads: list[dict[str, Any]], top: int, bottom: int) -> str:
    """One line per lead in the range, labels on the first free row above the chart."""
    out = []
    row_ends = [float("-inf")] * LABEL_ROWS
    for lead in sorted(leads, key=lambda item: item["timestamp"]):
        moment = _parse(lead["timestamp"])
        if not scale.contains(moment):
            continue
        x = scale.x(moment)
        label = f"{_short_method(lead['method'])} {_short_resource(lead['resource_name'])}"
        title = (
            f"{lead['strength']}: {lead['method']} {lead['resource_name']} by {lead.get('actor') or 'unknown'}, "
            f"{_when(lead['timestamp'])} UTC"
        )
        css = f"mark {lead['strength']}"
        out.append(
            f'<line class="{css}" x1="{x:.1f}" y1="{top}" x2="{x:.1f}" y2="{bottom}">'
            f"<title>{escape(title)}</title></line>"
        )
        width = 6.2 * len(label)
        row = next((index for index, end in enumerate(row_ends) if x > end + 8), None)
        if row is None:
            continue
        anchor_x = min(x, WIDTH - RIGHT - width)
        row_ends[row] = anchor_x + width
        y = LABEL_ROW * (row + 1)
        out.append(
            f'<text class="{css}" x="{anchor_x:.1f}" y="{y}"><title>{escape(title)}</title>{escape(label)}</text>'
        )
    return "".join(out)


def _axis(scale: _Scale, y: int) -> str:
    minutes = next((step for step in _TICKS_MINUTES if scale.span / 60 / step <= _MAX_TICKS), _TICKS_MINUTES[-1])
    tick = timedelta(minutes=minutes)
    first = scale.start.replace(second=0, microsecond=0)
    first -= (
        timedelta(minutes=(first.hour * 60 + first.minute) % minutes)
        if minutes < 1440
        else timedelta(hours=first.hour, minutes=first.minute)
    )
    with_date = scale.span > 20 * 3600
    out = []
    moment = first
    while moment <= scale.end:
        if moment >= scale.start:
            x = scale.x(moment)
            text = moment.strftime("%m-%d %H:%M" if with_date else "%H:%M")
            out.append(
                f'<line class="frame" x1="{x:.1f}" y1="{y}" x2="{x:.1f}" y2="{y + 4}"/>'
                f'<text class="tick" x="{x:.1f}" y="{y + 16}" text-anchor="middle">{text}</text>'
            )
        moment += tick
    out.append(f'<text class="tick" x="{WIDTH - RIGHT}" y="{y + 16}" text-anchor="end">UTC</text>')
    return "".join(out)


def _legend() -> str:
    items = [
        ("strong", "strong lead"),
        ("possible", "possible lead"),
        ("excluded", "after the start (excluded)"),
        ("start", "5xx start per the metrics"),
    ]
    spans = "".join(f'<span><i class="key {css}"></i>{escape(text)}</span>' for css, text in items)
    return (
        f'<p class="legend">{spans}<span><i class="key lat"></i>p95 latency</span>'
        '<span><i class="key inst"></i>instances</span></p>'
    )


# --- Formatting -----------------------------------------------------------------------------


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _when(value: str | None) -> str:
    return "-" if value is None else _parse(value).strftime("%Y-%m-%d %H:%M:%S")


def _duration(seconds: float) -> str:
    if seconds < 90:
        return f"{seconds:.0f} s"
    if seconds < 90 * 60:
        return f"{seconds / 60:.0f} min"
    return f"{seconds / 3600:.1f} h"


def _short_method(method: str) -> str:
    return method.rsplit(".", 1)[-1]


def _short_resource(resource: str) -> str:
    for suffix in _VERSION_SUFFIXES:
        if suffix in resource:
            resource = resource.split(suffix, 1)[0]
    return resource.rstrip("/").rsplit("/", 1)[-1]


def _link(url: str | None, text: str) -> str:
    if not url or not url.startswith("https://"):
        return ""
    return f'<a href="{escape(url, quote=True)}" target="_blank" rel="noopener">{escape(text)}</a>'


_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>{style}</style>
</head>
<body>
<main>
{body}
<footer>{footer}</footer>
</main>
</body>
</html>
"""

_STYLE = """
:root { --bg:#fbfbfa; --fg:#1d1f23; --muted:#6b7078; --line:#d9dbdf; --card:#ffffff;
  --req:#c9ced6; --err:#d1453b; --lat:#3d6fd8; --inst:#7d8590; --band:rgba(209,69,59,.08);
  --strong:#d1453b; --possible:#c98a12; --excluded:#5b8def; --start:#8a3ffc; --warn:#8a5a00; }
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { --bg:#16181c; --fg:#e6e7ea;
  --muted:#9aa0a8; --line:#33363d; --card:#1e2127; --req:#4a505a; --err:#f0645a; --lat:#7aa2ff;
  --inst:#a3aab4; --band:rgba(240,100,90,.12); --strong:#f0645a; --possible:#e8b04a; --excluded:#7aa2ff;
  --start:#b48cff; --warn:#e8b04a; } }
:root[data-theme="dark"] { --bg:#16181c; --fg:#e6e7ea; --muted:#9aa0a8; --line:#33363d; --card:#1e2127;
  --req:#4a505a; --err:#f0645a; --lat:#7aa2ff; --inst:#a3aab4; --band:rgba(240,100,90,.12);
  --strong:#f0645a; --possible:#e8b04a; --excluded:#7aa2ff; --start:#b48cff; --warn:#e8b04a; }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--fg);
  font:14px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
main { max-width:1080px; margin:0 auto; padding:24px 16px 48px; }
h1 { font-size:24px; margin:0 0 4px; } h2 { font-size:17px; margin:0 0 8px; }
section, header { background:var(--card); border:1px solid var(--line); border-radius:8px;
  padding:16px 18px; margin:0 0 16px; }
.summary { margin:0 0 10px; }
dl { display:grid; grid-template-columns:max-content 1fr; gap:2px 14px; margin:0; }
dt { color:var(--muted); } dd { margin:0; overflow-wrap:anywhere; }
.muted { color:var(--muted); font-size:13px; }
.warn { color:var(--warn); }
.badge { display:inline-block; font-size:12px; font-weight:600; padding:1px 8px; border-radius:10px;
  border:1px solid currentColor; vertical-align:middle; }
.badge.ok { color:var(--muted); } .badge.partial { color:var(--warn); }
.badge.strong { color:var(--strong); } .badge.possible { color:var(--possible); }
.badge.excluded { color:var(--excluded); } .badge.unlikely { color:var(--muted); }
table { width:100%; border-collapse:collapse; font-size:13px; }
th, td { text-align:left; padding:5px 8px; border-bottom:1px solid var(--line); vertical-align:top; }
td.num { text-align:right; font-variant-numeric:tabular-nums; }
table.phases { width:auto; margin-bottom:8px; } table.phases td { text-align:right; }
.leads { padding-left:20px; margin:0 0 8px; } .leads li { margin:0 0 10px; }
a { color:var(--lat); }
.chart { width:100%; height:auto; display:block; margin-top:6px; overflow:visible; }
.chart .frame { stroke:var(--line); }
.chart .tick { fill:var(--muted); font-size:11px; }
.chart .req { fill:var(--req); } .chart .err { fill:var(--err); }
.chart .band { fill:var(--band); }
.chart polyline { fill:none; stroke-width:1.6; }
.chart .lat { stroke:var(--lat); } .chart .inst { stroke:var(--inst); }
.chart circle.lat { fill:var(--lat); stroke:none; } .chart circle.inst { fill:var(--inst); stroke:none; }
.chart line.mark { stroke-width:1.6; } .chart text.mark { font-size:11px; font-weight:600; }
.chart line.strong { stroke:var(--strong); } .chart text.strong { fill:var(--strong); }
.chart line.possible { stroke:var(--possible); stroke-dasharray:4 3; } .chart text.possible { fill:var(--possible); }
.chart line.excluded { stroke:var(--excluded); stroke-dasharray:2 3; } .chart text.excluded { fill:var(--excluded); }
.chart line.start { stroke:var(--start); stroke-width:1.4; stroke-dasharray:6 3; }
.legend { display:flex; flex-wrap:wrap; gap:6px 16px; font-size:12px; color:var(--muted); margin:6px 0 0; }
.key { display:inline-block; width:14px; height:3px; margin-right:6px; vertical-align:middle; }
.key.strong { background:var(--strong); } .key.possible { background:var(--possible); }
.key.excluded { background:var(--excluded); } .key.start { background:var(--start); }
.key.lat { background:var(--lat); } .key.inst { background:var(--inst); }
details summary { cursor:pointer; color:var(--muted); font-size:13px; }
footer { color:var(--muted); font-size:12px; text-align:center; margin-top:24px; }
@media (max-width:640px) { dl { grid-template-columns:1fr; } th, td { padding:4px; } }
"""
