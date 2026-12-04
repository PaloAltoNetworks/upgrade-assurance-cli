import datetime

from upgrade_assurance_cli.cli import capacity_analyze as ca
from upgrade_assurance_cli.cli import capacity_chart as chart
from upgrade_assurance_cli.cli import capacity_report as report
from upgrade_assurance_cli.cli.capacity_collect import DeviceSnapshot, MgmtReading
from upgrade_assurance_cli.cli.limits import Limits

START = datetime.datetime(2026, 11, 14, 8, 0, 0)


def points(values, peaks=None):
    return [
        (
            START + datetime.timedelta(minutes=3 * i),
            v,
            None if peaks is None else peaks[i],
        )
        for i, v in enumerate(values)
    ]


def test_a_chart_needs_at_least_two_readings():
    assert chart.line_chart([]) == ""
    assert chart.line_chart(points([5.0])) == ""


def test_the_chart_marks_the_average_the_peak_and_the_levels_in_range():
    svg = chart.line_chart(
        points([10, 20, 60, 30], peaks=[12, 25, 80, 35]),
        average=30,
        warning=70,
        critical=90,
        label="Management plane CPU",
    )
    assert svg.startswith("<svg") and svg.endswith("</svg>")
    assert "average 30%" in svg and "peak 80%" in svg
    assert (
        "warning 70%" in svg and "critical" not in svg
    )  # 90% is above the top of the scale
    assert 'aria-label="Management plane CPU"' in svg


def test_a_label_cannot_add_markup_to_the_chart():
    svg = chart.line_chart(points([1, 2, 3]), label='"><script>alert(1)</script>')
    assert "<script" not in svg


def test_a_long_series_is_thinned_but_keeps_its_highest_value():
    many = points([10.0] * 1000)
    many[500] = (many[500][0], 10.0, 97.0)
    thin = chart.downsample(many, 180)
    assert len(thin) <= 180 and max(p[2] or p[1] for p in thin) == 97.0


def _snapshot(count=600):
    snap = DeviceSnapshot(source="tsf", model="PA-5220", taken_at=START)
    snap.mp_timeline = [
        MgmtReading(START + datetime.timedelta(minutes=3 * i), 20.0, 55.0)
        for i in range(count)
    ]
    snap.mp_now = snap.mp_timeline[-1]
    return snap


def test_the_report_shows_each_figure_with_its_chart_and_every_time_frame():
    html = report.utilization_tiles(ca.analyze(_snapshot(), Limits()))
    assert "CPU and memory" in html and "Management plane CPU" in html
    assert (
        "<svg" in html and "Latest" in html and "Last hour" in html and "3 days" in html
    )
    assert "peak 20%" in html  # the average of a period, with its peak
    assert (
        "covers 29.9 h" in html
    )  # a file of 30 hours: the 3 days say how much they hold
    assert "7 days" not in html and "30 days" not in html


def test_a_figure_with_one_reading_says_so_instead_of_drawing_a_chart():
    snap = DeviceSnapshot(source="tsf", model="PA-5220", taken_at=START)
    snap.mp_timeline = [MgmtReading(START, 20.0, 55.0)]
    snap.mp_now = snap.mp_timeline[0]
    html = report.utilization_tiles(ca.analyze(snap, Limits()))
    assert "holds no readings over time" in html and "<svg" not in html


def test_a_figure_kept_in_whole_percentages_says_under_1_instead_of_zero():
    quiet = {
        "minute": {"average": [0] * 60, "maximum": [3] * 60},
        "hour": {"average": [0] * 24, "maximum": [9] * 24},
    }
    snap = DeviceSnapshot(source="tsf", model="PA-5220", taken_at=START)
    snap.cpu_history = quiet
    snap.dp_cpu_now = 0.1
    analysis = ca.analyze(snap, Limits())
    u = next(x for x in analysis.utilization if x.key == "dp_cpu")
    assert u.whole and "average &lt;1%" in u.chart
    html = report.utilization_tiles(analysis)
    assert "<b>&lt;1%</b>" in html and "0.0%" not in html and "peak 3.0%" in html
    # the management plane keeps decimals: no "<1%" for it
    snap.mp_timeline = [MgmtReading(START, 0.4, 55.0)]
    mp = next(x for x in ca.analyze(snap, Limits()).utilization if x.key == "mp_cpu")
    assert not mp.whole


def test_a_chart_marks_every_day_with_its_date():
    import re

    svg = chart.line_chart(
        [(START + datetime.timedelta(hours=h), 10.0, 12.0) for h in range(0, 60)]
    )
    dates = re.findall(r">(\d\d \w{3})</text>", svg)
    assert dates == ["14 Nov", "15 Nov", "16 Nov"]  # 60 hours from 14 Nov 08:00
    assert (
        svg.count('stroke-dasharray="1 3"') == 2
    )  # a line at each of the two midnights


def test_a_chart_shorter_than_a_day_gives_its_first_and_last_time():
    svg = chart.line_chart(points([10, 20, 30]))
    assert "14 Nov 08:00" in svg and "14 Nov 08:06" in svg


def test_every_chart_names_what_each_color_is():
    svg = chart.line_chart(
        points([10, 20, 30, 25], [15, 25, 40, 30]), average=21.0, label="CPU"
    )
    for name in ("Reading", "Peak", "Average", "Highest peak"):
        assert f">{name}</text>" in svg
    assert chart.LINE in svg and chart.BAND in svg and chart.AVERAGE in svg
    plain = chart.line_chart(
        points([10, 20, 30, 25]), label="CPU"
    )  # no peaks and no average to name
    assert ">Reading</text>" in plain and ">Highest peak</text>" in plain
    assert ">Peak</text>" not in plain and ">Average</text>" not in plain
    several = chart.lines_chart(
        [("Buffer", points([1, 2, 3])), ("Descriptor", points([1, 1, 2]))],
        label="Memory",
    )
    assert ">Buffer</text>" in several and ">Highest peak</text>" in several


def test_a_figure_that_went_over_its_limit_gets_a_taller_scale_and_clear_level_labels():
    import re

    svg = chart.line_chart(
        points([10, 120, 363, 50]), warning=70, critical=90, label="Throughput"
    )
    assert (
        "400%" in svg and "peak 363%" in svg
    )  # the scale reaches the peak instead of cutting it off
    ys = {
        w: float(re.search(rf'y="([\d.]+)"[^>]*fill="[^"]+">{w} ', svg).group(1))
        for w in ("warning", "critical")
    }
    assert (
        abs(ys["warning"] - ys["critical"]) >= 10
    )  # the two labels do not sit on top of each other
    assert "100%" in chart.line_chart(
        points([10, 20, 30]), label="CPU"
    ) and "400%" not in chart.line_chart(points([10, 20, 30]), label="CPU")


def test_a_flat_line_near_zero_writes_the_peak_and_the_average_as_one_label():
    import datetime

    start = datetime.datetime(2026, 11, 30, 20, 0)
    points = [
        (start + datetime.timedelta(minutes=10 * i), 0.0001, 0.0001) for i in range(60)
    ]
    svg = chart.line_chart(
        points, average=0.00003, warning=70, critical=90, amounts=(10000, "Mbps")
    )
    assert svg.count("average ") == 1 and svg.count(">peak ") + svg.count("peak ") >= 1
    assert "· average" in svg  # one label, not two on top of each other
