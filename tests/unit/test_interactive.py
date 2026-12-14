import pathlib
import shlex

import pytest
from rich.console import Console
from typer.testing import CliRunner

from upgrade_assurance_cli.cli import actions, interactive
from upgrade_assurance_cli.cli.discovery import DiscoveredFirewall
from upgrade_assurance_cli.cli.exporter import BackupTypeEnum
from upgrade_assurance_cli.cli.interactive import Menu
from upgrade_assurance_cli.cli.inventory import load_inventory
from upgrade_assurance_cli.cli.results import DeviceResult


class Scripted:
    """Answers questions from a script, and fails the test if an answer isn't one of the offered choices."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.asked = []

    def _next(self, kind, message):
        self.asked.append((kind, message))
        if not self.answers:
            raise AssertionError(f"unexpected {kind} question: {message}")
        return self.answers.pop(0)

    def select(self, message, choices, shortcuts=False):
        answer = self._next("select", message)
        assert answer is None or answer in [v for _, v in choices], (message, answer)
        return answer

    def checkbox(self, message, choices, required=True):
        answer = self._next("checkbox", message)
        assert answer is None or all(a in [c[1] for c in choices] for a in answer), (
            message,
            answer,
        )
        return answer

    def text(self, message, default="", validate=None):
        answer = self._next("text", message)
        return default if answer == "<default>" else answer

    def password(self, message):
        return self._next("password", message)

    def confirm(self, message, default=True):
        return self._next("confirm", message)

    def pause(self):
        self.asked.append(("pause", ""))

    def done(self):
        assert not self.answers, f"unused answers: {self.answers}"


INVENTORY = """\
panoramas:
  - host: pan1.local
    user: pa
    password: pw1
  - host: pan2.local
    user: pa
    password: pw2
batches:
  - name: test_batch
    user: u
    password: p
    hosts:
      - 10.0.0.1
      - host: 10.0.0.2
        name: fw-two
"""


@pytest.fixture
def inventory_file(tmp_path):
    fp = tmp_path / "inv.yaml"
    fp.write_text(INVENTORY)
    fp.chmod(0o600)
    return fp


def make_menu(tmp_path, prompter, inventory_path=None, fetch=None):
    console = Console(record=True, width=160)
    menu = Menu(
        prompter=prompter,
        console=console,
        inventory_path=inventory_path,
        backup_path=tmp_path / "backups",
        store_path=tmp_path / "store",
        snapshot_path=tmp_path / "snapshots",
        fetch=fetch or (lambda *a: []),
    )
    return menu, console


def fw(ip, hostname, serial, connected=True, model="PA-3220"):
    return DiscoveredFirewall(
        serial=serial, ip=ip, hostname=hostname, model=model, sw_version="10.2.4",
        connected=connected, panorama="pan1.local",
    )  # fmt: skip


# ---- the loop ------------------------------------------------------------------------------------------------


def test_menu_quits(tmp_path):
    prompter = Scripted("quit")
    menu, console = make_menu(tmp_path, prompter)
    menu.run()
    prompter.done()
    assert "Goodbye" in console.export_text()


def test_cancelling_a_question_returns_to_the_menu(tmp_path, inventory_file):
    prompter = Scripted("tsf", None, "quit")  # cancel at 'which devices?'
    menu, console = make_menu(tmp_path, prompter, inventory_file)
    menu.run()
    prompter.done()
    assert "Cancelled" in console.export_text()


def test_the_status_line_shows_the_inventory_and_hostname_count(
    tmp_path, inventory_file
):
    menu, _ = make_menu(tmp_path, Scripted(), inventory_file)
    line = menu._status_line()
    assert "2 batches" not in line and "1 batches" in line
    assert "4 devices (1 with a hostname)" in line


# ---- discovering firewalls -------------------------------------------------------------------------------------


def test_discover_adds_firewalls_with_hostnames_and_fills_in_existing_ones(
    tmp_path, inventory_file
):
    calls = []

    def fetch(host, user, password):
        calls.append((host, user, password))
        return [
            fw(
                "10.0.0.1", "fw-one", "S1"
            ),  # already in the inventory, without a hostname
            fw("10.9.0.1", "fw-new", "S2"),
            fw("10.9.0.2", "fw-down", "S3", connected=False),
        ]

    prompter = Scripted(
        ["pan1.local"],  # which Panorama
        [0, 1],  # which firewalls
        "pan1_firewalls",  # batch name
        "update",  # 10.0.0.1 is already listed: update it where it is
        "env",  # login choice
        "fwadmin",
        "FW_PASSWORD",
        True,  # write?
    )
    menu, console = make_menu(tmp_path, prompter, inventory_file, fetch)
    menu.flow_discover()
    prompter.done()

    assert calls == [
        ("pan1.local", "pa", "pw1")
    ]  # the Panorama's own login came from the inventory
    inventory = load_inventory(inventory_file)
    batch = inventory.get_batch("pan1_firewalls")
    assert (batch.user, batch.password_env) == (None, None)  # never on the batch
    assert [(e.user, e.password_env) for e in batch.host_entries()] == [
        ("fwadmin", "FW_PASSWORD")
    ]  # on each firewall instead
    assert [(e.host, e.name, e.serial) for e in batch.host_entries()] == [
        ("10.9.0.1", "fw-new", "S2")
    ]
    assert (
        inventory.host_names()["10.0.0.1"] == "fw-one"
    )  # filled in on the existing entry
    assert inventory.get_batch("test_batch").password == "p"  # existing batch untouched
    assert "added 1, filled in details for 1" in console.export_text()


def test_discover_defaults_preselect_new_connected_firewalls_only(
    tmp_path, inventory_file
):
    seen = {}

    class Capturing(Scripted):
        def checkbox(self, message, choices, required=True):
            if "added to the inventory" in message:
                seen["choices"] = choices
            return super().checkbox(message, choices, required)

    prompter = Capturing(["pan1.local"], [], "<default>", "ask", False)
    found = [
        fw("10.0.0.1", "fw-one", "S1"),
        fw("10.0.0.2", "fw-two", "S2"),
        fw("10.9.0.1", "fw-new", "S3"),
        fw("10.9.0.2", "fw-down", "S4", connected=False),
        fw("", "fw-noip", "S5"),
    ]
    menu, _ = make_menu(tmp_path, prompter, inventory_file, lambda *a: found)
    menu.flow_discover()

    checked = {c[1]: c[2] for c in seen["choices"]}
    assert checked == {0: True, 1: True, 2: True, 3: False, 4: False}
    assert seen["choices"][4][3] == "no management IP known"
    assert seen["choices"][0][0].endswith(
        "[already in batch 'test_batch'; will fill in hostname, model, serial]"
    )
    assert seen["choices"][1][0].endswith(
        "[already in batch 'test_batch'; will fill in model, serial]"
    )


def test_discover_from_several_panoramas_appends_a_batch_for_each(
    tmp_path, inventory_file
):
    def fetch(host, user, password):
        n = host[3]
        return [
            fw(f"10.{n}.0.1", f"fw-{n}-a", f"S{n}1"),
            fw(f"10.{n}.0.2", f"fw-{n}-b", f"S{n}2"),
        ]

    prompter = Scripted(
        ["pan1.local", "pan2.local"],
        [0, 1], "<default>", "ask", True,  # pan1
        [0, 1], "<default>", "ask", True,  # pan2
    )  # fmt: skip
    menu, _ = make_menu(tmp_path, prompter, inventory_file, fetch)
    menu.flow_discover()
    prompter.done()

    inventory = load_inventory(inventory_file)
    assert [b.name for b in inventory.batches] == [
        "test_batch",
        "pan1.local_firewalls",
        "pan2.local_firewalls",
    ]
    assert inventory.host_names()["10.2.0.2"] == "fw-2-b"
    assert inventory.get_batch("pan2.local_firewalls").user is None


def test_discover_carries_on_when_one_panorama_fails(tmp_path, inventory_file):
    def fetch(host, user, password):
        if host == "pan1.local":
            raise Exception("URLError: code: 403 reason: API Error: Invalid Credential")
        return [fw("10.2.0.1", "fw-2", "S2")]

    prompter = Scripted(
        ["pan1.local", "pan2.local"], True, [0], "<default>", "ask", True
    )
    menu, console = make_menu(tmp_path, prompter, inventory_file, fetch)
    menu.flow_discover()
    prompter.done()

    assert "Login rejected" in console.export_text()
    assert load_inventory(inventory_file).get_batch("pan2.local_firewalls") is not None


def test_discover_into_an_existing_batch_keeps_its_login(tmp_path, inventory_file):
    prompter = Scripted(
        ["pan1.local"], [0], "test_batch", True
    )  # no login question: the batch exists
    menu, _ = make_menu(
        tmp_path, prompter, inventory_file, lambda *a: [fw("10.7.0.1", "fw-7", "S7")]
    )
    menu.flow_discover()
    prompter.done()

    batch = load_inventory(inventory_file).get_batch("test_batch")
    assert [e.host for e in batch.host_entries()] == [
        "10.0.0.1",
        "10.0.0.2",
        "10.7.0.1",
    ]
    assert batch.password == "p"


def test_discover_can_reuse_the_panorama_login_for_the_new_batch(
    tmp_path, inventory_file
):
    prompter = Scripted(["pan1.local"], [0], "<default>", "same", True)
    menu, _ = make_menu(
        tmp_path, prompter, inventory_file, lambda *a: [fw("10.7.0.1", "fw-7", "S7")]
    )
    menu.flow_discover()

    batch = load_inventory(inventory_file).get_batch("pan1.local_firewalls")
    assert (batch.user, batch.password) == (None, None)
    assert [(e.user, e.password) for e in batch.host_entries()] == [("pa", "pw1")]


def test_discover_creates_the_inventory_when_there_is_none(tmp_path):
    target = tmp_path / "brand_new.yaml"
    prompter = Scripted(
        str(target),  # where to create it
        "pan9.local", "me", "secret",  # the Panorama, typed in
        [0], "<default>", "ask", True,
    )  # fmt: skip
    menu, _ = make_menu(
        tmp_path, prompter, None, lambda *a: [fw("10.8.0.1", "fw-8", "S8")]
    )
    menu.flow_discover()
    prompter.done()

    assert load_inventory(target).host_names() == {"10.8.0.1": "fw-8"}


def test_discover_declining_leaves_the_file_alone(tmp_path, inventory_file):
    prompter = Scripted(["pan1.local"], [0], "<default>", "ask", False)
    menu, _ = make_menu(
        tmp_path, prompter, inventory_file, lambda *a: [fw("10.7.0.1", "x", "S")]
    )
    menu.flow_discover()

    assert inventory_file.read_text() == INVENTORY
    assert not inventory_file.with_name("inv.yaml.bak").exists()


# ---- exports ---------------------------------------------------------------------------------------------------


@pytest.fixture
def captured_backup(monkeypatch):
    calls = []

    def fake(devices, export_type, backup_path, timeout=300, interval=10):
        calls.append(dict(devices=devices, export_type=export_type, folder=backup_path,
                          timeout=timeout))  # fmt: skip
        return [
            DeviceResult(
                d.hostname,
                True,
                output_file=f"{backup_path}/{d.hostname}.tgz",
                name=d.name,
            )
            for d in devices
        ]

    monkeypatch.setattr(actions, "run_backup", fake)
    return calls


def test_tsf_export_for_a_batch(tmp_path, inventory_file, captured_backup):
    prompter = Scripted("batch", ["test_batch"], "20", "<default>", True)
    menu, console = make_menu(tmp_path, prompter, inventory_file)
    menu.flow_tsf()
    prompter.done()

    (call,) = captured_backup
    assert call["export_type"] == BackupTypeEnum.tech_support_file
    assert call["timeout"] == 1200
    assert [d.hostname for d in call["devices"]] == ["10.0.0.1", "10.0.0.2"]
    assert [d.name for d in call["devices"]] == [None, "fw-two"]
    text = console.export_text()
    assert (
        "10.0.0.2 (fw-two)" in text
    )  # the hostname is shown in the plan and the results
    command = (
        text.split("Equivalent command:", 1)[1].split("\n\n", 1)[0].replace("\n", "")
    )
    tokens = shlex.split(command)
    assert tokens[:3] == ["assurance-cli", "backup", "test_batch"]
    assert tokens[tokens.index("--tech-support-generation-timeout") + 1] == "1200"
    assert tokens[tokens.index("--export-type") + 1] == "tech-support"
    assert tokens[tokens.index("--inventory") + 1] == str(inventory_file)


def test_export_with_a_custom_folder_shows_it_in_the_command(
    tmp_path, inventory_file, captured_backup
):
    prompter = Scripted("devices", ["10.0.0.1"], "my_folder", True)
    menu, console = make_menu(tmp_path, prompter, inventory_file)
    menu.flow_device_state()

    assert captured_backup[0]["folder"] == pathlib.Path("my_folder")
    assert "--backup-path my_folder" in console.export_text().replace("\n", "")


@pytest.mark.parametrize(
    "flow, export_type",
    [
        ("flow_device_state", BackupTypeEnum.device_state),
        ("flow_configuration", BackupTypeEnum.configuration),
    ],
)
def test_other_exports_have_no_timeout_question(
    tmp_path, inventory_file, captured_backup, flow, export_type
):
    prompter = Scripted("all", "<default>", True)
    menu, _ = make_menu(tmp_path, prompter, inventory_file)
    getattr(menu, flow)()
    prompter.done()

    assert captured_backup[0]["export_type"] == export_type
    assert [d.hostname for d in captured_backup[0]["devices"]] == [
        "10.0.0.1",
        "10.0.0.2",
    ]


def test_declining_the_plan_starts_nothing(tmp_path, inventory_file, captured_backup):
    prompter = Scripted("batch", ["test_batch"], "15", "<default>", False)
    menu, console = make_menu(tmp_path, prompter, inventory_file)
    menu.flow_tsf()

    assert captured_backup == []
    assert "Nothing was started" in console.export_text()


def test_typed_addresses_without_an_inventory_ask_for_a_login_once(
    tmp_path, captured_backup, monkeypatch
):
    monkeypatch.delenv("UA_USERNAME", raising=False)
    monkeypatch.delenv("UA_PASSWORD", raising=False)
    prompter = Scripted(
        "10.5.5.1, 10.5.5.2", "all", "admin", "secret", "<default>", True
    )
    menu, _ = make_menu(tmp_path, prompter)
    menu.flow_device_state()
    prompter.done()

    assert [
        (d.hostname, d.username, d.password) for d in captured_backup[0]["devices"]
    ] == [
        ("10.5.5.1", "admin", "secret"),
        ("10.5.5.2", "admin", "secret"),
    ]


# ---- connectivity ----------------------------------------------------------------------------------------------


def test_connectivity_check_offers_to_save_the_hostnames_it_learned(
    tmp_path, inventory_file, monkeypatch
):
    def fake(devices):
        return [DeviceResult(d.hostname, True, "fw-a · PA-440 · PAN-OS 10.2", name=n,
                             details={"name": n, "serial": f"SN{i}", "model": "PA-440"})
                for i, (d, n) in enumerate(zip(devices, ["learned-name", "ignored-name"]))]  # fmt: skip

    monkeypatch.setattr(actions, "run_connectivity_check", fake)
    prompter = Scripted("devices", ["10.0.0.1", "10.0.0.2"], True, True)
    menu, _ = make_menu(tmp_path, prompter, inventory_file)
    menu.flow_connectivity()
    prompter.done()

    names = load_inventory(inventory_file).host_names()
    assert names["10.0.0.1"] == "learned-name"
    assert (
        names["10.0.0.2"] == "ignored-name"
    )  # a hostname that has changed on the device is updated
    entries = {
        e.host: e
        for b in load_inventory(inventory_file).batches
        for e in b.host_entries()
    }
    assert (entries["10.0.0.1"].serial, entries["10.0.0.1"].model) == ("SN0", "PA-440")


# ---- post-upgrade check ----------------------------------------------------------------------------------------


class FakeReport:
    def __init__(self, failed):
        self.count_failed_checks = failed
        self.count_passed_checks = 7


class FakeReports:
    def __init__(self, failed):
        self.reports = [FakeReport(failed)]

    def device_snapshot_report_as_rich_table(self, device):
        return f"DETAIL-TABLE-{device}"


def test_post_upgrade_check_compares_with_the_latest_earlier_snapshot(
    tmp_path, inventory_file, monkeypatch
):
    snapshots = tmp_path / "snapshots"
    snapshots.mkdir()
    for ts in (1000000000, 1100000000):
        (snapshots / f"snapshot_10.0.0.1_{ts}.json").write_text("{}")
    (snapshots / "snapshot_10.0.0.2_900000000.json").write_text("{}")

    def fake_snapshot(devices, config, folder):
        results = []
        for d in devices:
            new = folder / f"snapshot_{d.hostname}_1500000000.json"
            new.write_text("{}")
            results.append(
                DeviceResult(d.hostname, True, output_file=str(new), name=d.name)
            )
        return results

    compared = []

    def fake_compare(left, right, config, store):
        compared.append((left.name, pathlib.Path(right).name))
        return tmp_path / f"snapshotr_{left.name}.json", "10.0.0.1"

    monkeypatch.setattr(actions, "run_snapshot", fake_snapshot)
    monkeypatch.setattr(actions, "compare_snapshot_files", fake_compare)
    outcomes = iter([FakeReports(0), FakeReports(3)])
    monkeypatch.setattr(actions, "read_snapshot_report", lambda path: next(outcomes))

    prompter = Scripted("batch", ["test_batch"], True)
    menu, console = make_menu(tmp_path, prompter, inventory_file)
    menu.flow_post_upgrade()
    prompter.done()

    assert compared == [
        (
            "snapshot_10.0.0.1_1100000000.json",
            "snapshot_10.0.0.1_1500000000.json",
        ),  # the newest earlier one, not the first
        ("snapshot_10.0.0.2_900000000.json", "snapshot_10.0.0.2_1500000000.json"),
    ]
    text = console.export_text()
    assert "PASS" in text and "CHECK" in text
    assert "10.0.0.2 (fw-two)" in text


def test_post_upgrade_check_says_when_there_is_no_baseline(
    tmp_path, inventory_file, monkeypatch
):
    monkeypatch.setattr(
        actions, "run_snapshot", lambda *a: pytest.fail("should not snapshot")
    )
    prompter = Scripted(
        "devices", ["10.0.0.1"], False
    )  # decline to snapshot without a baseline
    menu, console = make_menu(tmp_path, prompter, inventory_file)
    menu.flow_post_upgrade()

    assert "No earlier snapshot found" in console.export_text()


# ---- the rest ----------------------------------------------------------------------------------------------------


def test_validate_flow_shows_hostnames(tmp_path, inventory_file):
    menu, console = make_menu(tmp_path, Scripted(), inventory_file)
    menu.flow_validate()

    text = console.export_text()
    assert "fw-two" in text and "10.0.0.1" in text
    assert "pw1" not in text and "pw2" not in text


def test_results_flow_without_results(tmp_path):
    menu, console = make_menu(tmp_path, Scripted())
    menu.flow_results()
    assert "No results yet" in console.export_text()


def test_switching_inventory(tmp_path, inventory_file):
    menu, _ = make_menu(tmp_path, Scripted(str(inventory_file)))
    menu.flow_switch()
    assert menu.inventory_path == inventory_file


# ---- command line entry points ---------------------------------------------------------------------------------


def _cli(*args):
    from upgrade_assurance_cli.cli.main import app

    return CliRunner().invoke(app, list(args))


def test_no_arguments_outside_a_terminal_prints_help():
    result = _cli()
    assert result.exit_code == 0
    assert "Usage" in result.output and "menu" in result.output


def test_menu_command_refuses_without_a_terminal():
    result = _cli("menu")
    assert result.exit_code == 1
    assert "interactive terminal" in result.output


def test_validate_inventory_command(inventory_file):
    result = _cli("validate-inventory", str(inventory_file))
    assert result.exit_code == 0, result.output
    assert "fw-two" in result.output and "pw1" not in result.output


def test_validate_inventory_command_flags_problems(tmp_path):
    fp = tmp_path / "inv.yaml"
    fp.write_text(
        "batches:\n  - name: b\n    user: u\n    password_env: UA_SURELY_UNSET_VARIABLE\n    hosts: [1.1.1.1]\n"
    )
    result = _cli("validate-inventory", str(fp))
    assert result.exit_code == 1
    assert "UA_SURELY_UNSET_VARIABLE" in result.output


def test_validate_inventory_command_rejects_a_broken_file(tmp_path):
    fp = tmp_path / "bad.yaml"
    fp.write_text("unknown_section: []\n")
    assert _cli("validate-inventory", str(fp)).exit_code == 1


def test_discover_does_not_crash_when_no_firewall_has_a_management_ip(
    tmp_path, inventory_file
):
    found = [
        DiscoveredFirewall(
            serial="S1",
            ip="",
            hostname="fw-a",
            raw={"serial": "S1", "ip-address": "unknown"},
        ),
        DiscoveredFirewall(serial="S2", ip="", hostname="fw-b"),
    ]
    prompter = Scripted(
        ["pan1.local"]
    )  # nothing else may be asked: there is nothing to choose
    menu, console = make_menu(tmp_path, prompter, inventory_file, lambda *a: found)
    menu.flow_discover()
    prompter.done()

    text = console.export_text()
    assert "reports no management IP address" in text
    assert "fw-a" in text and "ip-address='unknown'" in text
    assert inventory_file.read_text() == INVENTORY


def test_a_checkbox_with_nothing_selectable_is_never_shown(tmp_path):
    menu, console = make_menu(tmp_path, Scripted())
    with pytest.raises(interactive.Cancelled):
        menu._checkbox("pick", [("a", 1, False, "no"), ("b", 2, False, "no")])
    assert "nothing to choose" in console.export_text()


def test_parse_keeps_the_raw_fields_Panorama_sent():
    from xml.etree.ElementTree import fromstring
    from upgrade_assurance_cli.cli.discovery import parse_devices_xml

    xml = "<response><result><devices><entry name='S1'><hostname>fw</hostname><ip-address>1.2.3.4</ip-address><ha><state>active</state></ha></entry></devices></result></response>"
    (found,) = parse_devices_xml(fromstring(xml))
    assert found.raw == {"hostname": "fw", "ip-address": "1.2.3.4"}  # leaf fields only


# ---- discovery: firewalls that are already in the inventory ----------------------------------------------------


def _discover(tmp_path, inventory_file, found, *answers):
    prompter = Scripted(["pan1.local"], *answers)
    menu, console = make_menu(tmp_path, prompter, inventory_file, lambda *a: found)
    menu.flow_discover()
    prompter.done()
    return console.export_text()


def _hosts_in(inventory, batch):
    return [e.host for e in inventory.get_batch(batch).host_entries()]


EXISTING_AND_NEW = [fw("10.0.0.1", "PA-VM", "S1"), fw("10.9.0.1", "fw-new", "S2")]


def test_existing_firewalls_are_called_out_and_updated_in_place_by_default(
    tmp_path, inventory_file
):
    text = _discover(
        tmp_path, inventory_file, EXISTING_AND_NEW,
        [0, 1], "<default>", "update", "ask", True,
    )  # fmt: skip

    # the call-out says where it already is, and what will happen
    assert "1 of the selected firewalls are already in the inventory" in text
    assert "batch 'test_batch'" in text and "address" in text
    assert "1 new firewalls → added to a new batch 'pan1.local_firewalls'" in text
    assert "10.0.0.1 (PA-VM) is already in batch 'test_batch'" in text
    assert "will be filled in there" in text
    assert "updated 10.0.0.1 (PA-VM) in batch 'test_batch'" in text

    inventory = load_inventory(inventory_file)
    assert _hosts_in(inventory, "pan1.local_firewalls") == [
        "10.9.0.1"
    ]  # not duplicated into the new batch
    assert inventory.get_batch("test_batch").host_entries()[0].name == "PA-VM"
    assert inventory.get_batch("test_batch").host_entries()[0].serial == "S1"


def test_the_user_can_also_add_existing_firewalls_to_the_new_batch(
    tmp_path, inventory_file
):
    text = _discover(
        tmp_path, inventory_file, EXISTING_AND_NEW,
        [0, 1], "<default>", "also_add", "ask", True,
    )  # fmt: skip

    assert "also added to a new batch 'pan1.local_firewalls'" in text
    assert "the batch you run decides which login is used" in " ".join(text.split())
    inventory = load_inventory(inventory_file)
    assert sorted(_hosts_in(inventory, "pan1.local_firewalls")) == [
        "10.0.0.1",
        "10.9.0.1",
    ]
    assert (
        _hosts_in(inventory, "test_batch")[0] == "10.0.0.1"
    )  # and it is still in its original batch
    assert (
        inventory.get_batch("test_batch").host_entries()[0].name == "PA-VM"
    )  # which was updated too


def test_the_user_can_leave_existing_firewalls_alone(tmp_path, inventory_file):
    text = _discover(
        tmp_path, inventory_file, EXISTING_AND_NEW,
        [0, 1], "<default>", "skip", "ask", True,
    )  # fmt: skip

    assert "left alone" in text
    inventory = load_inventory(inventory_file)
    assert _hosts_in(inventory, "pan1.local_firewalls") == ["10.9.0.1"]
    assert inventory.get_batch("test_batch").host_entries()[0].name is None  # untouched


def test_when_everything_is_already_listed_no_batch_is_created_and_no_login_is_asked(
    tmp_path, inventory_file
):
    text = _discover(
        tmp_path,
        inventory_file,
        [fw("10.0.0.1", "PA-VM", "S1")],
        [0],
        "<default>",
        "update",
        True,
    )  # fmt: skip  (no login question: nothing is being added to a batch)

    assert "No new batch is created" in text
    inventory = load_inventory(inventory_file)
    assert inventory.get_batch("pan1.local_firewalls") is None
    assert inventory.host_names()["10.0.0.1"] == "PA-VM"


def test_leaving_everything_alone_changes_nothing_and_does_not_ask_to_write(
    tmp_path, inventory_file
):
    text = _discover(
        tmp_path,
        inventory_file,
        [fw("10.0.0.1", "PA-VM", "S1")],
        [0],
        "<default>",
        "skip",
    )  # fmt: skip  (no confirmation question)

    assert "Nothing to change" in text
    assert inventory_file.read_text() == INVENTORY


def test_a_firewall_listed_under_another_address_is_recognised_by_its_serial(tmp_path):
    fp = tmp_path / "serial.yaml"
    fp.write_text(
        INVENTORY.replace(
            "      - host: 10.0.0.2\n        name: fw-two\n",
            "      - host: 10.0.0.2\n        name: fw-two\n        serial: S-TWO\n",
        )
    )
    fp.chmod(0o600)
    moved = fw(
        "10.0.0.99", "fw-two", "S-TWO"
    )  # Panorama says it now has a different address
    text = _discover(
        tmp_path,
        fp,
        [moved, fw("10.9.0.1", "fw-new", "S3")],
        [0, 1],
        "<default>",
        "update",
        "ask",
        True,
    )

    assert "10.0.0.2 (same serial)" in text and "serial" in text
    inventory = load_inventory(fp)
    assert "10.0.0.99" not in inventory.host_names() and "10.0.0.99" not in [
        e.host for b in inventory.batches for e in b.host_entries()
    ]
    assert _hosts_in(inventory, "pan1.local_firewalls") == [
        "10.9.0.1"
    ]  # only the genuinely new one
    assert (
        inventory.get_batch("test_batch").host_entries()[1].model == "PA-3220"
    )  # model filled in


def test_firewalls_with_the_same_hostname_but_different_serials_are_not_merged(
    tmp_path, inventory_file
):
    # lab firewalls are all called 'PA-VM': a hostname alone must never make two devices look the same
    text = _discover(
        tmp_path,
        inventory_file,
        [fw("10.9.0.5", "fw-two", "S-OTHER")],
        [0],
        "<default>",
        "ask",
        True,
    )
    assert "10.9.0.5" in _hosts_in(
        load_inventory(inventory_file), "pan1.local_firewalls"
    )
    # no 'already listed' question was asked (the scripted answers had none to give) and nothing was merged
    assert "are already in the inventory" not in text


# ---- devices without a login in the inventory ---------------------------------------------------------------------

NO_LOGINS = """\
batches:
  - name: bravo
    hosts:
      - 10.1.0.1
      - host: 10.1.0.2
        name: fw-b2
  - name: charlie
    hosts: [10.2.0.1]
  - name: alpha
    user: ua
    password: pa
    hosts: [10.0.0.1]
"""


@pytest.fixture
def no_logins_file(tmp_path):
    fp = tmp_path / "nologins.yaml"
    fp.write_text(NO_LOGINS)
    fp.chmod(0o600)
    return fp


def _logins(call):
    return [(d.hostname, d.username, d.password) for d in call["devices"]]


def test_menu_asks_whether_one_login_serves_every_device_without_one(
    tmp_path, no_logins_file, captured_backup, monkeypatch
):
    monkeypatch.delenv("UA_USERNAME", raising=False)
    monkeypatch.delenv("UA_PASSWORD", raising=False)
    prompter = Scripted(
        "batch", ["bravo", "charlie"], "all", "shared", "secret", "<default>", True
    )
    menu, console = make_menu(tmp_path, prompter, no_logins_file)
    menu.flow_device_state()
    prompter.done()

    text = console.export_text()  # reading the recording clears it, so read it once
    assert "3 devices have no username/password in the inventory" in text
    assert "batch 'bravo': 2 devices" in text
    assert set(_logins(captured_backup[0])) == {
        ("10.1.0.1", "shared", "secret"),
        ("10.1.0.2", "shared", "secret"),
        ("10.2.0.1", "shared", "secret"),
    }


def test_menu_can_ask_for_a_login_per_batch(
    tmp_path, no_logins_file, captured_backup, monkeypatch
):
    monkeypatch.delenv("UA_USERNAME", raising=False)
    monkeypatch.delenv("UA_PASSWORD", raising=False)
    prompter = Scripted(
        "batch",
        ["bravo", "charlie", "alpha"],
        "batch",
        "ub",
        "pb",
        "uc",
        "pc",
        "<default>",
        True,
    )
    menu, _ = make_menu(tmp_path, prompter, no_logins_file)
    menu.flow_device_state()
    prompter.done()

    asked = [
        m
        for kind, m in prompter.asked
        if m.startswith(("Username for", "Password for"))
    ]
    assert asked == [
        "Username for batch 'bravo'", "Password for batch 'bravo'",
        "Username for batch 'charlie'", "Password for batch 'charlie'",
    ]  # fmt: skip
    assert set(_logins(captured_backup[0])) == {
        ("10.0.0.1", "ua", "pa"),  # alpha already had one
        ("10.1.0.1", "ub", "pb"), ("10.1.0.2", "ub", "pb"),
        ("10.2.0.1", "uc", "pc"),
    }  # fmt: skip


def test_menu_can_ask_for_a_login_per_device_and_names_the_hostname(
    tmp_path, no_logins_file, captured_backup, monkeypatch
):
    monkeypatch.delenv("UA_USERNAME", raising=False)
    monkeypatch.delenv("UA_PASSWORD", raising=False)
    prompter = Scripted(
        "batch", ["bravo"], "each", "u1", "p1", "u2", "p2", "<default>", True
    )
    menu, _ = make_menu(tmp_path, prompter, no_logins_file)
    menu.flow_device_state()
    prompter.done()

    asked = [
        m
        for kind, m in prompter.asked
        if m.startswith(("Username for", "Password for"))
    ]
    assert asked == [
        "Username for 10.1.0.1", "Password for 10.1.0.1",
        "Username for 10.1.0.2 (fw-b2)", "Password for 10.1.0.2 (fw-b2)",
    ]  # fmt: skip
    assert _logins(captured_backup[0]) == [
        ("10.1.0.1", "u1", "p1"),
        ("10.1.0.2", "u2", "p2"),
    ]


def test_the_per_batch_option_is_only_offered_when_there_is_more_than_one_batch(
    tmp_path, no_logins_file, captured_backup, monkeypatch
):
    monkeypatch.delenv("UA_USERNAME", raising=False)
    monkeypatch.delenv("UA_PASSWORD", raising=False)
    offered = []

    class Recording(Scripted):
        def select(self, message, choices, shortcuts=False):
            if message.startswith("How should I get"):
                offered.append([v for _, v in choices])
            return super().select(message, choices, shortcuts)

    prompter = Recording("batch", ["bravo"], "all", "u", "p", "2", "<default>", True)
    menu, _ = make_menu(tmp_path, prompter, no_logins_file)
    menu.flow_device_state()

    assert offered == [
        ["all", "each"]
    ]  # one batch needs a login: "per batch" would be the same as "all"


def test_a_menu_login_from_the_environment_means_no_questions(
    tmp_path, no_logins_file, captured_backup, monkeypatch
):
    monkeypatch.setenv("UA_USERNAME", "envuser")
    monkeypatch.setenv("UA_PASSWORD", "envpass")
    prompter = Scripted("batch", ["bravo", "charlie"], "<default>", True)
    menu, _ = make_menu(tmp_path, prompter, no_logins_file)
    menu.flow_device_state()
    prompter.done()

    assert {(d.username, d.password) for d in captured_backup[0]["devices"]} == {
        ("envuser", "envpass")
    }
