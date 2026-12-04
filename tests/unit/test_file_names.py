import pathlib

from upgrade_assurance_cli.cli import actions
from upgrade_assurance_cli.cli.exporter import BackupTypeEnum
from upgrade_assurance_cli.cli.inventory import (
    CredentialPrompter,
    Inventory,
    ResolvedDevice,
    resolve_devices,
)
from upgrade_assurance_cli.cli.report import details_from_filename, serial_from_filename
from upgrade_assurance_cli.cli.runner import add_serial_to_path, read_serial


def test_file_names_carry_the_serial_when_it_is_known():
    assert (
        actions._file_name("snapshot", "10.0.0.1", 170, serial="0079")
        == "snapshot_10.0.0.1_0079_170.json"
    )
    assert (
        actions._file_name("snapshot", "10.0.0.1", 170) == "snapshot_10.0.0.1_170.json"
    )
    assert (
        actions._file_name("tech_support_file", "pan:0079", 170, "", "0011")
        == "tech_support_file_pan-0079_0011_170"
    )


def test_serial_is_put_in_front_of_the_timestamp_once():
    path = pathlib.Path("out/configuration_10.0.0.1_170")
    done = add_serial_to_path(path, "0079")
    assert done == pathlib.Path("out/configuration_10.0.0.1_0079_170")
    assert add_serial_to_path(done, "0079") == done
    assert add_serial_to_path(path, None) == path
    assert (
        add_serial_to_path("a/readiness_h_5.json", "S1").name == "readiness_h_S1_5.json"
    )


def test_reading_the_serial_never_raises():
    class Good:
        def op_parser(self, cmd):
            return {"system": {"serial": 12345}}

    class Bad:
        def op_parser(self, cmd):
            raise RuntimeError("unreachable")

    assert read_serial(Good()) == "12345" and read_serial(Bad()) is None


def test_report_names_are_read_with_or_without_a_serial():
    assert details_from_filename("snapshot_10.0.0.1_170.json") == (
        "snapshot", "10.0.0.1", "170",
    )  # fmt: skip
    assert details_from_filename("snapshot_10.0.0.1_0079_170.json") == (
        "snapshot", "10.0.0.1", "170",
    )  # fmt: skip
    assert serial_from_filename("snapshot_10.0.0.1_0079_170.json") == "0079"
    assert serial_from_filename("snapshot_10.0.0.1_170.json") is None


def test_snapshots_are_found_with_and_without_a_serial_in_the_name(tmp_path):
    for name in (
        "snapshot_10.0.0.1_100.json",
        "snapshot_10.0.0.1_0079_200.json",
        "snapshot_10.0.0.1_0079_300.json",
        "snapshot_10.0.0.11_0079_250.json",
    ):
        (tmp_path / name).write_text("{}")
    found = actions.snapshot_files_for_device(tmp_path, "10.0.0.1")
    assert [p.name for p in found] == [
        "snapshot_10.0.0.1_100.json",
        "snapshot_10.0.0.1_0079_200.json",
        "snapshot_10.0.0.1_0079_300.json",
    ]
    assert (
        actions.latest_snapshot_before(tmp_path, "10.0.0.1", 250).name
        == "snapshot_10.0.0.1_0079_200.json"
    )


def test_devices_get_the_serial_from_the_inventory():
    inventory = Inventory.model_validate(
        {"batches": [{"name": "b", "hosts": [{"host": "10.0.0.1", "serial": "S9"}, "10.0.0.2"]}]}
    )  # fmt: skip
    devices = resolve_devices(
        ["b"], inventory, CredentialPrompter("u", "p", lambda *a, **k: "")
    )
    assert [(d.hostname, d.serial) for d in devices] == [
        ("10.0.0.1", "S9"),
        ("10.0.0.2", None),
    ]


def test_exports_and_checks_are_named_with_the_inventory_serial(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(
        actions,
        "pooled_take_config_backup",
        lambda args: seen.extend(args) or [],
    )
    monkeypatch.setattr(
        actions,
        "pooled_run_readiness_checks_on_devices",
        lambda args: seen.extend(args) or [],
    )
    device = ResolvedDevice("10.0.0.1", "u", "p", serial="S9")
    actions.run_backup([device], BackupTypeEnum.device_state, tmp_path, 1)
    actions.run_readiness([device], None, tmp_path, 1)
    names = [pathlib.Path(a.output_file).name for a in seen]
    assert (
        names[0].startswith("device_state_10.0.0.1_S9_") and "." not in names[0][-12:]
    )
    assert names[1].startswith("readiness_10.0.0.1_S9_") and names[1].endswith(".json")
