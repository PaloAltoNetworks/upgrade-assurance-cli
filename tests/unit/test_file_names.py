import pathlib

import pytest

from upgrade_assurance_cli.cli import actions, filenames
from upgrade_assurance_cli.cli.exporter import BackupTypeEnum
from upgrade_assurance_cli.cli.inventory import (
    CredentialPrompter,
    Inventory,
    ResolvedDevice,
    resolve_devices,
)
from upgrade_assurance_cli.cli.report import details_from_filename, serial_from_filename

NAME = (
    "configuration_east-fw-01_10.20.1.11_PA-3220_007900000010001_20261211T153524Z.xml"
)
WHEN = 1797003324  # 2026-12-11 15:35:24 UTC


def test_a_name_has_six_parts_in_a_fixed_order_and_the_time_is_utc():
    assert (
        filenames.build(
            "configuration",
            "10.20.1.11",
            name="east-fw-01",
            model="PA-3220",
            serial="007900000010001",
            when=WHEN,
            extension=".xml",
        )
        == NAME
    )


def test_what_is_not_known_is_written_as_a_dash_and_odd_characters_are_cleaned():
    assert (
        filenames.build("snapshot", "fe80::1", name="my fw_1", when=WHEN)
        == "snapshot_my-fw-1_fe80-1_-_-_20261211T153524Z.json"
    )
    with pytest.raises(ValueError):
        filenames.build("tsf", "10.0.0.1")


def test_a_name_is_read_back_to_its_parts():
    found = filenames.parse(NAME)
    assert (found.type, found.name, found.address, found.model, found.serial) == (
        "configuration", "east-fw-01", "10.20.1.11", "PA-3220", "007900000010001",
    )  # fmt: skip
    assert found.epoch == WHEN and found.extension == ".xml" and not found.legacy
    unknown = filenames.parse("readiness_-_10.0.0.1_-_-_20261211T153524Z.json")
    assert unknown.name is None and unknown.model is None and unknown.serial is None
    assert filenames.parse("notes.txt") is None
    assert filenames.parse("configuration_10.0.0.1") is None


def test_names_from_earlier_versions_are_still_read():
    old = filenames.parse("snapshotr_10.0.0.1_0079_1700000000.json")
    assert (old.type, old.address, old.serial, old.epoch, old.legacy) == (
        "post-upgrade", "10.0.0.1", "0079", 1700000000, True,
    )  # fmt: skip
    assert (
        filenames.parse("tech_support_10.0.0.1_1700000000.tgz").type == "tech-support"
    )
    assert filenames.parse("device_state_h_S_1700000000.tgz").type == "device-state"
    assert filenames.parse("commands_h_S_1700000000.json").type == "command-output"


def test_parts_found_out_after_connecting_are_filled_in_and_known_ones_kept():
    path = pathlib.Path("out/tech-support_-_10.0.0.1_-_S9_20261211T153524Z")
    done = filenames.fill(path, name="fw", model="PA-440", serial="OTHER")
    assert done.name == "tech-support_fw_10.0.0.1_PA-440_S9_20261211T153524Z"
    assert filenames.fill(done, name="x") == done


def test_the_device_is_asked_once_for_what_the_name_lacks():
    class Device:
        asked = 0

        def op_parser(self, cmd):
            Device.asked += 1
            return {"system": {"hostname": "fw", "model": "PA-440", "serial": 12345}}

    path = pathlib.Path("a/snapshot_-_10.0.0.1_-_-_20261211T153524Z.json")
    assert (
        filenames.fill_from_device(path, Device()).name
        == "snapshot_fw_10.0.0.1_PA-440_12345_20261211T153524Z.json"
    )
    full = pathlib.Path(NAME)
    assert filenames.fill_from_device(full, Device()) == full and Device.asked == 1


def test_asking_the_device_never_raises():
    class Bad:
        def op_parser(self, cmd):
            raise RuntimeError("unreachable")

    path = pathlib.Path("snapshot_-_10.0.0.1_-_-_20261211T153524Z.json")
    assert filenames.fill_from_device(path, Bad()) == path


def test_a_result_is_named_like_its_snapshot():
    assert (
        filenames.retype(
            "snapshot_fw_10.0.0.1_PA-440_S9_20261211T153524Z.json", "post-upgrade"
        )
        == "post-upgrade_fw_10.0.0.1_PA-440_S9_20261211T153524Z.json"
    )


def test_report_names_are_read_in_both_forms():
    assert details_from_filename("snapshot_10.0.0.1_170000000.json") == (
        "snapshot", "10.0.0.1", "170000000",
    )  # fmt: skip
    new = "snapshot_fw_10.0.0.1_PA-440_0079_20261211T153524Z.json"
    assert details_from_filename(new) == ("snapshot", "10.0.0.1", str(WHEN))
    assert serial_from_filename(new) == "0079"
    assert serial_from_filename("snapshot_10.0.0.1_170000000.json") is None
    with pytest.raises(ValueError):
        details_from_filename("notes.json")


def test_snapshots_are_found_in_the_standard_and_the_old_form(tmp_path):
    for name in (
        "snapshot_10.0.0.1_100000000.json",
        "snapshot_10.0.0.1_0079_200000000.json",
        "snapshot_fw_10.0.0.1_PA-440_0079_20261211T153524Z.json",
        "snapshot_fw_10.0.0.11_PA-440_0079_20261211T153524Z.json",
    ):
        (tmp_path / name).write_text("{}")
    found = actions.snapshot_files_for_device(tmp_path, "10.0.0.1")
    assert [p.name for p in found] == [
        "snapshot_10.0.0.1_100000000.json",
        "snapshot_10.0.0.1_0079_200000000.json",
        "snapshot_fw_10.0.0.1_PA-440_0079_20261211T153524Z.json",
    ]
    assert (
        actions.latest_snapshot_before(tmp_path, "10.0.0.1", 250000000).name
        == "snapshot_10.0.0.1_0079_200000000.json"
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
    assert names[0].startswith("device-state_-_10.0.0.1_-_S9_") and names[0].endswith(
        "Z"
    )
    assert names[1].startswith("readiness_-_10.0.0.1_-_S9_") and names[1].endswith(
        ".json"
    )


def test_a_snapshot_already_compared_after_an_upgrade_is_not_a_baseline(tmp_path):
    snapshots, results = tmp_path / "snapshots", tmp_path / "store"
    snapshots.mkdir(), results.mkdir()
    before = "snapshot_fw_10.0.0.1_PA-440_0079_20261211T100000Z.json"
    after = "snapshot_fw_10.0.0.1_PA-440_0079_20261213T100000Z.json"
    for name in (before, after):
        (snapshots / name).write_text("{}")
    device = ResolvedDevice("10.0.0.1", "u", "p")
    found = lambda: actions.find_baselines([device], snapshots, results)  # noqa: E731
    assert found()["10.0.0.1"].name == after  # nothing was compared yet
    (results / filenames.retype(after, "post-upgrade")).write_text("{}")
    assert (
        found()["10.0.0.1"].name == before
    )  # checking again compares with the pre-upgrade snapshot
