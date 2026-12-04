import datetime

from upgrade_assurance_cli.cli import capacity_analyze as ca
from upgrade_assurance_cli.cli import capacity_report as cr
from upgrade_assurance_cli.cli.capacity_collect import DeviceSnapshot
from upgrade_assurance_cli.cli.limits import Limits

NOW = datetime.datetime(2026, 11, 16, 9, 30)


def analysis(hostname="fw-one", model="PA-460", source="tsf", **counts):
    snap = DeviceSnapshot(
        source=source,
        host="10.0.0.1",
        hostname=hostname,
        serial="0123",
        model=model,
        sw_version="11.1.4",
        taken_at=NOW,
        file="t.tgz" if source == "tsf" else None,
    )
    snap.counts.update(counts)
    return ca.analyze(snap, Limits())


def test_the_report_is_laid_out_like_the_reference_one():
    page = cr.render_report([analysis(security_rules=100)], generated=NOW)
    for text in (
        "Capacity Analysis Report",
        "Generated on: 11/16/2026",
        "<b>Hostname:</b> fw-one",
        "<b>Firewall Model:</b> PA-460",
        "<b>Serial Number:</b> 0123",
        "<b>IP Address:</b> 10.0.0.1",
        "Within capacity limits",
        "Requires attention",
        "Maximum Capacity",
        "Customer Capacity",
        "Health Status",
    ):
        assert text in page
    for category in (
        "Performance",
        "Policies",
        "Objects",
        "Interfaces",
        "User ID and App ID",
        "Global Protect Client VPN",
    ):
        assert f"<h2>{category}</h2>" in page
    assert page.count("<table>") == 6 and "<script" not in page


def test_the_dot_follows_the_thresholds_and_the_report_says_where_the_data_came_from():
    limit = next(
        f for f in analysis().findings if f.key == "security_rules"
    ).limit  # what a PA-460 allows
    snap_near = analysis(security_rules=int(limit * 0.8))
    snap_over = analysis(security_rules=int(limit * 0.95))
    assert 'class="dot warning"' in cr.render_report([snap_near], generated=NOW)
    assert 'class="dot critical"' in cr.render_report([snap_over], generated=NOW)
    assert "Tech support file taken 11/16/2026 09:30 (t.tgz)" in cr.render_report(
        [snap_near], generated=NOW
    )
    assert "read live" not in cr.render_report([snap_near], generated=NOW).lower()


def test_several_firewalls_get_a_summary_and_a_page_each():
    page = cr.render_report([analysis("a"), analysis("b")], generated=NOW)
    assert page.count('<section class="page">') == 3 and "2 firewalls" not in page


def test_what_comes_from_a_device_is_escaped():
    page = cr.render_report(
        [analysis(hostname="<img src=x onerror=alert(1)>")], generated=NOW
    )
    assert "<img src=x" not in page and "&lt;img src=x" in page


def test_every_row_has_its_source_its_rule_and_its_proof_on_the_proof_page():
    from upgrade_assurance_cli.cli.capacity_collect import Evidence

    snap = DeviceSnapshot(
        source="tsf",
        host="10.0.0.1",
        hostname="fw",
        model="PA-460",
        file="t.tgz",
        taken_at=NOW,
    )
    snap.counts["security_rules"] = 5
    snap.evidence["security_rules"] = Evidence(
        "running-config.xml: devices/entry/vsys/entry/rulebase/security/rules/entry",
        "Every rule of every virtual system.",
        "vsys1: 5 <b>x</b>",
    )
    page = cr.render_report([ca.analyze(snap, Limits())], generated=NOW)
    assert "Where each number comes from" in page
    assert "devices/entry/vsys/entry/rulebase/security/rules/entry" in page
    assert (
        "Every rule of every virtual system." in page
        and "vsys1: 5 &lt;b&gt;x&lt;/b&gt;" in page
    )
    assert "Palo Alto Networks product comparison page: model PA-460" in page
    assert "the tech support file t.tgz" in page


def test_the_utilization_summary_is_at_the_top_of_the_page():
    a = analysis(threat_prevention_throughput=880.0, connections_per_second=300)
    a.snapshot.session_maximum = 64_000
    page = cr.render_report([ca.analyze(a.snapshot, Limits())], generated=NOW)
    assert page.index("<h2>Utilization</h2>") < page.index("<h2>Performance</h2>")
    for title in (
        "Throughput utilization",
        "Session utilization",
        "Connections per second utilization",
    ):
        assert title in page
    assert (
        "holds no readings over time for this figure" in page
    )  # no history: the latest reading only
    assert (
        '<table class="tile-table">' not in page
    )  # the figures are cards with charts, not tiles
