"""Sets what a firewall is using against what its model allows, and says how close it is.

For each row of the report: the current count, the limit, the percentage and a status. A row is `ok` below the warning
threshold (70% by default), `warning` from there, `critical` from the critical threshold (90%), and `over` at or above
100%. A row with no limit or no reading is `unknown`.

Rows that change from moment to moment (sessions, connections per second, throughput) can also be judged over a time
frame instead of at this instant: the average or the busiest moment of the last day, week or month. Every figure comes
from what was read in this run, from this firewall or this file alone, never from earlier runs:

* a tech support file carries the firewall's own record of all three, every 10 minutes, for the last few days
  (`DeviceSnapshot.timeline`);
* the firewall keeps a history of its session table (last 24 hours, 7 days, 13 weeks, in whole percentages), which the
  file holds too, used for sessions over a time frame the timeline does not cover;
* connections per second are also averaged since the firewall last started (sessions created since bootup / uptime).

The three are also summed up at the top of the report (`Analysis.utilization`): what the firewall does now, on average
and at its busiest, against what its model allows.
"""

import datetime
from dataclasses import dataclass, field
from typing import Any

from upgrade_assurance_cli.cli.capacity_collect import (
    DP_MEMORY,
    DeviceSnapshot,
    Evidence,
)
from upgrade_assurance_cli.cli.capacity_chart import amount as chart_amount
from upgrade_assurance_cli.cli.capacity_chart import line_chart, lines_chart
from upgrade_assurance_cli.cli.limits import Limit, Limits

# name -> days; `all` is whatever the file holds. A tech support file holds the firewall's readings for a few days and
# the history the firewall keeps: per minute for an hour, per hour for 24 hours, per day for 7 days and per week for 13
# weeks.
WINDOWS = {"hour": 1 / 24, "day": 1, "week": 7, "month": 30, "all": None}
DEFAULT_WARNING = 70.0
DEFAULT_CRITICAL = 90.0
STATUSES = ("over", "critical", "warning", "ok", "unknown")  # worst first
TIMED = (
    "connections_per_second",
    "max_sessions",
    "threat_prevention_throughput",
)
HEADLINE = (  # the report's summary at the top: row, title, unit
    ("threat_prevention_throughput", "Throughput utilization", "Mbps"),
    ("max_sessions", "Session utilization", "sessions"),
    ("connections_per_second", "Connections per second utilization", "cps"),
)
_FROM_READING = {
    "connections_per_second": lambda r: r.cps,
    "max_sessions": lambda r: r.sessions,
    "threat_prevention_throughput": lambda r: r.kbps / 1000,
}
WINDOW_LABELS = {
    "hour": "the last hour",
    "day": "the last 24 hours",
    "week": "the last 7 days",
    "month": "the last 30 days",
    "all": "all the data the source holds",
}
# the history the firewall keeps, for each time frame: (its series, how many values, hours each value covers)
HISTORY_SERIES = {
    "hour": ("minute", 60, 1 / 60),
    "day": ("hour", 24, 1),
    "week": ("day", 7, 24),
    "month": (
        "week",
        4,
        168,
    ),  # the firewall keeps weeks, not days: four weeks are 28 days
    "all": ("week", 13, 168),
}
HISTORY_WORDS = {
    "minute": "per minute",
    "hour": "per hour",
    "day": "per day",
    "week": "per week",
}
STATS = ("average", "peak")


@dataclass
class WindowStat:
    average_pct: float
    peak_pct: float
    samples: int
    source: (
        str  # "log": the TSF's monitor log, "device": the history the firewall keeps
    )
    since: datetime.datetime | None = None
    until: datetime.datetime | None = None
    average: float | None = None  # in the row's unit, when known
    peak: float | None = None
    peak_at: datetime.datetime | None = None
    p95_pct: float | None = (
        None  # the level it stayed under for 95% of the time (readings only)
    )
    p95: float | None = None
    cadence_min: float | None = None  # minutes between readings, for "log"
    noun: str = "the firewall's own readings in the tech support file"
    series: str = ""  # for "device": which history ("per hour", ...)
    span_hours: float | None = None  # how much time the figures cover


@dataclass
class Utilization:
    """One of the three figures summed up at the top of the report."""

    key: str
    title: str
    unit: str
    limit: float | int | None
    limit_text: str
    now: float | None
    now_pct: float | None
    average: float | None = None
    average_pct: float | None = None
    peak: float | None = None
    peak_pct: float | None = None
    peak_at: datetime.datetime | None = None
    period: str = ""  # what the average and the peak are taken over, in words
    status: str = "unknown"
    p95: float | None = None
    p95_pct: float | None = None
    # a second comparison worth showing (throughput against the App-ID figure)
    also: str = ""
    # connections per second averaged since the firewall last started
    since_boot: str = ""
    # for a processor or memory figure that is high: what to do next
    advice: str = ""
    # the four load figures: the average and peak over each time frame, the readings drawn and the chart itself
    frames: dict = field(default_factory=dict)
    series: list = field(default_factory=list)
    chart: str = ""
    # for a figure made of several resources (the data plane's memory): one row each, {name, latest, frames}
    parts: list = field(default_factory=list)
    # for a figure drawn as a share of a limit: (the limit, its unit), so charts and tables can give amounts, not only %
    amounts: tuple | None = None
    covers: str = ""  # what the frames are taken over, in words
    facts: list = field(
        default_factory=list
    )  # more to say about the figure: the 95th percentile, the highest reading
    whole: bool = (
        False  # kept in whole percentages by the firewall: a value under 1% is shown as "<1%"
    )


@dataclass
class Finding:
    key: str
    label: str
    category: str
    current: float | int | None
    limit: float | int | None
    limit_raw: Any = None
    unit: str | None = None
    percent: float | None = None  # now
    windows: dict[str, WindowStat] = field(default_factory=dict)
    basis_percent: float | None = None  # what the status is judged on
    basis: str = "now"  # "now", or what the percentage is an average or peak of
    status: str = "unknown"
    notes: list[str] = field(default_factory=list)
    overridden: bool = False
    evidence: Evidence | None = (
        None  # where the current figure came from, and the proof
    )
    limit_source: str = ""  # where the maximum came from


@dataclass
class Analysis:
    snapshot: DeviceSnapshot
    findings: list[Finding]
    warning: float
    critical: float
    window: str | None
    stat: str
    model_known: bool
    datasheet: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    limits_source: dict = field(default_factory=dict)
    basis: list[str] = field(
        default_factory=list
    )  # how the maximums were chosen, for "Where each number comes from"
    utilization: list[Utilization] = field(default_factory=list)
    trends: list[Utilization] = field(
        default_factory=list
    )  # sessions, throughput and connections per second over time

    @property
    def counts(self) -> dict[str, int]:
        return {s: sum(1 for f in self.findings if f.status == s) for s in STATUSES}

    @property
    def verdict(self) -> str:
        counts = dict(self.counts)
        for (
            u
        ) in self.utilization:  # the load of the processors counts as much as any row
            counts[u.status] = counts.get(u.status, 0) + 1
        if counts["over"] or counts["critical"]:
            return "critical"
        if counts["warning"]:
            return "attention"
        return "healthy" if counts["ok"] else "unknown"

    def worst(self, n: int = 5) -> list[Finding]:
        measured = [f for f in self.findings if f.basis_percent is not None]
        return sorted(measured, key=lambda f: f.basis_percent, reverse=True)[:n]

    def basis_label(self) -> str:
        if not self.window:
            return "Current reading"
        return f"{'Average' if self.stat == 'average' else 'Busiest moment'} over {WINDOW_LABELS[self.window]}"


# What the firewall itself says it enforces (platform.xml in the tech support file), by report row. Rows that platform.xml
# does not list (service groups, FQDN objects, IP-user mappings, tunnels) keep the published figure.
PLATFORM_ROWS = {
    "security_rules": "max-policy-rule",
    "nat_rules": "max-nat-policy-rule",
    "decryption_rules": "max-ssl-policy-rule",
    "app_override_rules": "max-oride-policy-rule",
    "qos_rules": "max-qos-policy-rule",
    "pbf_rules": "max-pbf-policy-rule",
    "address_objects": "max-address",
    "address_groups": "max-address-group",
    "address_group_members": "max-address-per-group",
    "service_objects": "max-service",
    "service_group_members": "max-service-per-group",
    "virtual_routers": "max-vrouter",
    "virtual_wires": "max-vwire",
    "custom_app_ids": "max-signature",
    "security_zones": "max-zone",
    "gp_tunnels": "max-ssl-tunnel",  # the datasheet's "Max tunnels (SSL, IPSec, and IKE with XAUTH)": equal on all hardware
}


def status_of(percent: float | None, warning: float, critical: float) -> str:
    if percent is None:
        return "unknown"
    if percent >= 100:
        return "over"
    if percent >= critical:
        return "critical"
    if percent >= warning:
        return "warning"
    return "ok"


def _limit_source(limits: Limits, spec: dict, model: str | None, published) -> str:
    """Where a row's maximum comes from, in words."""
    if published is None:
        return "No published figure for this model."
    if published.overridden:
        return "capacity-overrides.yaml: a correction made for this customer."
    name = limits.fields.get(spec["field"], {}).get("name", spec["field"])
    found = limits.find_model(model or "") or model
    entry = limits.models.get(found or "") or {}
    if entry.get("type") == "vm":
        return (
            f"Palo Alto Networks, VM-Series \u201cMaximum Limits Based on Memory\u201d ({entry['pan_os']}): "
            f"{entry['tier']}, {entry['memory_gb']:g} GB, \u201c{name}\u201d."
        )
    text = f"Palo Alto Networks product comparison page: model {found}, field \u201c{name}\u201d."
    if published.published_as:
        text += f" Published as {published.published_as}: the lower figure is used."
    if published.corrected:
        text = (
            f"Not published by Palo Alto Networks for the {found}. "
            f"{published.corrected}"
        )
    return text


def _percent(current: float | int | None, limit: float | int | None) -> float | None:
    if current is None or not limit:
        return None
    return round(current / limit * 100, 2)


def _hours(a: datetime.datetime, b: datetime.datetime) -> float:
    return (b - a).total_seconds() / 3600


def _percentile(sorted_values: list[float], q: float) -> float:
    index = min(
        len(sorted_values) - 1, max(0, int(round(q * (len(sorted_values) - 1))))
    )
    return sorted_values[index]


def _stat_of(
    points: list[tuple[datetime.datetime, float]],
    limit,
    days: float | None,
    noun: str = "the firewall's own readings in the tech support file",
) -> WindowStat | None:
    """Average, 95th percentile and busiest moment of readings over the last `days` before the newest reading (all of
    them for None). `points` are (time, value), oldest first; the figures are percentages of `limit`.
    """
    if not points or not limit:
        return None
    end = points[-1][0]
    chosen = [
        p for p in points if days is None or p[0] > end - datetime.timedelta(days=days)
    ]
    if not chosen:
        return None
    values = [v for _, v in chosen]
    busiest = max(range(len(values)), key=values.__getitem__)
    average = sum(values) / len(values)
    gaps = sorted(
        (b[0] - a[0]).total_seconds() / 60 for a, b in zip(chosen, chosen[1:])
    )
    p95 = _percentile(sorted(values), 0.95)
    return WindowStat(
        _percent(average, limit),
        _percent(values[busiest], limit),
        len(values),
        "log",
        chosen[0][0],
        chosen[-1][0],
        average,
        values[busiest],
        chosen[busiest][0],
        _percent(p95, limit),
        p95,
        gaps[len(gaps) // 2] if gaps else None,
        noun,
        "",
        _hours(chosen[0][0], chosen[-1][0]),
    )


def _samples_stat(
    points: list[tuple[datetime.datetime, float, float]],
    days: float | None,
    noun: str,
) -> WindowStat | None:
    """Average and peak over the last `days` before the newest sample (all of them for None). Each point is (time,
    average, highest) of one sample of the management plane monitor: the average over the frame is the mean of the
    samples' averages, the peak the highest of their highest values."""
    if not points:
        return None
    end = points[-1][0]
    chosen = [
        p for p in points if days is None or p[0] > end - datetime.timedelta(days=days)
    ]
    if not chosen:
        return None
    average = sum(p[1] for p in chosen) / len(chosen)
    top = max(chosen, key=lambda p: p[2])
    gaps = sorted(
        (b[0] - a[0]).total_seconds() / 60 for a, b in zip(chosen, chosen[1:])
    )
    return WindowStat(
        _percent(average, 100),
        _percent(top[2], 100),
        len(chosen),
        "log",
        chosen[0][0],
        chosen[-1][0],
        average,
        top[2],
        top[0],
        None,
        None,
        gaps[len(gaps) // 2] if gaps else None,
        noun,
        "",
        _hours(chosen[0][0], chosen[-1][0]),
    )


def _timeline_window(
    snapshot: DeviceSnapshot, key: str, limit, days: float | None
) -> WindowStat | None:
    """Average and busiest moment of one row over the last `days` of the TSF's timeline (all of it for None)."""
    value = _FROM_READING[key]
    return _stat_of([(r.t, value(r)) for r in snapshot.timeline], limit, days)


def _history_window(
    history: dict[str, dict[str, list[int]]], window: str
) -> WindowStat | None:
    """Average and busiest moment over a time frame, from the history the firewall keeps (whole percentages, newest
    value first). It keeps minutes for an hour, hours for a day, days for a week and weeks for 13 weeks.
    """
    name, count, hours = HISTORY_SERIES[window]
    averages = (history.get(name) or {}).get("average")
    maximums = (history.get(name) or {}).get("maximum")
    if not averages or not maximums:
        return None
    averages, maximums = averages[:count], maximums[:count]
    return WindowStat(
        sum(averages) / len(averages),
        float(max(maximums)),
        len(averages),
        "device",
        noun="the history the firewall keeps",
        series=HISTORY_WORDS[name],
        span_hours=len(averages) * hours,
    )


def _covers(found: WindowStat, window: str) -> bool:
    """Whether the figures span the whole time frame (a tenth of it, at most an hour, of slack)."""
    if window == "all" or found.span_hours is None:
        return True
    wanted = (WINDOWS[window] or 0) * 24
    return found.span_hours >= wanted - min(1.0, wanted * 0.1) - (
        HISTORY_SERIES[window][2] if found.source == "device" else 0
    )


def _span_text(hours: float) -> str:
    if hours < 1.5:
        return f"{hours * 60:.0f} minutes"
    if hours < 72:
        return f"{hours:.0f} hours"
    return f"{hours / 24:.0f} days"


def _period(found: WindowStat, window: str | None) -> str:
    """What an average and a peak are taken over, in words."""
    if found.source == "log":
        text = (
            f"{_span_text(found.span_hours or 0)} of {found.noun} ({found.samples} readings"
            + (
                (
                    ", about every minute"
                    if round(found.cadence_min) == 1
                    else f", about every {found.cadence_min:.0f} minutes"
                )
                if found.cadence_min
                else ""
            )
            + f", {found.since:%d %b %H:%M} to {found.until:%d %b %H:%M})"
        )
        if window and window != "all" and not _covers(found, window):
            return f"{WINDOW_LABELS[window]}, of which the source covers {text}"
        return (
            f"{WINDOW_LABELS[window]}: {text}" if window and window != "all" else text
        )
    span = _span_text(found.span_hours or 0)
    detail = f"{found.noun} ({found.series}, in whole percentages, so the figures are approximate)"
    if window == "month":
        return f"{span} (the firewall keeps weeks: four weeks stand for the last 30 days), from {detail}"
    if window and window != "all" and not _covers(found, window):
        return f"{WINDOW_LABELS[window]}, of which the firewall holds {span}, from {detail}"
    return (
        f"{span if window in (None, 'all') else WINDOW_LABELS[window]}, from {detail}"
    )


def _since_boot(snapshot: DeviceSnapshot, limit):
    """Connections per second averaged since the firewall last started: (cps, % of the limit, in words), or None."""
    created, up = snapshot.sessions_since_boot, snapshot.uptime_s
    if not created or not up:
        return None
    cps = created / up
    ago = f"{up / 86400:.0f} days" if up >= 86400 else f"{up / 3600:.0f} hours"
    return (
        cps,
        _percent(cps, limit),
        f"since the firewall last started, {ago} ago ({created:,} sessions created in that time)",
    )


def _traffic_card(
    u: Utilization,
    f: Finding,
    snapshot: DeviceSnapshot,
    warning: float,
    critical: float,
) -> None:
    """Gives a headline figure (sessions, throughput, connections per second) the card the CPU and memory have: a chart
    over the last 3 days and the average and peak over the last hour, 24 hours and 3 days, all in amounts as well as
    percent. From the firewall's own readings every 10 minutes in the tech support file; for sessions, when it holds
    none, from the history the firewall keeps. Nothing is added when no limit is known to draw a share of.
    """
    if not f.limit:
        return
    scale = f.limit / 100
    u.amounts = (f.limit, u.unit)
    if snapshot.timeline:
        end = snapshot.timeline[-1].t
        start = max(snapshot.timeline[0].t, end - datetime.timedelta(hours=72))
        pick = _FROM_READING[f.key]
        readings = [r for r in snapshot.timeline if start < r.t <= end]
        points = [(r.t, pick(r) / scale, pick(r) / scale) for r in readings]
        if len(points) < 2:
            return
        u.frames, longest = _frames(
            points, (start, end), "the data plane monitor log", scale
        )
        u.covers = _period(longest, None) if longest else ""
        values = sorted(pick(r) for r in readings)
        p95, top = _percentile(values, 0.95), max(readings, key=pick)
        say = lambda v: f"{chart_amount(v, u.unit)} ({v / scale:.1f}%)"  # noqa: E731
        u.facts = [
            f"For 95% of the readings it was under {say(p95)}.",
            f"Highest reading: {say(pick(top))}, on {top.t:%d %b %H:%M}.",
        ]
    elif f.key == "max_sessions" and snapshot.session_history:
        u.frames, longest = _history_frames(snapshot.session_history)
        u.covers = _period(longest, None) if longest else ""
        points = _history_series(snapshot.session_history, snapshot.taken_at)
    else:
        return
    u.series = points
    u.chart = line_chart(
        points,
        average=sum(p[1] for p in points) / len(points) if points else None,
        warning=warning,
        critical=critical,
        label=u.title,
        amounts=u.amounts,
    )


def _headline(
    findings: list[Finding],
    snapshot: DeviceSnapshot,
    limits: Limits,
    window: str | None,
    stat: str = "average",
    warning: float = DEFAULT_WARNING,
    critical: float = DEFAULT_CRITICAL,
    app_id_limit: float | None = None,
) -> list[Utilization]:
    """The three figures for the top of the report: now, on average and at the busiest, with what they are taken
    over. The selected time frame when there is one; otherwise all the timeline the file holds, or for sessions the
    last day of the history the firewall keeps when the file has no timeline."""
    out = []
    for key, title, unit in HEADLINE:
        f = next((x for x in findings if x.key == key), None)
        if f is None:
            continue
        if window:
            found, over = f.windows.get(window), window
        elif snapshot.timeline:
            found, over = _timeline_window(snapshot, key, f.limit, None), None
        elif (
            key == "max_sessions"
        ):  # no timeline in the file: the session history the firewall keeps
            found, over = f.windows.get("day"), "day"
        else:
            found, over = None, None
        u = Utilization(
            key=key,
            title=title,
            unit=unit,
            limit=f.limit,
            limit_text=f.limit_source,
            now=f.current,
            now_pct=f.percent,
            status=f.status,
        )
        if found is not None:
            scale = (f.limit or 0) / 100

            def value(exact, pct):
                if exact is not None:
                    return exact
                return pct * scale if pct is not None and scale else None

            u.average_pct, u.peak_pct = found.average_pct, found.peak_pct
            u.average = value(found.average, found.average_pct)
            u.peak = value(found.peak, found.peak_pct)
            u.p95_pct, u.p95 = found.p95_pct, value(found.p95, found.p95_pct)
            u.peak_at = found.peak_at
            u.period = _period(found, over)
        boot = (
            _since_boot(snapshot, f.limit) if key == "connections_per_second" else None
        )
        if boot:
            cps, pct, words = boot
            if (
                u.average_pct is None
            ):  # nothing else to average: since the last start is the average
                u.average, u.average_pct, u.period = cps, pct, words
            else:
                u.since_boot = (
                    f"Average {words}: {cps:,.0f} cps"
                    + (f" ({pct:.1f}%)" if pct is not None else "")
                    + "."
                )
        if key == "threat_prevention_throughput" and f.current is not None:
            app_id = (
                app_id_limit
                or limits.field_value(
                    snapshot.model or "", "app_id_firewall_throughput_appmix"
                )[0]
            )
            if app_id:
                u.also = (
                    f"Against the App-ID firewall throughput ({app_id / 1000:g} Gbps): "
                    f"{_percent(f.current, app_id):.1f}% now"
                    + (
                        f", {_percent(u.peak, app_id):.1f}% at the busiest"
                        if u.peak is not None
                        else ""
                    )
                    + "."
                )
        _traffic_card(u, f, snapshot, warning, critical)
        out.append(u)
    out.extend(_resources(snapshot, warning, critical))
    return out


RESOURCE_KEYS = ("dp_cpu", "dp_buffer", "mp_cpu", "mp_memory")
FRAMES = ("hour", "day", "3d")
FRAME_TITLES = {"hour": "Last hour", "day": "24 hours", "3d": "3 days"}
FRAME_HOURS = {"hour": 1, "day": 24, "3d": 72}

Point = tuple[
    datetime.datetime, float, float
]  # (time, value, highest value at that time)


def monitor_window(
    snapshot: DeviceSnapshot,
) -> tuple[datetime.datetime, datetime.datetime] | None:
    """The period the CPU and memory figures are taken over: what both monitor logs of the tech support file cover
    (the management plane's and the data plane's), at most the last 3 days. All four figures use it, so they always
    describe the same time."""
    series = [s for s in (snapshot.mp_timeline, snapshot.dp_timeline) if s]
    if not series:
        return None
    end = min(s[-1].t for s in series)
    start = max(max(s[0].t for s in series), end - datetime.timedelta(hours=72))
    return (start, end) if start <= end else None


def _frames(
    points: list[Point],
    window: tuple[datetime.datetime, datetime.datetime],
    noun: str,
    scale: float | None = None,
) -> tuple[dict[str, dict | None], WindowStat | None]:
    """The average and the peak over the last hour, 24 hours and 3 days of `window`, from readings (time, value,
    highest). A period the readings do not cover is None. The 3-day figure is given when they cover more than a day,
    with how many hours that is. Also the figures of the longest period, for saying what it covers.
    """
    start, end = window
    held = (end - start).total_seconds() / 3600
    frames: dict[str, dict | None] = {}
    longest = None
    for name in FRAMES:
        hours = FRAME_HOURS[name]
        covered = min(hours, held)
        enough = held >= hours * 0.9 if name != "3d" else held > 24
        chosen = [
            p for p in points if end - datetime.timedelta(hours=covered) < p[0] <= end
        ]
        if not enough or not chosen:
            frames[name] = None
            continue
        average, peak = sum(p[1] for p in chosen) / len(chosen), max(
            p[2] for p in chosen
        )
        frames[name] = {
            "average": round(average, 1),
            "peak": round(peak, 1),
            "hours": round(covered, 1),
        }
        if scale:  # a share of a limit: the amounts too (one percent is `scale`)
            frames[name].update(
                average_amount=average * scale, peak_amount=peak * scale
            )
        longest = _samples_stat(chosen, None, noun)
    return frames, longest


def _history_frames(
    history: dict[str, dict[str, list[int]]],
) -> tuple[dict[str, dict | None], WindowStat | None]:
    """When a tech support file's data plane log has no per-minute readings: the last hour and 24 hours from the
    history the firewall keeps (per minute, per hour). It holds no 3 days that end when the file was taken: its days
    are whole days."""
    frames: dict[str, dict | None] = dict.fromkeys(FRAMES)
    longest = None
    for name, window in (("hour", "hour"), ("day", "day")):
        found = _history_window(history, window)
        if found is not None and _covers(found, window):
            frames[name] = {
                "average": round(found.average_pct, 1),
                "peak": round(found.peak_pct, 1),
                "hours": FRAME_HOURS[name],
            }
            longest = found
    return frames, longest


def _history_series(
    history: dict[str, dict[str, list[int]]], taken_at: datetime.datetime | None
) -> list[Point]:
    """The firewall's own history to draw: per hour for the last day."""
    found = history.get("hour") or {}
    average, maximum = found.get("average"), found.get("maximum")
    if taken_at is None or not average or not maximum:
        return []
    return [
        (taken_at - datetime.timedelta(hours=i), float(a), float(m))
        for i, (a, m) in reversed(list(enumerate(zip(average, maximum))))
    ]


def _resource(
    key: str,
    title: str,
    latest: float | None,
    frames: dict[str, dict | None],
    longest: WindowStat | None,
    series: list[Point],
    what: str,
    warning: float,
    critical: float,
    whole: bool = False,
    lines: int = 2,
) -> Utilization | None:
    """One load figure (in % of what it can do): the latest reading, and the average and peak over the last hour,
    24 hours and 3 days. It is judged on the worse of the latest reading and the averages; a peak is shown but does not
    set the status, so a short burst cannot turn the report red."""
    held = [f for f in frames.values() if f]
    if latest is None and not held:
        return None
    u = Utilization(
        key=key, title=title, unit="%", limit=100, limit_text=what,
        now=latest, now_pct=latest, frames=frames, series=series, whole=whole,
    )  # fmt: skip
    if held:
        u.average = u.average_pct = held[-1]["average"]
        u.peak = u.peak_pct = held[-1]["peak"]
        u.period = _period(longest, None) if longest else ""
    levels = [v for v in [latest, *(f["average"] for f in held)] if v is not None]
    u.status = status_of(max(levels), warning, critical) if levels else "unknown"
    values = [p[1] for p in series]
    u.chart = line_chart(
        series if lines == 2 else [(t, v, None) for t, v, _ in series],
        average=sum(values) / len(values) if values else None,
        warning=warning,
        critical=critical,
        label=title,
        approximate=whole,
    )
    return u


MEMORY_NAMES = {
    "packet buffer": "Packet buffer",
    "packet descriptor": "Packet descriptor",
    "packet descriptor (on-chip)": "Packet descriptor (on-chip)",
}


def _dp_memory(snapshot, dp, window, noun, warning, critical) -> Utilization | None:
    """The data plane's memory: every resource the firewall reports (packet buffer, packet descriptors and, on models
    that have them, on-chip packet descriptors), each with its own row and line. The figure is judged on the fullest
    of them."""
    parts, charted, judged = [], [], []
    longest = None
    for name, (average, highest) in DP_MEMORY.items():
        points = [
            (
                r.t,
                getattr(r, average),
                (
                    getattr(r, highest)
                    if getattr(r, highest) is not None
                    else getattr(r, average)
                ),
            )
            for r in dp
            if getattr(r, average) is not None
        ]
        if points:
            frames, found = _frames(points, window, noun)
            latest, series = points[-1][1], points
        else:  # no per-minute readings in the file: the history the firewall keeps
            history = snapshot.memory_history.get(name) or {}
            if not history:
                continue
            frames, found = _history_frames(history)
            latest = ((history.get("minute") or {}).get("average") or [None])[0]
            series = _history_series(history, snapshot.taken_at)
        longest = longest or found
        parts.append({"name": MEMORY_NAMES[name], "latest": latest, "frames": frames})
        charted.append((MEMORY_NAMES[name], series))
        judged.append(
            [
                v
                for v in [latest, *(f["average"] for f in frames.values() if f)]
                if v is not None
            ]
        )
    if not parts:
        return None
    fullest = max(range(len(parts)), key=lambda i: max(judged[i], default=-1))
    u = _resource(
        "dp_buffer", "Data plane memory", parts[fullest]["latest"], parts[fullest]["frames"], longest, [],
        "The data plane's memory for packets: the packet buffer (packets waiting to be processed) and the packet "
        "descriptors (the work queue entries for them). Each reading is a minute. The figure is judged on the fullest "
        "of them.",
        warning, critical, whole=True,
    )  # fmt: skip
    levels = [v for values in judged for v in values]
    u.status = status_of(max(levels), warning, critical) if levels else "unknown"
    u.parts = parts
    u.chart = lines_chart(
        charted, warning=warning, critical=critical, label=u.title, approximate=True
    )
    return u


def _resources(
    snapshot: DeviceSnapshot, warning: float, critical: float
) -> list[Utilization]:
    """The four load figures, from the monitor logs of the tech support file, over the same period, up to the last 3
    days: data plane CPU and memory every minute, management plane CPU and memory every few minutes.
    """
    out: list[Utilization] = []
    window = monitor_window(snapshot)
    inside = (
        (lambda t: window[0] <= t <= window[1]) if window else (lambda t: False)
    )  # noqa: E731
    dp = [r for r in snapshot.dp_timeline if inside(r.t)]
    dp_noun = "the data plane monitor log"
    cpu = [
        (r.t, r.cpu, r.cpu_max if r.cpu_max is not None else r.cpu)
        for r in dp
        if r.cpu is not None
    ]
    if cpu:
        frames, longest = _frames(cpu, window, dp_noun)
        latest, series = cpu[-1][1], cpu
    else:  # no per-minute readings in the file: the history the firewall keeps
        frames, longest = _history_frames(snapshot.cpu_history)
        latest, series = snapshot.dp_cpu_now, _history_series(
            snapshot.cpu_history, snapshot.taken_at
        )
    u = _resource(
        "dp_cpu", "Data plane CPU", latest, frames, longest, series,
        "The whole of the data plane: the average load of the cores that process traffic. Each reading is a minute; "
        "the peak is the busiest core.",
        warning, critical, whole=True,
    )  # fmt: skip
    if u:
        out.append(u)
    u = _dp_memory(snapshot, dp, window, dp_noun, warning, critical)
    if u:
        out.append(u)
    mp = [r for r in snapshot.mp_timeline if inside(r.t)]
    mp_noun = "the management plane monitor log"
    for key, title, pick, lines, what in (
        (
            "mp_cpu", "Management plane CPU",
            lambda r: (r.cpu, r.cpu_max if r.cpu_max is not None else r.cpu), 2,
            "The whole of the management plane: how busy it is. Each reading holds the average and the highest over "
            "the last 180 seconds; the peak is the highest of those.",
        ),
        (
            "mp_memory", "Management plane memory",
            lambda r: (r.memory, r.memory), 1,
            "All of the management plane's memory: the part in use, which is the total less what is available.",
        ),
    ):  # fmt: skip
        points = [(r.t, *pick(r)) for r in mp if pick(r)[0] is not None]
        if not points:
            continue
        frames, longest = _frames(points, window, mp_noun)
        u = _resource(
            key,
            title,
            points[-1][1],
            frames,
            longest,
            points,
            what,
            warning,
            critical,
            lines=lines,
        )
        if u:
            out.append(u)
    for u in out:
        _advise(u, snapshot)
    return out


ELEVATED = ("warning", "critical", "over")
SUPPORT_ADVICE = "To find out why, open a case with Palo Alto Networks Support (TAC) and attach a tech support file."


def _advise(u: Utilization, snapshot: DeviceSnapshot) -> None:
    """For a processor or memory figure that is high: say to take it to Support."""
    if u.status in ELEVATED:
        u.advice = SUPPORT_ADVICE


PANORAMA_BASIS = (
    "A Panorama is measured on its management plane only: the CPU and the memory it used over the last 3 days, read from "
    "the monitor log in its tech support file. It has no model limits to compare with."
)


def _analyze_panorama(
    snapshot: DeviceSnapshot,
    warning: float,
    critical: float,
    window: str | None,
    stat: str,
) -> Analysis:
    """The Panorama mode of the report: management plane CPU and memory over the last 3 days, and nothing else."""
    utilization = [
        u
        for u in _resources(snapshot, warning, critical)
        if u.key in ("mp_cpu", "mp_memory")
    ]
    notes = []
    if not utilization:
        notes.append(
            "The tech support file holds no management plane monitor log, so CPU and memory are not known."
        )
    return Analysis(
        snapshot=snapshot,
        findings=[],
        warning=warning,
        critical=critical,
        window=window,
        stat=stat,
        model_known=True,
        notes=notes,
        basis=[PANORAMA_BASIS],
        utilization=utilization,
    )


def analyze(
    snapshot: DeviceSnapshot,
    limits: Limits,
    *,
    warning: float = DEFAULT_WARNING,
    critical: float = DEFAULT_CRITICAL,
    window: str | None = None,
    stat: str = "average",
) -> Analysis:
    if window is not None and window not in WINDOWS:
        raise ValueError(
            f"Unknown time frame '{window}': use hour, day, week, month or all"
        )
    if stat not in STATS:
        raise ValueError(f"Unknown statistic '{stat}': use average or peak")
    if not 0 < warning < critical <= 100:
        raise ValueError(
            "The warning threshold must be above 0 and below the critical one, which is 100 at most"
        )

    if snapshot.panorama:
        return _analyze_panorama(snapshot, warning, critical, window, stat)

    # A VM-Series firewall is judged on the limits of its size (its memory tier and PAN-OS version), not on a model
    sized = (
        limits.vm_model(snapshot.sw_version, snapshot.vm_tier)
        if snapshot.is_vm
        else None
    )
    lookup = sized or snapshot.model or ""
    own = snapshot.platform_limits  # what the firewall itself enforces
    listed = limits.find_model(lookup) is not None
    model_known = listed or bool(own)
    entry = limits.models.get(sized or "") or {}
    notes = list(snapshot.notes)
    model_name = snapshot.model or ("This VM" if snapshot.is_vm else "This device")
    basis: list[str] = []
    if sized:
        basis.append(
            f"{model_name} is a VM-Series firewall with {entry['memory_gb']:g} GB of memory ({entry['tier']}, PAN-OS "
            f"{snapshot.sw_version}). The maximums of a VM-Series firewall depend on its memory. Where the firewall states "
            "a maximum itself, that figure is used; the others are those Palo Alto Networks publishes for this memory size. "
            "Sessions are the maximum the firewall reports"
            + (
                ", which from PAN-OS 12.1.2 is lower for a VM of this size than in earlier releases."
                if entry.get("sessions_reduced_in_12_1_2")
                else "."
            )
        )
    elif own and not listed:
        basis.append(
            f"{model_name} is "
            + (
                "a VM-Series firewall"
                + (f" ({snapshot.vm_tier})" if snapshot.vm_tier else "")
                + ". Palo Alto Networks "
                "publishes no maximums for a VM of this size on this PAN-OS version"
                if snapshot.is_vm
                else "not in Palo Alto Networks' published table"
            )
            + ", so the maximums are those the firewall reports itself. A row it does not report has no maximum."
        )
    if not model_known:
        if snapshot.is_vm:
            notes.append(
                f"{model_name} is a VM-Series firewall, and its limits depend on its size"
                + (f" ({snapshot.vm_tier})" if snapshot.vm_tier else "")
                + (
                    ". Palo Alto Networks publishes no limits for this size or PAN-OS version"
                    if snapshot.vm_tier and snapshot.sw_version
                    else ""
                )
                + ", so only its sessions are measured, against the maximum the firewall reports."
            )
        else:
            notes.append(
                f"{model_name} is not in Palo Alto Networks' published table, so most limits are unknown."
            )

    # a VM's throughput is published by hypervisor and number of vCPUs
    perf = (
        limits.vm_performance(snapshot.vm_mode, snapshot.vm_vcpus)
        if snapshot.is_vm
        else None
    )
    findings: list[Finding] = []
    for spec in limits.metrics:
        key = spec["key"]
        if spec.get("vm_only") and not snapshot.is_vm:
            continue
        if snapshot.is_vm and key == "connections_per_second":
            continue
        published: Limit | None = limits.limit(lookup, key) if model_known else None
        limit_value = published.value if published else None
        finding = Finding(
            evidence=snapshot.evidence.get(key),
            limit_source=_limit_source(limits, spec, lookup, published),
            key=key,
            label=spec["label"],
            category=spec["category"],
            current=snapshot.counts.get(key),
            limit=limit_value,
            limit_raw=published.raw if published else None,
            unit=(published.unit if published else spec.get("unit")),
            overridden=bool(published and published.overridden),
        )
        if published and published.note:
            finding.notes.append(published.note)
        if (
            key == "max_sessions" and snapshot.session_maximum
        ):  # the firewall's own word beats the datasheet
            listed = entry.get("session_alternatives") or (
                [published.value] if published and published.value else []
            )
            # a VM's figure is the page's rounded one (64,000) where the firewall counts in binary (65,536)
            near = lambda a, b: abs(a - b) <= 0.05 * b  # noqa: E731
            differs = listed and not any(
                (
                    near(snapshot.session_maximum, x)
                    if sized
                    else x == snapshot.session_maximum
                )
                for x in listed
            )
            finding.limit, finding.limit_raw = (
                snapshot.session_maximum,
                snapshot.session_maximum,
            )
            finding.limit_source = (
                "Reported by the firewall itself (show session info: sessions supported)."
                + (
                    f" {'Palo Alto Networks' + chr(39) + ' table' if sized else 'The datasheet'} says {listed[0]:,}."
                    if differs
                    else ""
                )
            )
        name = PLATFORM_ROWS.get(key)
        if own and name and own.get(name):
            reported = own[name]
            if snapshot.is_vm or finding.limit is None:
                # a VM's size is only roughly published, and a model missing from the table has nothing: the firewall's
                # own figure is used
                differs = bool(finding.limit and finding.limit != reported)
                table = finding.limit
                finding.limit = finding.limit_raw = reported
                finding.limit_source = (
                    f"Reported by the firewall itself (platform.xml in the tech support file: {name})."
                    + (f" Palo Alto Networks' table says {table:,}." if differs else "")
                )
            elif finding.limit != reported and key != "virtual_wires":
                # the datasheet is what Palo Alto Networks supports: it stays, and the difference is shown. Virtual wires
                # are left out: the file counts the wires themselves, the datasheet those with their subinterfaces.
                finding.limit_source += f" The firewall itself reports {reported:,}."
        said = snapshot.reported_limits.get(key)
        if said and snapshot.is_vm and finding.limit is None:
            finding.limit = finding.limit_raw = said[0]
            finding.limit_source = f"Reported by the firewall itself ({said[1]})."
        if perf and key == "threat_prevention_throughput" and finding.limit is None:
            finding.limit = finding.limit_raw = perf["threat"]
            finding.unit = "Mbps"
            finding.limit_source = (
                f"Palo Alto Networks, {perf['source'].get('name', 'VM-Series Performance and Capacity')}: "
                f"{perf['hypervisor']}, {perf['vcpus']} vCPUs, Threat Prevention throughput. "
                "A published benchmark: what a VM reaches also depends on its host."
            )
        if snapshot.is_vm and finding.limit is None:
            continue  # a VM's row with no maximum from the firewall or from Palo Alto Networks is left out
        if model_known and finding.limit is None:
            finding.notes.append(
                "Palo Alto Networks publishes no figure for this at this VM size."
                if sized
                else "Palo Alto Networks publishes no figure for this on this model."
            )
        finding.percent = _percent(finding.current, finding.limit)

        if key in TIMED:
            for name in WINDOWS:
                # the TSF's readings every 10 minutes: exact, for the days the file covers
                found = (
                    _timeline_window(snapshot, key, finding.limit, WINDOWS[name])
                    if snapshot.timeline
                    else None
                )
                if (
                    key == "max_sessions"
                ):  # the session history the firewall keeps reaches further back
                    device = _history_window(snapshot.session_history, name)
                    if device is not None and (
                        found is None or not _covers(found, name)
                    ):
                        found = device
                if found is not None:
                    finding.windows[name] = found

        finding.basis_percent, finding.basis = finding.percent, "now"
        if window and key in TIMED:
            chosen = finding.windows.get(window)
            if chosen is not None:
                finding.basis_percent = (
                    chosen.average_pct if stat == "average" else chosen.peak_pct
                )
                finding.basis = f"{stat} over {WINDOW_LABELS[window]}"
                if not _covers(chosen, window):
                    finding.notes.append(
                        f"{'The tech support file' if chosen.source == 'log' else 'The firewall'} holds "
                        f"{_span_text(chosen.span_hours or 0)} of {WINDOW_LABELS[window]}: the {stat} is over that time."
                    )
            else:
                finding.notes.append(
                    f"This data holds no readings for {WINDOW_LABELS[window]}, so the current reading is used."
                )
        finding.status = status_of(finding.basis_percent, warning, critical)
        findings.append(finding)

    utilization = _headline(
        findings, snapshot, limits, window, stat, warning, critical,
        app_id_limit=perf["app_id"] if perf else None,
    )  # fmt: skip
    return Analysis(
        utilization=utilization,
        snapshot=snapshot,
        findings=findings,
        warning=warning,
        critical=critical,
        window=window,
        stat=stat,
        model_known=model_known,
        datasheet=limits.datasheet(lookup) if model_known else {},
        notes=notes,
        limits_source=limits.source_of(lookup),
        basis=basis,
    )


def stored_form(analysis: Analysis) -> dict:
    """What is saved for a run. `results` keeps the shape older capacity files had, so the Results page reads it."""
    s = analysis.snapshot
    return {
        "device": {
            "host": s.host, "hostname": s.hostname, "serial": s.serial, "model": s.model, "sw_version": s.sw_version,
            "uptime": s.uptime, "vm_tier": s.vm_tier, "source": s.source, "file": s.file, "panorama": s.panorama,
            "taken_at": s.taken_at.isoformat(timespec="seconds") if s.taken_at else None,
        },  # fmt: skip
        "basis": analysis.basis_label(),
        "utilization": [
            {"key": u.key, "title": u.title, "unit": u.unit, "limit": u.limit, "now": u.now, "average": u.average,
             "p95": u.p95, "peak": u.peak, "status": u.status, "period": u.period,
             "advice": u.advice, "frames": u.frames, "chart": u.chart, "whole": u.whole, "parts": u.parts}
            for u in analysis.utilization
        ],  # fmt: skip
        "thresholds": {"warning": analysis.warning, "critical": analysis.critical},
        "verdict": analysis.verdict,
        "counts": analysis.counts,
        "notes": analysis.notes,
        "results": [
            {"name": f.key, "percent": int(round(f.basis_percent)), "current": f.current, "capacity": f.limit}
            for f in analysis.findings
            if f.basis_percent is not None
        ],
        "findings": [
            {"key": f.key, "label": f.label, "category": f.category, "current": f.current, "limit": f.limit,
             "percent": f.percent, "basis_percent": f.basis_percent, "status": f.status, "notes": f.notes,
             "limit_source": f.limit_source,
             "evidence": ({"source": f.evidence.source, "how": f.evidence.how, "detail": f.evidence.detail} if f.evidence else None)}
            for f in analysis.findings
        ],
    }  # fmt: skip
