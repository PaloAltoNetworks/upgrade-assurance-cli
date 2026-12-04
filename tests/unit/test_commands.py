import json
import xml.etree.ElementTree as ET

import pytest

from upgrade_assurance_cli.cli import commands, commands_run
from upgrade_assurance_cli.cli.inventory import ResolvedDevice


def test_operational_commands_are_accepted_and_terminal_only_ones_are_not():
    assert commands.check("  show   system  info ") == "show system info"
    for good in (
        "request system software check",
        "debug dataplane pool statistics",
        "clear counter all",
    ):
        assert commands.check(good) == good
    with pytest.raises(commands.CommandError, match="Configuration mode"):
        commands.check("configure")
    for bad in (
        "less mp-log ms.log",
        "tail follow yes mp-log ms.log",
        "ping host 10.0.0.1",
        "",
    ):
        with pytest.raises(commands.CommandError):
            commands.check(bad)
    assert "interactive terminal" in commands.describe_error(
        Exception("ping not available to xmlapi client")
    )
    with pytest.raises(commands.CommandError, match="filters"):
        commands.check("show system info | match serial")
    with pytest.raises(commands.CommandError, match="double quote"):
        commands.check('show interface "ethernet1/1')


def test_a_list_of_commands_is_tidied_without_repeats_and_has_a_limit():
    assert commands.check_all(
        ["show clock", " show clock", "", "show system info"]
    ) == ["show clock", "show system info"]
    with pytest.raises(commands.CommandError):
        commands.check_all(["", "  "])
    with pytest.raises(commands.CommandError, match="At most"):
        commands.check_all([f'show interface "ethernet1/{n}"' for n in range(25)])


def test_values_are_quoted_for_the_api_and_keywords_are_not():
    assert (
        commands.for_api("show interface ethernet1/1") == 'show interface "ethernet1/1"'
    )
    assert (
        commands.for_api('show interface "ethernet1/1"')
        == 'show interface "ethernet1/1"'
    )
    assert commands.for_api("show session id 1234") == 'show session id "1234"'
    assert commands.for_api("show system info") == "show system info"


def test_structured_output_becomes_readable_lines_and_text_stays_text():
    xml = ET.fromstring(
        "<response><result><system><hostname>fw-a</hostname><sw-version>11.1.4</sw-version></system>"
        "<entry name='ethernet1/1'><state>up</state></entry></result></response>"
    )
    assert (
        commands.output_text(xml)
        == "system:\n  hostname: fw-a\n  sw-version: 11.1.4\nentry ethernet1/1:\n  state: up"
    )
    text = ET.fromstring(
        "<response><result>Thu Nov 26 16:20:27 PST 2026</result></response>"
    )
    assert commands.output_text(text) == "Thu Nov 26 16:20:27 PST 2026"


class _Firewall:
    def __init__(self, answers, broken=()):
        self.answers, self.broken, self.sent = answers, set(broken), []

    def op(self, command):
        self.sent.append(command)
        if command in self.broken:
            raise RuntimeError("show -> nonsense is unexpected")
        return ET.fromstring(
            f"<response><result>{self.answers.get(command, '')}</result></response>"
        )


class _Proxy:
    def __init__(self, firewall):
        self._fw = firewall

    def op_parser(self, command):
        return {
            "system": {
                "hostname": "fw-a",
                "model": "PA-440",
                "serial": "0001",
                "sw-version": "11.1.4",
            }
        }


def test_a_run_keeps_each_devices_output_and_writes_one_report(tmp_path, monkeypatch):
    firewall = _Firewall(
        {"show clock": "Thu Nov 26 16:20 2026"}, broken={"show nonsense"}
    )
    monkeypatch.setattr(
        commands_run, "get_firewall_proxy_from_args", lambda u, p, h: _Proxy(firewall)
    )
    reports = []
    results = commands_run.run(
        [ResolvedDevice("10.0.0.1", "u", "p", name="fw-a")],
        ["show clock", "show nonsense"],
        tmp_path / "store",
        tmp_path / "reports",
        on_report=reports.append,
    )
    assert (
        results[0].success and results[0].message == "1 of 2 commands returned output"
    )
    saved = json.loads(pathlib_read(results[0].output_file))
    assert (
        saved["device"]["hostname"] == "fw-a"
        and saved["commands"][0]["output"] == "Thu Nov 26 16:20 2026"
    )
    assert not saved["commands"][1][
        "ok"
    ]  # one failing command does not stop the others
    page = reports[0].read_text()
    assert (
        reports[0].name.startswith("command-output_")
        and "Thu Nov 26 16:20 2026" in page
    )
    assert "The command did not run" in page and "&gt; show clock" in page
    assert "does not recognize this command" in saved["commands"][1]["output"]


def test_a_device_where_every_command_fails_is_reported_as_failed(
    tmp_path, monkeypatch
):
    firewall = _Firewall({}, broken={"show nonsense"})
    monkeypatch.setattr(
        commands_run, "get_firewall_proxy_from_args", lambda u, p, h: _Proxy(firewall)
    )
    (result,) = commands_run.run(
        [ResolvedDevice("10.0.0.2", "u", "p")], ["show nonsense"], tmp_path, None
    )
    assert not result.success


def test_text_from_a_device_cannot_add_markup_to_the_report():
    record = {"device": {"host": "10.0.0.1", "hostname": "<b>fw</b>"}, "taken_at": "2026-11-26T10:00:00",
              "commands": [{"command": "show clock", "ok": True, "output": "<script>alert(1)</script>"}]}  # fmt: skip
    import datetime

    page = commands_run.render(
        [record], ["show clock"], datetime.datetime(2026, 11, 26)
    )
    assert (
        "<script>" not in page and "&lt;script&gt;" in page and "<b>fw</b>" not in page
    )


def pathlib_read(path):
    import pathlib

    return pathlib.Path(path).read_text()


def test_a_command_can_be_given_in_its_xml_form_when_it_is_well_formed():
    xml = "<show><arp><entry name='all'/></arp></show>"
    assert commands.check(xml) == xml
    request = "<request><system><software><check/></software></system></request>"
    assert commands.check(request) == request
    for bad in (
        "<configure><x/></configure>",
        "<show><arp>",
        "<show>x</show><request/>",
    ):
        with pytest.raises(commands.CommandError):
            commands.check(bad)

    class Device:
        def op(self, command, cmd_xml=True):
            self.sent = (command, cmd_xml)
            return ET.fromstring(
                "<response><result><entries><entry><ip>10.0.0.1</ip></entry></entries></result></response>"
            )

    device = Device()
    assert "ip: 10.0.0.1" in commands.run(device, xml) and device.sent == (xml, False)
