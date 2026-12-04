"""Small line charts (SVG) of load figures over time, for the capacity report and the web page.

`line_chart` draws one figure: its readings as a line, the peak of each stretch as a lighter line, the average as a
dashed line and the highest point marked, with a key above that names each of them. `lines_chart` draws several figures that share the same 100% (the data
plane's memory resources), a line and a legend entry each. Both mark every day with a line at midnight and its date,
and show the warning and critical levels when they are in range. They need no scripts or fonts, so they look the same
in the report, in a browser and when printed.
"""

import datetime
import html
import math

Point = tuple[
    datetime.datetime, float, float | None
]  # (time, value, highest value in that stretch)

SCALES = (
    10.0,
    20.0,
    40.0,
    60.0,
    80.0,
    100.0,
    200.0,
    400.0,
    1000.0,
)  # the top of the scale: its middle tick is a round number. Above 100% is for a figure that went over its limit
WIDTH, HEIGHT = 640, 190
LEFT, RIGHT, TOP, BOTTOM = 38, 12, 14, 28
LINE, BAND, AVERAGE, WARN, CRIT, TEXT, GRID = (
    "#2f6fdb",
    "#a9c4f0",
    "#6b7280",
    "#d99a00",
    "#cc3b3b",
    "#6b7280",
    "#9ca3af",
)
PALETTE = (
    "#2f6fdb",
    "#e8790c",
    "#8b5cf6",
)  # one color for each line of a chart with several
LEGEND = 18  # room above the lines for the names of the lines


def downsample(points: list[Point], limit: int = 180) -> list[Point]:
    """At most `limit` points: each stretch of neighboring readings becomes its average, keeping its highest value."""
    if len(points) <= limit:
        return points
    size = len(points) / limit
    out = []
    for i in range(limit):
        part = points[int(i * size) : int((i + 1) * size)]
        if not part:
            continue
        highest = max(p[2] if p[2] is not None else p[1] for p in part)
        out.append(
            (part[len(part) // 2][0], sum(p[1] for p in part) / len(part), highest)
        )
    return out


def amount(value: float, unit: str, bare: bool = False) -> str:
    """A figure in its unit, short enough for a chart: 183 Mbps, 2.6 Gbps, 1.2M sessions, 38 cps. `bare` leaves the unit
    off a count (1.2M), for the ticks of an axis whose title already says what it counts; speeds keep theirs.
    """
    if unit == "Mbps":
        return (
            f"{value / 1000:.3g} Gbps"
            if value >= 1000
            else f"{value:.3g} Mbps" if value >= 1 else f"{value:.2g} Mbps"
        )
    if value >= 1_000_000:
        text = f"{value / 1_000_000:.3g}M"
    elif value >= 10_000:
        text = f"{value / 1000:.3g}K"
    else:
        text = f"{value:,.0f}"
    return text if bare else f"{text} {unit}".strip()


def _stamp(t: datetime.datetime) -> str:
    return t.strftime("%d %b %H:%M")


def _num(value: float) -> str:
    return f"{value:.0f}" if value >= 10 else f"{value:.1f}".rstrip("0").rstrip(".")


def _top(points: list[Point]) -> float:
    highest = max(p[2] if p[2] is not None else p[1] for p in points)
    return next((n for n in SCALES if highest <= n), max(highest, 1.0))


def _nice_top(points: list[Point], amounts: tuple[float, str]) -> float:
    """The top of the scale, in percent, for a chart read in amounts: a round amount (1, 2 or 5 times a power of ten) that
    holds the highest value, and at least a tenth of the limit, so the ticks read 0, 2.5 Gbps, 5 Gbps and not 4.8.
    """
    limit = amounts[0]
    highest = max(p[2] if p[2] is not None else p[1] for p in points) / 100 * limit
    wanted = max(highest, limit * 0.1)
    power = 10 ** math.floor(math.log10(wanted))
    top = next(m * power for m in (1, 2, 5, 10) if m * power >= wanted)
    return top / limit * 100


class _Frame:
    """The drawing area of a chart: where a time and a value go, and the parts every chart has."""

    def __init__(self, t0, t1, top, height, upper, amounts=None):
        self.t0, self.t1, self.top = t0, t1, top
        self.height, self.upper = height, upper
        self.amounts = amounts  # (the limit, its unit) when the scale is read in amounts as well as percent
        self.left = LEFT + 30 if amounts else LEFT
        self.span = (t1 - t0).total_seconds() or 1.0
        self.inner_w = WIDTH - self.left - RIGHT
        self.inner_h = height - upper - BOTTOM

    def say(self, percent: float, bare: bool = False) -> str:
        """A value of the scale: its amount (and the percent) when the chart is read in amounts, else the percent."""
        if not self.amounts:
            return f"{_num(percent)}%"
        text = amount(percent / 100 * self.amounts[0], self.amounts[1], bare)
        return text if bare else f"{text} ({_num(percent)}%)"

    def x(self, t: datetime.datetime) -> float:
        return self.left + (t - self.t0).total_seconds() / self.span * self.inner_w

    def y(self, v: float) -> float:
        return self.upper + self.inner_h - min(v, self.top) / self.top * self.inner_h

    def path(self, values) -> str:
        return " ".join(f"{self.x(t):.1f},{self.y(v):.1f}" for t, v in values)

    def open(self, label: str) -> list[str]:
        return [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {self.height}" width="100%" role="img" '
            f'aria-label="{html.escape(label)}" style="max-width:{WIDTH}px;font-family:sans-serif;font-size:11px">'
        ]

    def scale(self, warning, critical) -> list[str]:
        """The 0%, middle and top lines with their values, and the warning and critical levels in range."""
        parts = []
        for tick in (0, self.top / 2, self.top):
            parts.append(
                f'<line x1="{self.left}" x2="{WIDTH - RIGHT}" y1="{self.y(tick):.1f}" y2="{self.y(tick):.1f}" '
                f'stroke="{GRID}" stroke-opacity="0.35"/><text x="{self.left - 6}" y="{self.y(tick) + 4:.1f}" '
                f'text-anchor="end" fill="{TEXT}">{self.say(tick, bare=True)}</text>'
            )
        for level, color, word in (
            (warning, WARN, "warning"),
            (critical, CRIT, "critical"),
        ):
            if level is not None and 0 < level <= self.top:
                # on a tall scale the two levels are close: the warning label goes under its line, not over it
                crowded = (
                    word == "warning"
                    and critical is not None
                    and 0 < critical <= self.top
                    and abs(self.y(level) - self.y(critical)) < 13
                )
                label_y = self.y(level) + (11 if crowded else -3)
                parts.append(
                    f'<line x1="{self.left}" x2="{WIDTH - RIGHT}" y1="{self.y(level):.1f}" y2="{self.y(level):.1f}" '
                    f'stroke="{color}" stroke-dasharray="2 4"/><text x="{self.left + 4}" y="{label_y:.1f}" '
                    f'fill="{color}">{word} {self.say(level)}</text>'
                )
        return parts

    def days(self) -> list[str]:
        """A faint line at every midnight, and each day's date under its part of the chart. A chart shorter than a
        day, or crossing no midnight, gives its first and last time instead."""
        midnights = []
        day = datetime.datetime.combine(
            self.t0.date() + datetime.timedelta(days=1), datetime.time()
        )
        while day < self.t1:
            midnights.append(day)
            day += datetime.timedelta(days=1)
        bottom = self.upper + self.inner_h
        if not midnights:
            return [
                f'<text x="{self.left}" y="{self.height - 8}" fill="{TEXT}">{html.escape(_stamp(self.t0))}</text>'
                f'<text x="{WIDTH - RIGHT}" y="{self.height - 8}" text-anchor="end" fill="{TEXT}">'
                f"{html.escape(_stamp(self.t1))}</text>"
            ]
        parts = [
            f'<line x1="{self.x(m):.1f}" x2="{self.x(m):.1f}" y1="{self.upper}" y2="{bottom}" stroke="{GRID}" '
            f'stroke-opacity="0.45" stroke-dasharray="1 3"/>'
            for m in midnights
        ]
        edges = [self.t0, *midnights, self.t1]
        for start, end in zip(edges, edges[1:]):
            left, right = self.x(start), self.x(end)
            if right - left >= 34:  # room for its date
                parts.append(
                    f'<text x="{(left + right) / 2:.1f}" y="{self.height - 8}" text-anchor="middle" fill="{TEXT}">'
                    f"{start.strftime('%d %b')}</text>"
                )
        return parts

    def peak(self, t, value, text, color, levels=(), half: float = 60) -> str:
        px = min(max(self.x(t), self.left + half), WIDTH - RIGHT - half)
        label_y = max(self.y(value) - 7, self.upper + 8)
        if any(
            level is not None
            and 0 < level <= self.top
            and abs(self.y(level) - 3 - label_y) < 13
            for level in levels
        ):
            px = max(
                px, self.left + 150
            )  # clear of the warning or critical label at the left
        return (
            f'<circle cx="{self.x(t):.1f}" cy="{self.y(value):.1f}" r="3.5" fill="{color}"/>'
            f'<text x="{px:.1f}" y="{label_y:.1f}" text-anchor="middle" '
            f'fill="{TEXT}">{text}</text>'
        )


def _key(items: list[tuple[str, str, str]], x: float = LEFT) -> str:
    """The names of what a chart draws, in a row above it: (how it is drawn, its color, its name). A line is a short
    bar, the average a short dashed bar and the highest point a dot, as they are in the chart.
    """
    parts = []
    for kind, color, name in items:
        if kind == "dot":
            parts.append(
                f'<circle cx="{x + 6}" cy="{TOP - 3}" r="3.5" fill="{color}"/>'
            )
        elif kind == "dash":
            parts.append(
                f'<line x1="{x}" x2="{x + 12}" y1="{TOP - 3}" y2="{TOP - 3}" stroke="{color}" stroke-width="1.5" '
                f'stroke-dasharray="3 2"/>'
            )
        else:
            parts.append(
                f'<rect x="{x}" y="{TOP - 4}" width="12" height="3" fill="{color}"/>'
            )
        parts.append(
            f'<text x="{x + 16}" y="{TOP}" fill="{TEXT}">{html.escape(name)}</text>'
        )
        x += 30 + 6.2 * len(name)
    return "".join(parts)


def line_chart(
    points: list[Point],
    *,
    average: float | None = None,
    warning: float | None = None,
    critical: float | None = None,
    label: str = "",
    approximate: bool = False,
    amounts: tuple[float, str] | None = None,
) -> str:
    """One figure as an SVG string, or an empty string when there are fewer than two readings to draw. `approximate`
    is for figures kept in whole percentages: anything under 1% is labelled "<1%" instead of a false precision.
    `amounts` is (the limit, its unit) for a figure that is drawn as a share of a limit: the scale, the levels, the
    average and the peak are then also given in amounts (183 Mbps), not only in percent.
    """

    def say(value: float) -> str:
        return "&lt;1" if approximate and value < 1 else _num(value)

    points = downsample(sorted(points, key=lambda p: p[0]))
    if len(points) < 2:
        return ""
    f = _Frame(
        points[0][0],
        points[-1][0],
        _nice_top(points, amounts) if amounts else _top(points),
        HEIGHT + LEGEND,
        TOP + LEGEND,
        amounts,
    )
    peaks = [(p[0], p[2]) for p in points if p[2] is not None]
    parts = f.open(label) + f.scale(warning, critical) + f.days()
    parts.append(
        _key(
            [("line", LINE, "Reading")]
            + ([("line", BAND, "Peak")] if peaks else [])
            + ([("dash", AVERAGE, "Average")] if average is not None else [])
            + [("dot", LINE, "Highest peak")],
            f.left,
        )
    )
    if peaks:
        parts.append(
            f'<polyline points="{f.path(peaks)}" fill="none" stroke="{BAND}" stroke-width="1.2"/>'
        )
    parts.append(
        f'<polyline points="{f.path([(p[0], p[1]) for p in points])}" fill="none" stroke="{LINE}" '
        f'stroke-width="1.8" stroke-linejoin="round"/>'
    )
    top_point = max(points, key=lambda p: p[2] if p[2] is not None else p[1])
    peak = top_point[2] if top_point[2] is not None else top_point[1]
    peak_text = f"peak {f.say(peak) if amounts else say(peak) + '%'}"
    average_text = ""
    merged = False
    if average is not None:
        average_text = f"average {f.say(average) if amounts else say(average) + '%'}"
        below = f.y(average) + 13
        label_y = below if below < f.upper + f.inner_h - 2 else f.y(average) - 4
        peak_y = max(f.y(peak) - 7, f.upper + 8)
        # a flat line near zero puts the two labels on top of each other: they are then written as one
        merged = abs(label_y - peak_y) < 14
        parts.append(
            f'<line x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{f.y(average):.1f}" y2="{f.y(average):.1f}" '
            f'stroke="{AVERAGE}" stroke-dasharray="5 4"/>'
            + (
                ""
                if merged
                else f'<text x="{WIDTH - RIGHT - 2}" y="{label_y:.1f}" text-anchor="end" fill="{AVERAGE}">{average_text}</text>'
            )
        )
    parts.append(
        f.peak(
            top_point[0],
            peak,
            f"{peak_text} · {average_text}" if merged else peak_text,
            LINE,
            (warning, critical),
            half=150 if merged else 60,
        )
    )
    parts.append("</svg>")
    return "".join(parts)


def lines_chart(
    named: list[tuple[str, list[Point]]],
    *,
    warning: float | None = None,
    critical: float | None = None,
    label: str = "",
    approximate: bool = False,
) -> str:
    """Several figures on one chart, for resources measured against the same 100%: each (name, readings) drawn as a
    line named in a legend, with the highest value drawn marked. Empty when no line has two readings to draw.
    """

    def say(value: float) -> str:
        return "&lt;1" if approximate and value < 1 else _num(value)

    lines = [
        (name, downsample(sorted(points, key=lambda p: p[0])))
        for name, points in named
        if len(points) >= 2
    ]
    if not lines:
        return ""
    every = [p for _, points in lines for p in points]
    f = _Frame(
        min(p[0] for p in every),
        max(p[0] for p in every),
        _top(every),
        HEIGHT + LEGEND,
        TOP + LEGEND,
    )
    parts = f.open(label) + f.scale(warning, critical) + f.days()
    legend_x = LEFT
    for n, (name, points) in enumerate(lines):
        color = PALETTE[n % len(PALETTE)]
        parts.append(
            f'<polyline points="{f.path([(t, v) for t, v, _ in points])}" fill="none" stroke="{color}" '
            f'stroke-width="1.8" stroke-linejoin="round"/>'
        )
        parts.append(
            f'<rect x="{legend_x}" y="{TOP - 4}" width="12" height="3" fill="{color}"/>'
            f'<text x="{legend_x + 16}" y="{TOP}" fill="{TEXT}">{html.escape(name)}</text>'
        )
        legend_x += 30 + 6.2 * len(name)
    parts.append(
        f'<circle cx="{legend_x + 6}" cy="{TOP - 3}" r="3.5" fill="{TEXT}"/>'
        f'<text x="{legend_x + 16}" y="{TOP}" fill="{TEXT}">Highest peak</text>'
    )
    name, point = max(
        ((name, p) for name, points in lines for p in points),
        key=lambda item: item[1][1],
    )  # the highest value drawn, so the mark is always on a line
    parts.append(
        f.peak(
            point[0],
            point[1],
            f"highest {say(point[1])}% ({html.escape(name.lower())})",
            TEXT,
            (warning, critical),
        )
    )
    parts.append("</svg>")
    return "".join(parts)
