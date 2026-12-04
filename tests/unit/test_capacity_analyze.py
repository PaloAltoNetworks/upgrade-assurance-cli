import datetime

import pytest

from upgrade_assurance_cli.cli import capacity_analyze as ca
from upgrade_assurance_cli.cli.capacity_collect import DeviceSnapshot
from upgrade_assurance_cli.cli.limits import Limits

NOW = datetime.datetime(2026, 11, 14, 12, 0, 0)


def snapshot(model="PA-460", **counts):
    snap = DeviceSnapshot(
        source="live",
        host="10.0.0.1",
        hostname="fw",
        serial="S1",
        model=model,
        taken_at=NOW,
        session_maximum=400000,
    )
    snap.counts.update(counts)
    return snap


def finding(analysis, key):
    return next(f for f in analysis.findings if f.key == key)


# ---- statuses ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "percent, status",
    [
        (None, "unknown"),
        (0, "ok"),
        (69.99, "ok"),
        (70, "warning"),
        (89.9, "warning"),
        (90, "critical"),
        (99, "critical"),
        (100, "over"),
        (140, "over"),
    ],
)
def test_a_row_is_ok_then_warning_then_critical_then_over(percent, status):
    assert ca.status_of(percent, 70, 90) == status


def test_thresholds_can_be_changed_and_must_make_sense():
    assert ca.status_of(60, 50, 80) == "warning"
    for warning, critical in ((90, 70), (0, 90), (70, 101), (70, 70)):
        with pytest.raises(ValueError, match="threshold"):
            ca.analyze(snapshot(), Limits(), warning=warning, critical=critical)
    with pytest.raises(ValueError, match="time frame"):
        ca.analyze(snapshot(), Limits(), window="year")
    with pytest.raises(ValueError, match="statistic"):
        ca.analyze(snapshot(), Limits(), stat="median")


# ---- what is measured against what ------------------------------------------------------------------------------


def test_each_count_is_set_against_the_models_limit():
    analysis = ca.analyze(
        snapshot(
            security_rules=2000,
            nat_rules=2700,
            address_objects=14999,
            virtual_routers=5,
            decryption_rules=501,
        ),
        Limits(),
    )
    assert (
        finding(analysis, "security_rules").percent,
        finding(analysis, "security_rules").status,
    ) == (
        80.0,
        "warning",
    )  # of 2,500
    assert finding(analysis, "nat_rules").status == "critical"  # 90% of 3,000
    assert (
        finding(analysis, "address_objects").status == "critical"
        and finding(analysis, "virtual_routers").status == "over"
        and finding(analysis, "decryption_rules").status == "over"
    )
    assert (
        analysis.verdict == "critical"
        and analysis.counts["over"] == 2
        and analysis.model_known
    )


def test_a_row_that_was_not_measured_is_unknown_not_zero():
    analysis = ca.analyze(snapshot(security_rules=1), Limits())
    assert (
        finding(analysis, "gp_tunnels").status == "unknown"
        and finding(analysis, "gp_tunnels").percent is None
    )
    assert analysis.verdict == "healthy"  # unknown rows are not a problem in themselves


def test_the_firewalls_own_session_maximum_is_the_limit_and_a_disagreement_is_noted():
    snap = snapshot(max_sessions=199998)
    snap.model, snap.session_maximum = "PA-440", 199998  # the table says 198,976
    row = finding(ca.analyze(snap, Limits()), "max_sessions")
    assert row.limit == 199998 and row.percent == 100.0
    assert "The datasheet says 198,976" in row.limit_source


REFERENCE_ROWS = [
    ("Performance", ["Connections per second", "Max Sessions", "Throughput"]),
    ("Policies", ["Security Rules", "NAT Rules", "Decryption Rules", "App override Rules", "QoS Rules", "SDWAN Rules", "Policy based forwarding Rules"]),
    ("Objects", ["Address Objects", "Address Groups", "Members per address group", "Service Objects", "Service Groups", "Members per service group", "FQDN address objects"]),
    ("Interfaces", ["Virtual routers", "Virtual wires", "Security zones"]),
    ("User ID and App ID", ["Custom App ID signatures", "IP User mappings"]),
    ("Global Protect Client VPN", ["Max tunnels", "Max SSL tunnels"]),
]  # fmt: skip


def test_the_report_lists_the_rows_of_the_reference_report_in_its_order():
    analysis = ca.analyze(snapshot(), Limits())
    shown: dict[str, list[str]] = {}
    for f in analysis.findings:
        shown.setdefault(f.category, []).append(f.label)
    assert list(shown.items()) == REFERENCE_ROWS


def test_a_vm_and_a_model_missing_from_the_table_explain_themselves():
    vm = snapshot(model="PA-VM", max_sessions=100000, security_rules=4)
    vm.family, vm.vm_tier, vm.session_maximum = "vm", "T1-5.5GB", 200000
    analysis = ca.analyze(vm, Limits())
    assert (
        not analysis.model_known and finding(analysis, "max_sessions").percent == 50.0
    )  # the firewall's own maximum is still there
    assert "security_rules" not in {
        f.key for f in analysis.findings
    }  # a VM row with no figure is left out
    assert any("VM-Series" in n and "T1-5.5GB" in n for n in analysis.notes)
    other = snapshot(model="M-300")
    assert any(
        "not in Palo Alto Networks' published table" in n
        for n in ca.analyze(other, Limits()).notes
    )


def test_a_missing_published_figure_is_said_so():
    snap = snapshot(model="PA-560", address_group_members=12)
    snap.session_maximum = 199998
    limits = Limits()
    limits.corrections = {}  # as if nothing had been filled in
    row = finding(
        ca.analyze(snap, limits), "address_group_members"
    )  # the table has no figure for the PA-560
    assert row.status == "unknown" and any(
        "publishes no figure" in n for n in row.notes
    )


def test_a_figure_filled_in_by_decision_is_used_and_says_where_it_came_from():
    snap = snapshot(model="PA-440", decryption_rules=240)
    row = finding(ca.analyze(snap, Limits()), "decryption_rules")
    assert row.limit == 300 and row.status == "warning"  # 80% of 300
    assert "Not published by Palo Alto Networks for the PA-440" in row.limit_source
    assert "PA-445" in row.limit_source
    assert not any("publishes no figure" in n for n in row.notes)


# ---- time frames -------------------------------------------------------------------------------------------------


def with_history(snap):
    snap.session_history = {
        "hour": {"average": [10, 20] + [0] * 22, "maximum": [30, 60] + [0] * 22},
        "day": {
            "average": [5, 15, 25, 0, 0, 0, 0],
            "maximum": [10, 40, 80, 0, 0, 0, 0],
        },
        "week": {
            "average": [8, 4, 0, 0] + [99] * 9,
            "maximum": [20, 10, 0, 0] + [99] * 9,
        },  # the 9 oldest weeks are not in a month
    }
    return snap


def test_the_session_history_gives_day_week_and_month_from_the_firewall_itself():
    row = finding(
        ca.analyze(with_history(snapshot(max_sessions=4000)), Limits()), "max_sessions"
    )
    day, week, month = row.windows["day"], row.windows["week"], row.windows["month"]
    assert (day.average_pct, day.peak_pct, day.samples, day.source) == (
        30 / 24,
        60.0,
        24,
        "device",
    )
    assert (week.average_pct, week.peak_pct) == (45 / 7, 80.0)
    assert (month.average_pct, month.peak_pct, month.samples) == (
        3.0,
        20.0,
        4,
    )  # only the four newest weeks


def test_the_status_can_be_judged_on_a_peak_or_an_average_over_a_time_frame():
    snap = with_history(snapshot(max_sessions=4000))  # 1% now
    assert finding(ca.analyze(snap, Limits()), "max_sessions").status == "ok"
    peak = ca.analyze(snap, Limits(), window="week", stat="peak")
    assert (
        finding(peak, "max_sessions").status == "warning"
        and finding(peak, "max_sessions").basis_percent == 80.0
    )
    assert peak.basis_label() == "Busiest moment over the last 7 days"
    average = ca.analyze(snap, Limits(), window="week", stat="average")
    assert (
        finding(average, "max_sessions").status == "ok"
        and average.basis_label() == "Average over the last 7 days"
    )
    assert (
        finding(peak, "security_rules").basis == "now"
    )  # a count of rules has no time frame


def test_a_row_with_no_history_says_so_and_falls_back_to_the_current_reading():
    row = finding(
        ca.analyze(snapshot(connections_per_second=33500), Limits(), window="month"),
        "connections_per_second",
    )
    assert row.percent == 50.0 and row.basis_percent == 50.0 and row.basis == "now"
    assert any("holds no readings for the last 30 days" in n for n in row.notes)


def test_a_run_is_judged_on_its_own_data_alone():
    """The same firewall, read twice, gives the same result: nothing is carried over from one run to the next."""
    first = ca.analyze(snapshot(connections_per_second=33500), Limits(), window="week")
    second = ca.analyze(snapshot(connections_per_second=33500), Limits(), window="week")
    assert [(f.key, f.basis_percent, f.status) for f in first.findings] == [
        (f.key, f.basis_percent, f.status) for f in second.findings
    ]
    assert "history" not in ca.analyze.__code__.co_varnames


def test_connections_are_averaged_since_the_firewall_last_started():
    snap = snapshot(model="PA-440", connections_per_second=4)
    snap.session_maximum = 199998
    snap.sessions_since_boot, snap.uptime_s = 4_993_773, 1_226_981  # 14 days, 4:49:41
    cps = next(
        u
        for u in ca.analyze(snap, Limits()).utilization
        if u.key == "connections_per_second"
    )
    assert cps.average == pytest.approx(4.07, abs=0.01) and cps.peak is None
    assert cps.period.startswith("since the firewall last started, 14 days ago")
    throughput = next(
        u
        for u in ca.analyze(snap, Limits()).utilization
        if u.key == "threat_prevention_throughput"
    )
    assert throughput.period == ""  # a live firewall keeps no throughput history


def test_what_is_stored_for_a_run_keeps_the_shape_older_files_had():
    stored = ca.stored_form(ca.analyze(snapshot(security_rules=2000), Limits()))
    assert stored["device"]["serial"] == "S1" and stored["thresholds"] == {
        "warning": 70.0,
        "critical": 90.0,
    }
    row = next(r for r in stored["results"] if r["name"] == "security_rules")
    assert row == {
        "name": "security_rules",
        "percent": 80,
        "current": 2000,
        "capacity": 2500,
    }


# ---- the utilization summary at the top of the report -------------------------------------------------------------


def timeline_snapshot(hours=30):
    from upgrade_assurance_cli.cli.capacity_collect import Reading

    snap = snapshot(model="PA-5220")
    snap.source, snap.session_maximum = "tsf", 4_000_000
    start = NOW - datetime.timedelta(hours=hours)
    snap.timeline = [
        Reading(start + datetime.timedelta(minutes=10 * i), 40_000 + i, 88_000, 1500)
        for i in range(hours * 6 + 1)
    ]
    snap.timeline[10] = Reading(
        snap.timeline[10].t, 400_000, 4_400_000, 75_000
    )  # one busy moment, early on
    snap.counts.update(
        max_sessions=40_000,
        connections_per_second=1500,
        threat_prevention_throughput=88.0,
    )
    return snap


def test_the_summary_gives_now_average_and_peak_over_the_whole_tsf_timeline():
    a = ca.analyze(timeline_snapshot(), Limits())
    by = {u.key: u for u in a.utilization}
    assert [u.title for u in a.utilization] == [
        "Throughput utilization",
        "Session utilization",
        "Connections per second utilization",
    ]
    tp = by["threat_prevention_throughput"]
    assert tp.limit == 8800 and tp.now == 88.0 and tp.now_pct == 1.0
    assert (
        tp.peak == 4400
        and tp.peak_pct == 50.0
        and tp.peak_at == by["max_sessions"].peak_at
    )
    assert (
        "30 hours of the firewall's own readings" in tp.period
        and "181 readings" in tp.period
    )
    assert "App-ID firewall throughput (15.6 Gbps)" in tp.also
    assert by["max_sessions"].limit == 4_000_000 and by["max_sessions"].peak == 400_000
    assert by["connections_per_second"].peak_pct == 50.0  # 75,000 of 150,000


def test_a_time_frame_uses_the_timeline_and_says_when_the_file_covers_less():
    snap = timeline_snapshot(hours=30)
    day = ca.analyze(snap, Limits(), window="day", stat="peak")
    tp = next(u for u in day.utilization if u.key == "threat_prevention_throughput")
    assert tp.peak_pct == 1.0  # the busy moment was more than 24 hours before the end
    assert tp.period.startswith("the last 24 hours:")
    week = ca.analyze(snap, Limits(), window="week", stat="peak")
    row = finding(week, "connections_per_second")
    assert (
        row.basis_percent == 50.0 and row.status == "ok"
    )  # the busy moment, judged: below 70%
    assert any("holds 30 hours of the last 7 days" in n for n in row.notes)
    tile = next(u for u in week.utilization if u.key == "connections_per_second")
    assert "of which the source covers 30 hours" in tile.period


def test_without_history_the_summary_says_only_the_current_reading_is_known():
    snap = snapshot(
        model="PA-5220", connections_per_second=1500, threat_prevention_throughput=880.0
    )
    snap.session_maximum = 4_000_000
    u = {x.key: x for x in ca.analyze(snap, Limits()).utilization}
    assert u["threat_prevention_throughput"].now_pct == 10.0
    assert (
        u["threat_prevention_throughput"].average is None
        and u["threat_prevention_throughput"].period == ""
    )


# ---- time frames: honest about what each source holds ---------------------------------------------------------


def holding(snap, **series):
    snap.session_history = series.get("sessions", {})
    snap.cpu_history = series.get("cpu", {})
    return snap


HISTORY = {
    "minute": {"average": [10] * 60, "maximum": [20] * 60},
    "hour": {"average": [30] * 24, "maximum": [60] * 24},
    "day": {"average": [40] * 7, "maximum": [70] * 7},
    "week": {"average": [50, 50, 50, 50, 50], "maximum": [90] * 5},
}


def test_every_time_frame_reads_the_series_of_the_history_that_matches_it():
    snap = holding(snapshot(model="PA-5220", max_sessions=100), sessions=HISTORY)
    snap.session_maximum = 100
    expect = {"hour": 10, "day": 30, "week": 40, "month": 50, "all": 50}
    for window, average in expect.items():
        row = finding(ca.analyze(snap, Limits(), window=window), "max_sessions")
        assert row.windows[window].average_pct == average, window


def test_a_month_from_the_firewalls_history_is_four_weeks_and_says_so():
    snap = holding(snapshot(model="PA-5220", max_sessions=100), sessions=HISTORY)
    snap.session_maximum = 100
    found = finding(ca.analyze(snap, Limits(), window="month"), "max_sessions").windows[
        "month"
    ]
    assert found.span_hours == 4 * 168 and found.samples == 4
    assert "four weeks stand for the last 30 days" in ca._period(found, "month")


def test_a_history_that_is_shorter_than_the_time_frame_is_reported_as_such():
    short = dict(HISTORY, week={"average": [50, 50], "maximum": [90, 90]})
    snap = holding(snapshot(model="PA-5220", max_sessions=100), sessions=short)
    snap.session_maximum = 100
    a = ca.analyze(snap, Limits(), window="month", stat="peak")
    row = finding(a, "max_sessions")
    assert any("holds 14 days of the last 30 days" in n for n in row.notes)


def test_all_the_data_a_tsf_holds_is_a_time_frame_of_its_own():
    a = ca.analyze(timeline_snapshot(), Limits(), window="all", stat="peak")
    row = finding(a, "connections_per_second")
    assert row.windows["all"].samples == 181 and row.basis_percent == 50.0
    assert a.basis_label() == "Busiest moment over all the data the source holds"


def test_a_tsf_gives_the_95th_percentile_next_to_the_peak():
    a = ca.analyze(timeline_snapshot(), Limits())
    tp = next(u for u in a.utilization if u.key == "max_sessions")
    assert tp.p95 is not None and tp.p95 < tp.peak  # one busy moment does not set it


def test_an_unknown_time_frame_is_refused():
    with pytest.raises(ValueError, match="hour, day, week, month or all"):
        ca.analyze(snapshot(), Limits(), window="year")


# ---- the load of the processors -------------------------------------------------------------------------------


def test_without_per_minute_readings_the_data_plane_uses_the_history_the_firewall_keeps():
    snap = holding(snapshot(model="PA-5220"), cpu=HISTORY)
    snap.dp_cpu_now = 12.0
    u = {x.key: x for x in ca.analyze(snap, Limits()).utilization}["dp_cpu"]
    assert u.now == 12.0 and u.limit == 100 and u.unit == "%"
    assert u.frames["hour"] == {"average": 10.0, "peak": 20.0, "hours": 1}
    assert u.frames["day"] == {"average": 30.0, "peak": 60.0, "hours": 24}
    assert (
        u.frames["3d"] is None
    )  # its days are whole days: none of them ends when the file was taken
    assert u.status == "ok" and u.chart.startswith("<svg")


def _dp_snapshot(cpu, cpu_max=None, buffer=4.0, minutes=4320, end=NOW):
    from upgrade_assurance_cli.cli.capacity_collect import DpReading

    snap = snapshot(model="PA-5220")
    snap.dp_timeline = [
        DpReading(
            end - datetime.timedelta(minutes=minutes - 1 - i),
            cpu(i),
            (cpu_max or cpu)(i),
            buffer,
            buffer,
        )
        for i in range(minutes)
    ]
    return snap


def test_a_peak_does_not_set_the_status_but_a_high_average_or_latest_reading_does():
    quiet = _dp_snapshot(lambda i: 5.0, cpu_max=lambda i: 99.0 if i == 4000 else 6.0)
    u = {x.key: x for x in ca.analyze(quiet, Limits()).utilization}["dp_cpu"]
    assert u.frames["3d"]["peak"] == 99.0 and u.status == "ok"
    busy_now = _dp_snapshot(lambda i: 75.0 if i == 4319 else 5.0)
    assert {x.key: x for x in ca.analyze(busy_now, Limits()).utilization}[
        "dp_cpu"
    ].status == "warning"
    busy_hour = _dp_snapshot(lambda i: 95.0 if i >= 4260 else 5.0)  # the last hour
    u = {x.key: x for x in ca.analyze(busy_hour, Limits()).utilization}["dp_cpu"]
    assert u.frames["hour"]["average"] == 95.0 and u.status == "critical"


def test_the_data_plane_figures_cover_the_last_hour_24_hours_and_3_days_of_its_minutes():
    snap = _dp_snapshot(
        lambda i: 2.0 if i < 2880 else 10.0, buffer=6.0
    )  # the last day is busier
    by = {x.key: x for x in ca.analyze(snap, Limits()).utilization}
    cpu, buffer = by["dp_cpu"], by["dp_buffer"]
    assert (
        cpu.frames["hour"]["average"] == 10.0 and cpu.frames["day"]["average"] == 10.0
    )
    assert 4.0 < cpu.frames["3d"]["average"] < 5.0 and cpu.frames["3d"]["hours"] == 72
    assert (
        buffer.frames["3d"] == {"average": 6.0, "peak": 6.0, "hours": 72}
        and buffer.now == 6.0
    )
    assert "data plane monitor log" in cpu.period and "about every minute" in cpu.period


def test_the_management_plane_figures_cover_the_time_frames_the_file_holds():
    snap = _mp_snapshot(
        lambda i: 20.0,
        memory=50.0,
        count=600,
        peak=lambda i: 80.0 if i == 450 else 25.0,
    )  # 30 hours
    u = {x.key: x for x in ca.analyze(snap, Limits()).utilization}["mp_cpu"]
    assert u.frames["hour"] is not None and u.frames["day"] is not None
    assert u.frames["day"] == {
        "average": 20.0,
        "peak": 80.0,
        "hours": 24,
    }  # the mean of the averages, the highest maximum
    assert u.frames["hour"]["peak"] == 25.0  # the 80% reading is older than an hour
    assert (
        u.frames["3d"]["hours"] == 29.9
    )  # the file holds 30 hours: the 3 days say how much they cover
    assert u.status == "ok"  # a peak does not set the status
    assert (
        "management plane monitor" in u.period and "about every 3 minutes" in u.period
    )
    assert u.chart.startswith("<svg")


def test_all_four_figures_cover_the_same_period_the_two_logs_have_in_common():
    snap = _dp_snapshot(lambda i: 1.0, minutes=4320)  # the data plane log: 3 days
    from upgrade_assurance_cli.cli.capacity_collect import MgmtReading

    start = NOW - datetime.timedelta(hours=40)  # the management plane log: 40 hours
    snap.mp_timeline = [
        MgmtReading(start + datetime.timedelta(minutes=3 * i), 10.0, 50.0, 12.0)
        for i in range(800)
    ]
    snap.mp_now = snap.mp_timeline[-1]
    by = {x.key: x for x in ca.analyze(snap, Limits()).utilization}
    assert {by[k].frames["3d"]["hours"] for k in ("dp_cpu", "mp_cpu", "mp_memory")} == {
        40.0
    }
    assert ca.monitor_window(snap)[1] == NOW - datetime.timedelta(
        minutes=3
    )  # the end of the shorter log
    assert all("7d" not in by[k].frames for k in ca.RESOURCE_KEYS)


def _mp_snapshot(cpu, memory=50.0, minutes=3, count=200, peak=None):
    from upgrade_assurance_cli.cli.capacity_collect import MgmtReading

    snap = snapshot(model="PA-5220")
    start = NOW - datetime.timedelta(minutes=minutes * count)
    snap.mp_timeline = [
        MgmtReading(
            start + datetime.timedelta(minutes=minutes * i),
            cpu(i),
            memory,
            peak(i) if peak else None,
        )
        for i in range(count)
    ]
    snap.mp_now = snap.mp_timeline[-1]
    return snap


def test_a_high_management_plane_cpu_advises_asking_support():
    snap = _mp_snapshot(
        lambda i: 97.0 if i >= 560 else 10.0, count=600
    )  # the last two hours
    a = ca.analyze(snap, Limits())
    u = {x.key: x for x in a.utilization}["mp_cpu"]
    assert u.status == "critical" and "Support (TAC)" in u.advice
    assert not any(
        "TAC" in n for n in a.notes
    )  # said in the summary's "What to do" column, not under the page
    assert all(not x.advice for x in a.utilization if x.status == "ok")


def test_without_per_minute_readings_the_memory_figure_uses_the_history_of_each_resource():
    snap = snapshot(model="PA-5220")
    snap.memory_history = {
        "packet buffer": {
            "minute": {"average": [8] * 60, "maximum": [9] * 60},
            "hour": {"average": [8] * 24, "maximum": [40] * 24},
        },
        "packet descriptor": {
            "minute": {"average": [2] * 60, "maximum": [3] * 60},
            "hour": {"average": [2] * 24, "maximum": [5] * 24},
        },
    }
    u = {x.key: x for x in ca.analyze(snap, Limits()).utilization}["dp_buffer"]
    assert u.title == "Data plane memory" and [p["name"] for p in u.parts] == [
        "Packet buffer",
        "Packet descriptor",
    ]
    assert (
        u.parts[0]["frames"]["day"] == {"average": 8.0, "peak": 40.0, "hours": 24}
        and u.status == "ok"
    )
    snap.memory_history["packet descriptor"]["hour"]["average"] = [95] * 24
    u = {x.key: x for x in ca.analyze(snap, Limits()).utilization}["dp_buffer"]
    assert u.status == "critical" and u.advice  # judged on the fullest resource


def test_the_memory_figure_draws_one_line_for_each_resource_and_is_judged_on_the_fullest():
    from upgrade_assurance_cli.cli.capacity_collect import DpReading

    snap = snapshot(model="PA-5220")
    snap.dp_timeline = [
        DpReading(
            NOW - datetime.timedelta(minutes=600 - i),
            1.0,
            2.0,
            4.0,
            4.0,
            75.0 if i >= 540 else 10.0,
            80.0,
            None,
            None,
        )
        for i in range(600)
    ]
    u = {x.key: x for x in ca.analyze(snap, Limits()).utilization}["dp_buffer"]
    assert [p["name"] for p in u.parts] == [
        "Packet buffer",
        "Packet descriptor",
    ]  # no on-chip descriptors here
    assert u.parts[1]["frames"]["hour"]["average"] == 75.0 and u.status == "warning"
    assert (
        "Packet buffer" in u.chart
        and "Packet descriptor" in u.chart
        and u.chart.count("<polyline") == 2
    )
    assert "highest 75% (packet descriptor)" in u.chart


def test_a_busy_processor_makes_the_verdict_worse_even_when_every_row_is_fine():
    snap = snapshot(model="PA-5220")
    snap.dp_cpu_now = 95.0
    assert ca.analyze(snap, Limits()).verdict == "critical"


def sized_vm(version="12.1.10-h4", tier="T1-8GB", reported=65536, **counts):
    vm = snapshot(model="PA-VM", **counts)
    vm.family, vm.sw_version, vm.vm_tier, vm.session_maximum = (
        "vm",
        version,
        tier,
        reported,
    )
    return vm


def test_a_vm_is_judged_on_the_limits_of_its_size_and_its_sessions_on_what_it_reports():
    analysis = ca.analyze(
        sized_vm(max_sessions=60000, security_rules=1200, address_objects=100), Limits()
    )
    assert analysis.model_known
    rules = finding(analysis, "security_rules")
    assert rules.limit == 1500 and rules.status == "warning"  # 80% of Tier 1
    assert "Maximum Limits Based on Memory" in rules.limit_source
    sessions = finding(analysis, "max_sessions")
    assert sessions.limit == 65536 and sessions.limit_source.startswith(
        "Reported by the firewall"
    )
    assert (
        not sessions.notes and "table says" not in sessions.limit_source
    )  # 65,536 is the page's 64,000 in binary
    assert analysis.datasheet["pan_os"] == "12.1.2 to 12.1.x"
    assert analysis.limits_source["url"].endswith("maximum-limits-based-on-memory")
    assert any("Tier 1" in n and "12.1.2" in n for n in analysis.basis)
    assert not any(
        "Tier 1" in n for n in analysis.notes
    )  # explained under "Where each number comes from"
    assert "connections_per_second" not in {f.key for f in analysis.findings}


def test_a_vm_whose_reported_sessions_differ_from_the_page_says_so_and_uses_its_own():
    analysis = ca.analyze(sized_vm(reported=200000, max_sessions=1000), Limits())
    sessions = finding(analysis, "max_sessions")
    assert sessions.limit == 200000
    assert "Palo Alto Networks' table says 64,000" in sessions.limit_source


def test_a_vm_of_a_size_the_page_does_not_cover_keeps_only_its_sessions():
    analysis = ca.analyze(
        sized_vm("12.2.3", "T1-8GB", 300000, max_sessions=30000), Limits()
    )
    assert not analysis.model_known
    assert finding(analysis, "max_sessions").percent == 10.0
    assert "security_rules" not in {f.key for f in analysis.findings}


def test_a_vm_uses_the_limits_the_firewall_reports_and_says_where_they_differ_from_the_page():
    vm = sized_vm(security_rules=1200, virtual_wires=3, service_groups=10)
    vm.platform_limits = {"max-policy-rule": 2000, "max-vwire": 125, "max-vrouter": 3}
    analysis = ca.analyze(vm, Limits())
    rules = finding(analysis, "security_rules")
    assert rules.limit == 2000 and "platform.xml" in rules.limit_source
    assert "table says 1,500" in rules.limit_source
    wires = finding(analysis, "virtual_wires")
    assert wires.limit == 125 and "table says 12" in wires.limit_source
    routers = finding(analysis, "virtual_routers")
    assert (
        routers.limit == 3 and "table says" not in routers.limit_source
    )  # the page agrees
    groups = finding(
        analysis, "service_groups"
    )  # platform.xml does not list it: the page's figure
    assert (
        groups.limit == 500 and "Maximum Limits Based on Memory" in groups.limit_source
    )


def test_a_vm_of_a_size_the_page_lacks_still_gets_the_limits_it_reports():
    vm = sized_vm("12.2.3", "T1-8GB", 300000, security_rules=100)
    vm.platform_limits = {"max-policy-rule": 1500}
    analysis = ca.analyze(vm, Limits())
    assert analysis.model_known
    assert finding(analysis, "security_rules").limit == 1500
    assert "address_objects" not in {
        f.key for f in analysis.findings
    }  # not listed anywhere
    assert any("no maximums for a VM of this size" in n for n in analysis.basis)
    hardware = snapshot(model="PA-460", security_rules=10)
    hardware.platform_limits = {"max-policy-rule": 1}
    assert (
        finding(ca.analyze(hardware, Limits()), "security_rules").limit != 1
    )  # hardware keeps the datasheet


def test_a_model_missing_from_the_table_gets_the_limits_it_reports_and_a_listed_one_keeps_its_datasheet():
    unknown = snapshot(model="PA-9999", security_rules=10)
    unknown.platform_limits = {"max-policy-rule": 4000}
    analysis = ca.analyze(unknown, Limits())
    assert analysis.model_known and finding(analysis, "security_rules").limit == 4000
    assert any(
        "not in Palo Alto Networks' published table" in n
        and "the firewall reports itself" in n
        for n in analysis.basis
    )
    listed = snapshot(model="PA-460", security_rules=10)
    datasheet = finding(ca.analyze(listed, Limits()), "security_rules").limit
    listed.platform_limits = {"max-policy-rule": datasheet + 5, "max-vwire": 4}
    result = ca.analyze(listed, Limits())
    rules = finding(result, "security_rules")
    assert (
        rules.limit == datasheet and "The firewall itself reports" in rules.limit_source
    )
    assert (
        "firewall itself reports" not in finding(result, "virtual_wires").limit_source
    )


def test_a_vm_is_judged_on_the_throughput_published_for_its_vcpus_and_hypervisor():
    vm = sized_vm(max_sessions=10, threat_prevention_throughput=1800)
    vm.vm_mode, vm.vm_vcpus = "VMware ESXi", 2
    analysis = ca.analyze(vm, Limits())
    throughput = finding(analysis, "threat_prevention_throughput")
    assert throughput.limit == 1200 and throughput.unit == "Mbps"
    assert "Performance and Capacity on Private Clouds" in throughput.limit_source
    assert "depends on its host" in throughput.limit_source
    assert throughput.percent == 150.0 and throughput.status == "over"
    assert "connections_per_second" not in {
        f.key for f in analysis.findings
    }  # left out for a VM
    cloud = sized_vm(threat_prevention_throughput=1)
    cloud.vm_mode, cloud.vm_vcpus = "Amazon Web Services", 2
    assert "threat_prevention_throughput" not in {
        f.key for f in ca.analyze(cloud, Limits()).findings
    }  # no published figure for a public cloud: the row is left out


def test_security_zones_are_judged_on_the_firewalls_own_limit_and_the_published_one():
    hardware = ca.analyze(snapshot(model="PA-460", security_zones=12), Limits())
    zones = finding(hardware, "security_zones")
    assert zones.limit and zones.current == 12
    vm = sized_vm(security_zones=30)
    vm.platform_limits = {"max-zone": 40}
    assert finding(ca.analyze(vm, Limits()), "security_zones").limit == 40
    plain = ca.analyze(sized_vm(security_zones=30), Limits())
    assert finding(plain, "security_zones").limit == 40  # the page's Tier 1 figure


def test_a_vm_gets_the_network_table_rows_with_the_limits_the_firewall_states():
    vm = sized_vm(ipv4_routes=8, arp_entries=800)
    vm.reported_limits = {
        "ipv4_routes": (
            5000,
            "show routing summary: All IPv4 Routes (total): 8 (limit 5000)",
        ),
        "arp_entries": (1000, "show arp all: maximum of entries supported : 1000"),
    }
    analysis = ca.analyze(vm, Limits())
    arp = finding(analysis, "arp_entries")
    assert (
        arp.limit == 1000
        and arp.status == "warning"
        and arp.category == "Routing and Layer 2"
    )
    assert arp.limit_source.startswith("Reported by the firewall itself (show arp all")
    assert finding(analysis, "ipv4_routes").limit == 5000
    assert "mac_entries" not in {
        f.key for f in analysis.findings
    }  # the file did not state it


def test_hardware_keeps_the_reference_rows_and_does_not_get_the_vm_network_rows():
    analysis = ca.analyze(snapshot(), Limits())
    assert not {"ipv4_routes", "ipv6_routes", "arp_entries", "mac_entries"} & {
        f.key for f in analysis.findings
    }
    table = Limits()
    assert not {"ipv4_routes", "arp_entries"} & {
        l.metric for l in table.limits_for("PA-440")
    }


def headline(analysis):
    keys = ("threat_prevention_throughput", "max_sessions", "connections_per_second")
    return {u.key: u for u in analysis.utilization if u.key in keys}


def test_sessions_throughput_and_connections_per_second_have_a_chart_in_amounts():
    snap = timeline_snapshot(hours=80)  # more than 3 days of readings every 10 minutes
    cards = headline(ca.analyze(snap, Limits()))
    assert list(cards) == [
        "threat_prevention_throughput",
        "max_sessions",
        "connections_per_second",
    ]
    sessions = cards["max_sessions"]
    assert sessions.chart and sessions.amounts[1] == "sessions"
    assert (
        sessions.frames["3d"]["hours"] == 72
        and sessions.frames["hour"]
        and sessions.frames["day"]
    )
    assert (
        sessions.frames["day"]["average_amount"] > 0
    )  # the amounts, not only the percent
    assert "sessions" in sessions.chart and "Highest peak" in sessions.chart
    assert any("For 95% of the readings it was under" in n for n in sessions.facts)
    assert any(n.startswith("Highest reading:") for n in sessions.facts)
    # the busy moment was early on, more than 3 days before the end: it is not in the 3-day figures
    assert sessions.frames["3d"]["peak"] < 5
    assert (
        "Mbps" in cards["threat_prevention_throughput"].chart
        or "Gbps" in cards["threat_prevention_throughput"].chart
    )
    short = headline(ca.analyze(timeline_snapshot(hours=30), Limits()))["max_sessions"]
    assert short.frames["3d"]["hours"] < 72  # it says how much the file holds


def test_a_file_without_readings_over_time_has_cards_without_charts():
    cards = headline(ca.analyze(snapshot(model="PA-5220", max_sessions=10), Limits()))
    assert cards["max_sessions"].chart == "" and cards["max_sessions"].frames == {}
    assert cards["max_sessions"].amounts is not None  # the limit is still stated


def test_connections_per_second_is_left_out_for_a_vm():
    vm = timeline_snapshot(hours=30)
    vm.family, vm.model, vm.sw_version, vm.vm_tier = "vm", "PA-VM", "12.2.3", "T1-8GB"
    analysis = ca.analyze(vm, Limits())
    assert "connections_per_second" not in headline(analysis)
    assert "connections_per_second" not in {f.key for f in analysis.findings}


def test_the_report_shows_the_traffic_figures_as_cards_in_amounts():
    from upgrade_assurance_cli.cli.capacity_report import render_report

    page = render_report([ca.analyze(timeline_snapshot(hours=80), Limits())])
    heading = page.index("<h2>Utilization</h2>")
    assert (
        heading < page.index("<h2>CPU and memory</h2>")
        if "<h2>CPU and memory</h2>" in page
        else True
    )
    assert (
        '<table class="tile-table">' not in page
        and page.count(">Highest peak</text>") >= 3
    )
    assert "Highest reading:" in page and "For 95% of the readings it was under" in page
    assert (
        "of 4,000,000 sessions" in page or "of 4,000,000" in page
    )  # the limit is stated beside the card


def test_how_a_vms_maximums_were_chosen_is_on_the_proof_page_and_not_in_the_report_notes():
    from upgrade_assurance_cli.cli.capacity_report import proof_page, render_report

    vm = sized_vm(security_rules=10)
    vm.platform_limits = {"max-policy-rule": 1500}
    analysis = ca.analyze(vm, Limits())
    proof = proof_page(analysis)
    assert (
        "8 GB of memory" in proof
        and "The maximums of a VM-Series firewall depend on its memory" in proof
    )
    notes = "".join(f"<li>{n}</li>" for n in analysis.notes)
    assert "memory" not in notes and "platform.xml" not in notes
    page = render_report([analysis])
    assert page.index("Where each number comes from") < page.index(
        "The maximums of a VM-Series firewall"
    )


def test_a_vms_tunnel_rows_use_the_firewalls_figure_and_the_clientless_figure_from_tier_two():
    vm = sized_vm(gp_tunnels=100, gp_ssl_tunnels=10)
    vm.platform_limits = {"max-ssl-tunnel": 500}
    tier_one = ca.analyze(vm, Limits())
    assert finding(tier_one, "gp_tunnels").limit == 500
    assert "gp_ssl_tunnels" not in {
        f.key for f in tier_one.findings
    }  # published from Tier 2 only
    bigger = sized_vm("12.1.1", "T2-16GB", 1100000, gp_ssl_tunnels=10)
    assert finding(ca.analyze(bigger, Limits()), "gp_ssl_tunnels").limit == 1200
    hardware = ca.analyze(snapshot(model="PA-460", gp_ssl_tunnels=1), Limits())
    assert "gp_ssl_tunnels" in {
        f.key for f in hardware.findings
    }  # hardware keeps every row


def test_the_summary_says_what_to_do_about_each_firewall():
    from upgrade_assurance_cli.cli.capacity_report import next_step, summary_page

    quiet = ca.analyze(snapshot(model="PA-5220", security_rules=1), Limits())
    assert next_step(quiet) == "Nothing to do."
    full = ca.analyze(
        snapshot(model="PA-460", security_rules=10**6), Limits()
    )  # a row over its limit
    text = next_step(full)
    assert text.startswith("See the yellow and red items on this report.")
    assert "TAC" not in text and "before you go ahead with the PAN-OS upgrade" in text
    busy = ca.analyze(
        _mp_snapshot(lambda i: 97.0 if i >= 560 else 10.0, count=600), Limits()
    )
    text = next_step(busy)
    assert (
        "high CPU or memory figure may need a Palo Alto Networks Support (TAC) case"
        in text
    )
    assert "before you go ahead with the PAN-OS upgrade" in text
    page = summary_page([quiet, busy], NOW)
    assert "<th>What to do</th>" in page and page.count('<td class="next">') == 2
    assert "Nothing to do." in page and "TAC" in page
    assert (
        "does not say why" not in page
    )  # the old note under each firewall's page is gone


def _panorama(minutes=3, count=400, cpu=20.0, memory=40.0):
    from upgrade_assurance_cli.cli.capacity_collect import MgmtReading

    snap = DeviceSnapshot(source="tsf", file="pano.tgz", taken_at=NOW)
    snap.panorama, snap.model, snap.hostname = True, "M-300", "pano-1"
    start = NOW - datetime.timedelta(minutes=minutes * count)
    snap.mp_timeline = [
        MgmtReading(
            start + datetime.timedelta(minutes=minutes * i), cpu, memory, cpu + 10
        )
        for i in range(count)
    ]
    snap.mp_now = snap.mp_timeline[-1]
    return snap


def test_a_panorama_is_measured_on_its_management_plane_only():
    analysis = ca.analyze(_panorama(), Limits())
    assert analysis.findings == []  # no model limits, no rows
    assert [u.key for u in analysis.utilization] == ["mp_cpu", "mp_memory"]
    assert analysis.verdict == "healthy"
    assert (
        analysis.utilization[0].frames["hour"] is not None
    )  # the readings of the last hour


def test_a_busy_panorama_is_flagged_like_a_firewall():
    analysis = ca.analyze(_panorama(cpu=95.0, memory=95.0), Limits())
    assert analysis.verdict == "critical"
    assert all(u.advice for u in analysis.utilization)


def test_the_report_of_a_panorama_has_no_table_and_says_where_the_figures_come_from():
    from upgrade_assurance_cli.cli import capacity_report as report

    page = report.render_report([ca.analyze(_panorama(), Limits())], generated=NOW)
    assert "Panorama Model" in page and "management plane of your Panorama" in page
    assert "mp-monitor.log" in page and "Customer Capacity" not in page
    assert "compares the current utilization" not in page
