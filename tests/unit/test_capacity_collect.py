import datetime
import io
import pathlib
import tarfile
import xml.etree.ElementTree as ET

import pytest

from upgrade_assurance_cli.cli import capacity_collect as cc

COMMANDS = """\
> show system info

hostname: fw-one
ip-address: 10.0.0.1
family: 440
model: PA-440
serial: 0212FAKE
sw-version: 11.1.4
uptime: 3 days, 1:02:03
vm-cap-tier: T1-5.5GB
time: Sat Nov 14 01:05:48 2026

> show session info

target-dp:                                       *.dp0
Number of sessions supported:                    199998
Number of allocated sessions:                    1,541
Packet rate:                                     120/s
Throughput:                                      4500 kbps
New connection establish rate:                   18 cps

> show global-protect-gateway statistics

GlobalProtect Gateway: gw1:
	Current Users: 7

Total Current Users: 7
Total Previous Users: 9

> show vpn flow

total tunnels configured:                                     4
filter - type IPSec, state any

total IPSec tunnel configured:                                4
total IPSec tunnel shown:                                     4

> show user ip-user-mapping all option count

Total entries: 42

> show running resource-monitor

Resource utilization (%) during last 60 minutes:
session (average):
  1 1 2
session (maximum):
  3 9 4
packet buffer (average):
  0
"""


def config(rules=0, with_shared=True):
    entries = "".join(f"<entry name='r{i}'/>" for i in range(rules))
    shared = (
        """<shared><address><entry name='sa'><fqdn>x.example</fqdn></entry></address>
           <application><entry name='shared-app'/></application>
           <content-preview><application><entry name='builtin'/></application></content-preview></shared>"""
        if with_shared
        else ""
    )
    return f"""<config><devices><entry name='localhost.localdomain'>
      <network><virtual-router><entry name='default'/><entry name='vr1'/></virtual-router><virtual-wire><entry name='w1'/><entry name='w2'/></virtual-wire></network>
      <vsys><entry name='vsys1'>
        <rulebase><security><rules>{entries}</rules></security><nat><rules><entry name='n'/></rules></nat>
          <default-security-rules><rules><entry name='intrazone'/></rules></default-security-rules></rulebase>
        <zone><entry name='a'/><entry name='b'/></zone>
        <address><entry name='ip'><ip-netmask>1.1.1.1</ip-netmask></entry><entry name='dns'><fqdn>y.example</fqdn></entry></address>
        <address-group><entry name='g1'><static><member>ip</member><member>dns</member></static></entry>
          <entry name='dyn'><dynamic><filter>'x'</filter></dynamic></entry></address-group>
        <service><entry name='s1'/></service>
        <service-group><entry name='sg'><members><member>s1</member><member>s2</member><member>s3</member></members></entry></service-group>
        <application><entry name='custom'/></application>
      </entry></vsys></entry></devices>{shared}</config>"""


def make_tsf(path, commands=COMMANDS, running=None, merged=None):
    with tarfile.open(path, "w:gz") as tar:
        for name, text in (
            ("./tmp/cli/techsupport_fw-one_20261114.txt", commands),
            (cc.RUNNING_CONFIG, running),
            (cc.MERGED_CONFIG, merged),
        ):
            if text is None:
                continue
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return path


# ---- reading command output ---------------------------------------------------------------------------------------


def test_one_commands_output_is_cut_out_of_the_file():
    assert "hostname: fw-one" in cc.section(COMMANDS, "show system info")
    assert "Number of sessions" not in cc.section(
        COMMANDS, "show system info"
    )  # stops at the next command
    assert cc.section(COMMANDS, "show no-such-thing") == ""
    assert cc.key_values(cc.section(COMMANDS, "show system info"))["model"] == "PA-440"


def test_session_info_gives_what_the_firewall_supports_and_is_doing():
    info = cc.parse_session_info(cc.section(COMMANDS, "show session info"))
    assert info == {
        "maximum": 199998,
        "active": 1541,
        "cps": 18,
        "kbps": 4500,
        "pps": 120,
        "created": None,
    }
    assert cc.session_peak(cc.section(COMMANDS, "show running resource-monitor")) == 9.0
    assert cc.parse_system_time("Sat Nov 14 01:05:48 2026") == datetime.datetime(
        2026, 11, 14, 1, 5, 48
    )
    assert cc.parse_system_time("nonsense") is None


# ---- counting a configuration -------------------------------------------------------------------------------------


def test_the_configuration_is_counted_row_by_row():
    counts, _ = cc.survey_configuration(ET.fromstring(config(rules=4)), "the file")
    assert (
        counts["security_rules"] == 4
        and counts["nat_rules"] == 1
        and counts["decryption_rules"] == 0
    )  # the default rule the configuration lists is not one of them
    assert (
        counts["address_objects"] == 3 and counts["fqdn_objects"] == 2
    )  # the two of the vsys and the shared one
    assert (
        counts["address_groups"] == 2 and counts["address_group_members"] == 2
    )  # the dynamic group has no members to count
    assert (
        counts["service_objects"] == 1
        and counts["service_groups"] == 1
        and counts["service_group_members"] == 3
    )
    assert (
        counts["security_zones"] == 2
        and counts["virtual_routers"] == 2  # default is a virtual router too
        and counts["virtual_wires"] == 2
    )
    assert (
        counts["custom_app_ids"] == 2
    )  # the vsys one and the shared one, not the page's built-in 'content-preview' apps
    assert (
        cc.survey_configuration(ET.fromstring(config(rules=0)), "the file")[0][
            "security_rules"
        ]
        == 0
    )


# ---- a tech support file ------------------------------------------------------------------------------------------


def test_a_tsf_gives_the_device_its_usage_and_its_sessions(tmp_path):
    snap = cc.collect_tsf(
        make_tsf(
            tmp_path / "tech_support_10.0.0.1_0212FAKE_1794600000.tgz",
            running=config(rules=5),
        )
    )
    assert (snap.source, snap.host, snap.hostname, snap.serial, snap.model) == (
        "tsf",
        "10.0.0.1",
        "fw-one",
        "0212FAKE",
        "PA-440",
    )
    assert (snap.sw_version, snap.vm_tier, snap.session_maximum, snap.is_vm) == (
        "11.1.4",
        "T1-5.5GB",
        199998,
        False,
    )
    # the time of the export in the file's name wins over the firewall's clock (which said 2026-11-14 01:05:48)
    assert snap.taken_at == datetime.datetime.fromtimestamp(
        1794600000
    )  # from the device's own clock
    assert (
        snap.counts["security_rules"] == 5
        and snap.counts["max_sessions"] == 1541
        and snap.counts["connections_per_second"] == 18
    )
    assert snap.counts["app_id_throughput"] == 4.5  # Mbps, as the limits are
    assert snap.counts["gp_tunnels"] == 11 and snap.counts["gp_ssl_tunnels"] == 7
    assert "vsys1: 5" in snap.evidence["security_rules"].detail
    assert "Number of allocated sessions:" in snap.evidence["max_sessions"].detail
    assert "Total entries: 42" in snap.evidence["ip_user_mappings"].detail
    assert "4 IPSec tunnels configured" in snap.evidence["gp_tunnels"].detail
    assert snap.counts["ip_user_mappings"] == 42
    assert snap.peaks == {"max_sessions": 9.0}
    assert (
        snap.file == "tech_support_10.0.0.1_0212FAKE_1794600000.tgz"
        and snap.notes == []
    )


def test_a_file_without_commands_or_configuration_says_what_is_missing(tmp_path):
    no_commands = cc.collect_tsf(
        make_tsf(tmp_path / "a_1794600000.tgz", commands="", running=config(rules=2))
    )
    assert (
        no_commands.counts["security_rules"] == 2
        and "max_sessions" not in no_commands.counts
    )
    assert any("no command output" in n for n in no_commands.notes)
    assert no_commands.taken_at == datetime.datetime.fromtimestamp(
        1794600000
    )  # then from the file's name
    no_config = cc.collect_tsf(make_tsf(tmp_path / "b.tgz"))
    assert (
        any("no configuration" in n for n in no_config.notes)
        and no_config.counts["max_sessions"] == 1541
    )


def test_a_file_that_is_not_a_tsf_is_refused_with_a_reason(tmp_path):
    (tmp_path / "x.tgz").write_text("not an archive")
    with pytest.raises(cc.CollectError, match="not a readable tech support file"):
        cc.collect_tsf(tmp_path / "x.tgz")
    with tarfile.open(tmp_path / "empty.tgz", "w:gz"):
        pass
    with pytest.raises(cc.CollectError, match="does not look like a tech support file"):
        cc.collect_tsf(tmp_path / "empty.tgz")
    with pytest.raises(cc.CollectError, match="configuration could not be read"):
        cc.collect_tsf(make_tsf(tmp_path / "bad.tgz", running="<config><unclosed>"))


# ---- a live firewall ---------------------------------------------------------------------------------------------


class Xapi:
    def __init__(self, element):
        self.element = element

    def export(self, category):
        assert category == "configuration"
        return self.element


class Device:
    def __init__(self, merged=None, local=None, merged_error=None):
        self.merged, self.merged_error, self.xapi = (
            merged,
            merged_error,
            Xapi(ET.fromstring(local or config(rules=3))),
        )

    def op(self, xml, cmd_xml=False):
        if "<statistics/>" in xml:
            return ET.fromstring(
                "<response><result><Gateway><name>gw1</name><CurrentUsers>7</CurrentUsers></Gateway>"
                "<TotalCurrentUsers>7</TotalCurrentUsers></result></response>"
            )
        if "<vpn>" in xml:
            return ET.fromstring(
                "<response><result><num_ipsec>4</num_ipsec><num_sslvpn>1</num_sslvpn></result></response>"
            )
        if self.merged_error:
            raise self.merged_error
        return ET.fromstring(f"<response><result>{self.merged}</result></response>")


class Proxy:
    def __init__(self, device, info=None):
        self._fw = device
        self.answers = {
            "show system info": {
                "system": (
                    info
                    if info is not None
                    else {
                        "hostname": "live-fw",
                        "serial": "L1",
                        "model": "PA-3420",
                        "family": "3400",
                        "sw-version": "11.2.1",
                        "uptime": "1 day",
                        "ip-address": "10.9.9.9",
                    }
                )
            },
            "show session info": {
                "num-max": "2200000",
                "num-active": "5,000",
                "cps": "30",
                "kbps": "2000000",
                "pps": "9",
            },
        }

    def op_parser(self, command):
        if command not in self.answers:
            raise RuntimeError("not answered")
        return self.answers[command]


# ---- rules as the firewall enforces them, and the history it keeps -----------------------------------------------


def policy(*names):
    blocks = "".join(
        f'"{n}; index: {i}" {{\n        from any;\n        action allow;\n}}\n\n'
        for i, n in enumerate(names, 1)
    )
    return "\n> show running security-policy \n\n" + blocks + "dynamic url: no\n\n"


def test_default_rules_are_not_counted_with_or_without_a_vsys_prefix():
    text = '"intrazone-default; index: 1" {\n}\n"A; index: 2" {\n}\n"vsys1+interzone-default; index: 3" {\n}\n"vsys1+intrazone-default; index: 4" {\n}\n'
    assert cc.rules_in_force(text) == {"A"}


def test_a_panorama_managed_firewall_is_counted_from_its_merged_configuration(
    tmp_path,
):
    # the running configuration holds 2 local rules; the merged one, with what Panorama pushed, holds 25
    local = config(rules=0).replace(
        "<security><rules></rules></security>",
        "<security><rules><entry name='local-a'/><entry name='local-disabled'><disabled>yes</disabled></entry></rules></security>",
    )
    local = local.replace(  # a firewall that Panorama manages
        "<network>",
        "<deviceconfig><system><panorama><local-panorama><panorama-server>10.1.1.1</panorama-server></local-panorama></panorama></system></deviceconfig><network>",
    )
    commands = COMMANDS + policy(
        "local-a", "pushed-1", "pushed-2", "pushed-3", "intrazone-default"
    )
    snap = cc.collect_tsf(
        make_tsf(
            tmp_path / "t.tgz",
            commands=commands,
            running=local,
            merged=config(rules=25),
        )
    )
    assert snap.counts["security_rules"] == 25  # every rule of the merged configuration
    assert (
        snap.counts["address_objects"] == 3
    )  # objects come from the merged configuration, the shared one too
    assert "merged-running-config.xml" in snap.evidence["security_rules"].source
    assert any("Panorama pushed" in n for n in snap.notes)


def test_a_firewall_with_no_merged_configuration_counts_its_own_rules(tmp_path):
    commands = COMMANDS + policy("r0", "r1", "r2")
    snap = cc.collect_tsf(
        make_tsf(tmp_path / "t.tgz", commands=commands, running=config(rules=3))
    )
    assert snap.counts["security_rules"] == 3 and snap.notes == []
    assert "running-config.xml" in snap.evidence["security_rules"].source


HISTORY_TEXT = """\
> show running resource-monitor

Resource monitoring sampling data (per minute):
Resource utilization (%) during last 60 minutes:
session (average):
  1   2   3
session (maximum):
  4   5   6
packet buffer (average):
  9

Resource monitoring sampling data (per hour):
Resource utilization (%) during last 24 hours:
session (average):
  0   0   1
  2   2
session (maximum):
  3   7   1
  0   0

Resource monitoring sampling data (per week):
Resource utilization (%) during last 13 weeks:
session (average):
  5   0   0
session (maximum):
  9   0   0
"""


def test_the_session_history_is_read_from_a_tsf():
    from_text = cc.session_history_from_text(
        cc.section(HISTORY_TEXT, "show running resource-monitor")
    )
    assert from_text["minute"] == {"average": [1, 2, 3], "maximum": [4, 5, 6]}
    assert from_text["hour"] == {
        "average": [0, 0, 1, 2, 2],
        "maximum": [3, 7, 1, 0, 0],
    }  # a series can wrap onto two lines
    assert from_text["week"]["maximum"] == [9, 0, 0] and "day" not in from_text


def test_a_tsf_keeps_the_history_and_the_peak(tmp_path):
    commands = COMMANDS.split("> show running resource-monitor")[0] + HISTORY_TEXT
    snap = cc.collect_tsf(
        make_tsf(tmp_path / "t.tgz", commands=commands, running=config())
    )
    assert snap.session_history["hour"]["maximum"] == [
        3,
        7,
        1,
        0,
        0,
    ] and snap.session_history["week"]["average"] == [5, 0, 0]


def test_a_panorama_managed_firewall_is_recognised_from_its_configuration():
    managed = ET.fromstring(
        "<config><devices><entry><deviceconfig><system><panorama><local-panorama><panorama-server>10.1.1.1</panorama-server></local-panorama></panorama></system></deviceconfig></entry></devices></config>"
    )
    empty = ET.fromstring(
        "<config><devices><entry><deviceconfig><system><panorama><local-panorama><panorama-server/></local-panorama></panorama></system></deviceconfig></entry></devices></config>"
    )
    assert cc.is_panorama_managed(managed) and not cc.is_panorama_managed(empty)


class SmartDevice(Device):
    """A firewall that answers each command the live read asks."""

    def __init__(self, policies=None, users="5", **kw):
        super().__init__(**kw)
        self.policies, self.users = policies or {}, users

    def op(self, xml, cmd_xml=False):
        if "<merged/>" in xml:
            if self.merged_error:
                raise self.merged_error
            return ET.fromstring(f"<response><result>{self.merged}</result></response>")
        if "ip-user-mapping" in xml:
            return ET.fromstring(
                f"<response><result><count>{self.users}</count></result></response>"
            )
        name = xml.split("<running><")[1].split("-policy/>")[0]
        blocks = "".join(
            f'"{n}; index: {i}" {{\n}}\n'
            for i, n in enumerate(self.policies.get(name, []), 1)
        )
        return ET.fromstring(
            f"<response><result><member>{blocks}</member></result></response>"
        )


def test_tunnels_are_the_ipsec_ones_plus_the_users_of_gateways_that_use_tunnels():
    stats = "GlobalProtect Gateway: ext:\n\tCurrent Users: 30\n\nGlobalProtect Gateway: internal:\n\tCurrent Users: 2766\n\nTotal Current Users: 2796\n"
    assert cc.gp_users_from_text(stats) == {"ext": 30, "internal": 2766}
    assert cc.gp_users_from_text("Invalid syntax.") is None
    assert cc.ipsec_from_text("total IPSec tunnel configured:   16\n") == 16
    gateways = cc.gp_gateway_settings(
        ET.fromstring(
            "<config><devices><entry><vsys><entry><global-protect><global-protect-gateway>"
            "<entry name='ext'><tunnel-mode>yes</tunnel-mode></entry>"
            "<entry name='internal'><tunnel-mode>no</tunnel-mode></entry>"
            "<entry name='ipsec'><tunnel-mode>yes</tunnel-mode><ipsec><enable>yes</enable></ipsec></entry>"
            "</global-protect-gateway></global-protect></entry></vsys></entry></devices></config>"
        )
    )
    assert gateways == {
        "ext": (True, False),
        "internal": (False, False),
        "ipsec": (True, True),
    }
    counts, evidence = cc.tunnel_usage(
        {"ext": 30, "internal": 2766, "ipsec": 5}, gateways, 16, "the file"
    )
    # 16 IPSec tunnels + 30 SSL users + 5 IPSec users; the internal gateway's users have no tunnel
    assert counts == {"gp_ssl_tunnels": 30, "gp_tunnels": 51}
    assert "tunnel mode is off" in evidence["gp_tunnels"].detail
    assert cc.tunnel_usage(None, {}, None, "x") == ({}, {})


# ---- the data plane's own record over time (dp-monitor.log in a TSF) -----------------------------------------------

MONITOR = """\
2026-11-15 12:34:00.082 -0800  --- panio
pan_comm message statistics
:target-dp:                                       s1.dp0
:Number of sessions supported:                    4194302
:Number of allocated sessions:                    77425
:Throughput:                                      71042 kbps
:New connection establish rate:                   1792 cps
2026-11-15 12:35:00.000 -0800  --- cpu
:Throughput:                                      1 kbps
2026-11-15 12:44:01.000 -0800  --- panio
:Number of allocated sessions:                    70000
:Throughput:                                      60000 kbps
:New connection establish rate:                   1500 cps
2026-11-15 12:54:01.000 -0800  --- panio
:a block without the session figures
"""


def test_the_monitor_log_gives_a_reading_every_ten_minutes():
    samples = cc.monitor_samples(MONITOR)
    assert [(s["sessions"], s["kbps"], s["cps"]) for s in samples] == [
        ("77425", "71042", "1792"),
        ("70000", "60000", "1500"),
    ]  # the cpu block and the empty panio block are not readings
    timeline = cc.build_timeline(samples)
    assert [(r.t.minute, r.sessions, r.kbps, r.cps) for r in timeline] == [
        (34, 77425, 71042, 1792),
        (44, 70000, 60000, 1500),
    ]


def test_several_data_planes_are_added_together_and_a_slot_missing_one_is_dropped():
    t = datetime.datetime(2026, 11, 15, 12, 0, 5)
    samples = [
        {"t": t, "dp": "dp0", "sessions": "10", "kbps": "100", "cps": "1"},
        {"t": t + datetime.timedelta(seconds=40), "dp": "dp1", "sessions": "20", "kbps": "200", "cps": "2"},
        {"t": t + datetime.timedelta(minutes=10), "dp": "dp0", "sessions": "5", "kbps": "50", "cps": "1"},
    ]  # fmt: skip
    timeline = cc.build_timeline(samples)
    assert [(r.sessions, r.kbps, r.cps) for r in timeline] == [(30, 300, 3)]


def test_a_tsf_carries_its_timeline_from_the_data_plane_monitor_logs(tmp_path):
    path = tmp_path / "t.tgz"
    with tarfile.open(path, "w:gz") as tar:
        for name, text in (
            ("./tmp/cli/techsupport_fw-one_20261114.txt", COMMANDS),
            ("./var/log/pan/dp-monitor.log.1", MONITOR),
            (
                "./var/log/pan/mp-monitor.log",
                MONITOR,
            ),  # the management plane's log is not this
        ):
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    snap = cc.collect_tsf(path)
    assert len(snap.timeline) == 2 and snap.timeline[-1].kbps == 60000
    assert (
        "dp-monitor.log (1 files)" in snap.timeline_source
        and "2 readings" in snap.timeline_source
    )
    assert snap.evidence["threat_prevention_throughput"].detail.startswith(
        "Throughput:"
    )


# ---- CPU and memory, from the firewall's own monitors ------------------------------------------------------------

CPU_TEXT = """> show running resource-monitor 

Resource monitoring sampling data (per second):

CPU load sampling by group:
flow_lookup                    :     0%

CPU load (%) during last 60 seconds:
core   0   1   2   3
       *   10  20  30
       *   10  20  30

Resource monitoring sampling data (per minute):

CPU load (%) during last 60 minutes:
core    0       1       2       3   
     avg max avg max avg max avg max
       *   *   10  20  20  40  30  60
       *   *   0   0   0   0   0   0

Resource monitoring sampling data (per hour):

CPU load (%) during last 24 hours:
core    0       1       2       3   
     avg max avg max avg max avg max
       *   *   10  50  20  70  30  90
       *   *   *   *   *   *   *   *
"""


def test_the_cpu_history_of_the_firewall_is_read_from_its_resource_monitor_text():
    history, now = cc.cpu_from_text(CPU_TEXT)
    assert now == 20.0  # the cores in use (1 to 3), over the last minute
    assert history["minute"]["average"] == [20, 0] and history["minute"]["maximum"] == [
        60,
        0,
    ]
    assert history["hour"]["average"] == [20] and history["hour"]["maximum"] == [
        90
    ]  # a step without data ends it


@pytest.mark.parametrize(
    "path, label",
    [
        ("./opt/var/s3/dp1/log/pan/dp-monitor.log.2", "s3dp1"),
        ("./opt/var.dp0/log/pan/dp-monitor.log", "dp0"),
        ("./var/log/pan/dp-monitor.log", ""),
        ("./opt/dpfs/var/log/pan/dp-monitor.log", ""),
    ],
)
def test_a_data_plane_is_named_by_its_slot_so_two_slots_are_never_taken_for_one(
    path, label
):
    assert cc.dataplane_label(path) == label


def test_two_slots_data_planes_are_both_counted_in_the_timeline():
    def block(minute):
        return (
            f"2026-11-19 10:{minute}:00.000 +0000  --- panio\n"
            "target-dp: dp1\n"
            "Number of allocated sessions: 100\n"
            "Throughput: 1000 kbps\n"
            "New connection establish rate: 5 cps\n"
        )

    a = cc.monitor_samples(
        block("00"), cc.dataplane_label("./opt/var/s3/dp1/log/pan/dp-monitor.log")
    )
    b = cc.monitor_samples(
        block("00"), cc.dataplane_label("./opt/var/s5/dp1/log/pan/dp-monitor.log")
    )
    timeline = cc.build_timeline(a + b)
    assert (
        len(timeline) == 1 and timeline[0].sessions == 200 and timeline[0].kbps == 2000
    )


# ---- management plane: the monitor log's cpu and memory blocks ---------------------------------------------------


def _mp_block(at, avg, peak, total=16000000, available=6400000):
    return (
        f"{at}  --- cpu\nLast 180 seconds\nAvg (%)    Max (%)\n{avg:<10} {peak:<6}\nLoad Avg:\n1.0 1.0 1.0 1/100 1\n"
        "-----------------------------\n\n"
        f"{at.replace(':00.', ':03.')}  --- iostat\n2 second interval:\n-----------------------------\n\n"
        f"{at.replace(':00.', ':03.')}  --- memory\nLast 180 seconds\nType       Free (kB)     min (kB)      Total (kB)    MemAvailable (kB)\n"
        f"Mem        500000        500000        {total}      {available}          \nSwap       972           972           1020      \n"
        "-----------------------------\n\n"
    )


def test_each_sample_gives_the_average_and_highest_cpu_and_the_memory_in_use():
    log = _mp_block("2026-11-19 10:00:00.000 -0800", 7, 19) + _mp_block(
        "2026-11-19 10:03:00.000 -0800", 5, 9, available=4000000
    )
    first, second = cc.mp_samples(log)
    assert (first.cpu, first.cpu_max) == (
        7.0,
        19.0,
    ) and first.memory == 60.0  # (16000000 - 6400000) / 16000000
    assert (second.cpu, second.cpu_max, second.memory) == (5.0, 9.0, 75.0)


def test_a_block_that_does_not_read_is_skipped_not_counted_as_zero():
    broken = "2026-11-19 10:00:00.000 -0800  --- cpu\nLast 180 seconds\nAvg (%)    Max (%)\nn/a\n"
    good = _mp_block("2026-11-19 10:03:00.000 -0800", 5, 9)
    assert [r.cpu for r in cc.mp_samples(broken + good)] == [5.0]


def test_the_rotated_logs_of_a_tsf_are_read_together_oldest_first():
    import io
    import tarfile as tf

    buffer = io.BytesIO()
    logs = {
        "./var/log/pan/mp-monitor.log": _mp_block(
            "2026-11-19 10:03:00.000 -0800", 5, 9
        ),
        "./var/log/pan/mp-monitor.log.1": _mp_block(
            "2026-11-19 10:00:00.000 -0800", 7, 19
        ),
        "./var/log/pan/dp-monitor.log": "not this one",
    }
    with tf.open(fileobj=buffer, mode="w:gz") as tar:
        for name, text in logs.items():
            data = text.encode()
            info = tf.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    buffer.seek(0)
    with tf.open(fileobj=buffer, mode="r:gz") as tar:
        readings = cc.mp_monitor_timeline(tar)
    assert [r.cpu for r in readings] == [7.0, 5.0]


def test_the_packet_buffer_history_is_read_like_the_sessions():
    block = (
        "Resource monitoring sampling data (per minute):\n"
        "Resource utilization (%) during last 60 minutes:\n"
        "session (average):\n  1   2   3\n\nsession (maximum):\n  4   5   6\n\n"
        "packet buffer (average):\n  7   8   9\n\npacket buffer (maximum):\n  10  11  12\n"
    )
    assert cc.session_history_from_text(block, "packet buffer")["minute"] == {
        "average": [7, 8, 9],
        "maximum": [10, 11, 12],
    }
    assert cc.session_history_from_text(block)["minute"]["average"] == [1, 2, 3]


# ---- the data plane's load every minute (the panio blocks of dp-monitor.log) -----------------------------------------


def _panio(minutes_newest_first, buffers_newest_first, cores=2):
    """The per-minute part of a panio block: each minute's (average, highest) for every core, newest first."""
    head = (
        ":core    "
        + "       ".join(str(c) for c in range(cores))
        + "\n:     "
        + "avg max " * cores
        + "\n"
    )
    rows = "".join(
        ":   " + "   ".join(f"{a}   {m}" for a, m in minute) + "\n"
        for minute in minutes_newest_first
    )
    buf = "  ".join(str(b) for b in buffers_newest_first)
    return (
        ":Resource monitoring statistics (per minute):\n:CPU load (%) during last 15 minutes: \n"
        + head
        + rows
        + ":Resource utilization (%) during last 15 minutes: \n:session (average):\n:  0  0\n:\n"
        + f":packet buffer (average):\n:  {buf}\n:\n:packet buffer (maximum):\n:  {buf}\n:\n:target-dp:   *.dp0\n"
    )


def test_each_panio_block_gives_one_reading_a_minute_newest_first():
    import datetime as dt

    body = _panio(
        [[(10, 20), (30, 40)], [(0, 1), (2, 3)]], [7, 5]
    )  # the newest minute first
    ((rows, memory),) = cc.dp_load_sections(body)
    assert rows == [[10, 20, 30, 40], [0, 1, 2, 3]]
    assert memory["packet buffer"] == {"average": [7, 5], "maximum": [7, 5]}
    when = dt.datetime(2026, 11, 19, 0, 19, 53)
    first, second = cc.dp_load_timeline([("", when - dt.timedelta(seconds=0), body)])[
        -2:
    ]
    assert (second.t, second.cpu, second.cpu_max, second.buffer) == (
        dt.datetime(2026, 11, 19, 0, 19),
        20.0,
        40.0,
        7.0,
    )
    assert (first.t, first.cpu, first.cpu_max, first.buffer) == (
        dt.datetime(2026, 11, 19, 0, 18),
        1.0,
        3.0,
        5.0,
    )


def test_a_minute_in_two_blocks_is_taken_from_the_newer_one_and_counted_once():
    import datetime as dt

    t = dt.datetime(2026, 11, 19, 0, 10)
    older = _panio([[(1, 1), (1, 1)], [(1, 1), (1, 1)]], [1, 1])
    newer = _panio(
        [[(9, 9), (9, 9)], [(5, 5), (5, 5)]], [3, 2]
    )  # its second row is the older block's first minute
    readings = cc.dp_load_timeline(
        [("", t + dt.timedelta(minutes=1), newer), ("", t, older)]
    )
    assert [r.t.minute for r in readings] == [9, 10, 11]
    assert [r.cpu for r in readings] == [1.0, 5.0, 9.0]


def test_two_data_planes_are_added_together():
    import datetime as dt

    t = dt.datetime(2026, 11, 19, 0, 10)
    dp0 = _panio([[(10, 10), (10, 10)]], [5])
    dp1 = _panio([[(30, 90), (30, 30)]], [40])
    (reading,) = cc.dp_load_timeline([("s1dp0", t, dp0), ("s1dp1", t, dp1)])
    # the average of all four cores, the busiest core of either, and the fuller packet buffer
    assert (reading.cpu, reading.cpu_max, reading.buffer) == (20.0, 90.0, 40.0)


def test_a_tsf_without_per_minute_readings_still_gives_the_session_timeline(tmp_path):
    snap = cc.collect_tsf(make_tsf(tmp_path / "t.tgz", running=config()))
    assert snap.dp_timeline == []


def test_a_data_plane_with_many_cores_is_read_from_every_table_of_cores():
    import datetime as dt

    # a large firewall prints its cores 8 to a table: every table's row for a minute belongs to that minute
    body = (
        ":CPU load (%) during last 15 minutes: \n"
        ":core    0       1\n:     avg max avg max\n:   0   1   0   1\n:   0   0   0   0\n"
        ":core    2       3\n:     avg max avg max\n:  40  90  40  60\n:   8   8   8   8\n"
        ":Resource utilization (%) during last 15 minutes: \n"
        ":packet buffer (average):\n:  5  4\n:\n:packet buffer (maximum):\n:  6  4\n:\n:target-dp:   *.dp0\n"
    )
    ((rows, memory),) = cc.dp_load_sections(body)
    assert rows == [[0, 1, 0, 1, 40, 90, 40, 60], [0, 0, 0, 0, 8, 8, 8, 8]]
    newest = cc.dp_load_timeline([("", dt.datetime(2026, 11, 19, 0, 10), body)])[-1]
    assert (newest.cpu, newest.cpu_max, newest.buffer, newest.buffer_max) == (
        20.0,
        90.0,
        5.0,
        6.0,
    )


def test_every_memory_resource_of_the_data_plane_is_read_each_minute():
    import datetime as dt

    body = (
        ":CPU load (%) during last 15 minutes: \n:core    0\n:     avg max\n:   1   2\n:   3   4\n"
        ":Resource utilization (%) during last 15 minutes: \n"
        ":packet buffer (average):\n:  5  4\n:\n:packet buffer (maximum):\n:  6  4\n:\n"
        ":packet descriptor (average):\n:  20  2\n:\n:packet descriptor (maximum):\n:  70  3\n:\n"
        ":packet descriptor (on-chip) (average):\n:  9  1\n:\n:packet descriptor (on-chip) (maximum):\n:  12  1\n:\n"
        ":sw tags descriptor (average):\n:  50  50\n:\n:target-dp:   *.dp0\n"
    )
    ((_, memory),) = cc.dp_load_sections(body)
    assert set(memory) == {
        "packet buffer",
        "packet descriptor",
        "packet descriptor (on-chip)",
    }
    newest = cc.dp_load_timeline([("", dt.datetime(2026, 11, 19, 0, 10), body)])[-1]
    assert (
        newest.buffer,
        newest.descriptor,
        newest.descriptor_max,
        newest.onchip,
        newest.onchip_max,
    ) == (
        5.0,
        20.0,
        70.0,
        9.0,
        12.0,
    )


def test_a_firewall_without_on_chip_descriptors_simply_has_none():
    import datetime as dt

    body = _panio([[(1, 2), (1, 2)]], [4])
    (reading,) = cc.dp_load_timeline([("", dt.datetime(2026, 11, 19, 0, 10), body)])
    assert reading.buffer == 4.0 and reading.onchip is None


def test_the_limits_a_firewall_enforces_are_read_from_its_platform_file(tmp_path):
    import io
    import tarfile

    from upgrade_assurance_cli.cli.capacity_collect import _platform_limits

    xml = (
        b"<platform><limits><max-policy-rule>1500</max-policy-rule><max-vwire>125</max-vwire>"
        b"<max-note>text</max-note></limits><interfaces><x>9</x></interfaces></platform>"
    )
    path = tmp_path / "t.tgz"
    with tarfile.open(path, "w:gz") as tar:
        info = tarfile.TarInfo(
            "./opt/pancfg/mgmt/devices/localhost.localdomain/platform.xml"
        )
        info.size = len(xml)
        tar.addfile(info, io.BytesIO(xml))
    with tarfile.open(path, "r:gz") as tar:
        assert _platform_limits(tar) == {"max-policy-rule": 1500, "max-vwire": 125}
    empty = tmp_path / "e.tgz"
    with tarfile.open(empty, "w:gz"):
        pass
    with tarfile.open(empty, "r:gz") as tar:
        assert _platform_limits(tar) == {}


def test_the_network_tables_and_the_limits_the_firewall_prints_with_them_are_read():
    from upgrade_assurance_cli.cli.capacity_collect import network_tables

    text = """> show arp all

maximum of entries supported :      2500
default timeout:                    1800 seconds
total ARP entries in table :        9
total ARP entries shown :           9

> show mac all

maximum of entries supported :      3000
total MAC entries in table :        4

> show routing summary

GLOBAL ROUTING RESOURCE USAGE:
  All IPv4 Routes (total):              8 	(limit     5000)
  All IPv6 Routes (total):              2 	(limit     4000)

> show clock
"""
    counts, limits, evidence = network_tables(text)
    assert counts == {
        "arp_entries": 9,
        "mac_entries": 4,
        "ipv4_routes": 8,
        "ipv6_routes": 2,
    }
    assert [
        limits[k][0]
        for k in ("arp_entries", "mac_entries", "ipv4_routes", "ipv6_routes")
    ] == [2500, 3000, 5000, 4000]
    assert limits["arp_entries"][1].startswith(
        "show arp all: maximum of entries supported"
    )
    assert evidence["ipv4_routes"].source.startswith("show routing summary")
    assert network_tables("> show clock\n\nnothing\n") == ({}, {}, {})


def test_a_file_without_an_export_time_in_its_name_is_dated_by_the_firewall_clock(
    tmp_path,
):
    snap = cc.collect_tsf(
        make_tsf(tmp_path / "20261114_0105_techsupport.tgz", running=config(rules=5))
    )
    assert snap.taken_at == datetime.datetime(2026, 11, 14, 1, 5, 48)
