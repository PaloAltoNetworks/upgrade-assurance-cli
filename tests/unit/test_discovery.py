import stat
from xml.etree.ElementTree import fromstring

import pytest

from upgrade_assurance_cli.cli import discovery
from upgrade_assurance_cli.cli.discovery import (
    DiscoveredFirewall,
    add_firewalls_to_inventory,
    known_hosts,
    parse_devices_xml,
)
from upgrade_assurance_cli.cli.inventory import InventoryError, load_inventory

DEVICES_XML = """
<response status="success"><result><devices>
  <entry name="0123456789">
    <serial>0123456789</serial><connected>yes</connected><hostname>fw-edge-01</hostname>
    <ip-address>10.1.1.5</ip-address><model>PA-3220</model><sw-version>10.2.4-h2</sw-version>
    <ha><state>active</state></ha>
  </entry>
  <entry name="0000000002">
    <connected>no</connected><hostname>fw-edge-02</hostname><ip-address>10.1.1.6</ip-address>
    <model>PA-3220</model><sw-version>10.2.4-h2</sw-version>
  </entry>
  <entry name="0000000003">
    <connected>yes</connected><hostname></hostname><ip-address>unknown</ip-address><model>PA-VM</model>
  </entry>
</devices></result></response>
"""


def fw(ip, hostname="", serial="S1", model="PA-VM", panorama="pan1"):
    return DiscoveredFirewall(
        serial=serial, ip=ip, hostname=hostname, model=model, panorama=panorama
    )


def test_parse_devices_xml():
    firewalls = parse_devices_xml(fromstring(DEVICES_XML), "pan1.local")

    by_serial = {f.serial: f for f in firewalls}
    one = by_serial["0123456789"]
    assert (one.hostname, one.ip, one.model, one.sw_version) == (
        "fw-edge-01",
        "10.1.1.5",
        "PA-3220",
        "10.2.4-h2",
    )
    assert one.connected and one.ha_state == "active" and one.panorama == "pan1.local"
    assert not by_serial["0000000002"].connected
    assert by_serial["0000000003"].ip == ""  # 'unknown' is treated as no address
    assert one.label == "10.1.1.5 (fw-edge-01)"


def test_parse_devices_xml_without_devices():
    assert parse_devices_xml(fromstring("<response><result/></response>")) == []


EXISTING = """\
# Lab inventory - keep private
panoramas:
  - host: pan1.local        # main Panorama
    user: admin
    password: secret1

batches:
  - name: test_batch
    user: admin
    password: secret2
    hosts:
      - 192.0.2.10       # main firewall
      - host: 192.0.2.11
        password: other
"""


def _file(tmp_path, text=EXISTING):
    fp = tmp_path / "inv.yaml"
    fp.write_text(text)
    fp.chmod(0o600)
    return fp


def test_new_batch_is_appended_to_the_tail_and_the_rest_is_untouched(tmp_path):
    fp = _file(tmp_path)
    result = add_firewalls_to_inventory(
        fp, [fw("10.1.1.5", "fw-edge-01", "0123456789", "PA-3220"), fw("10.1.1.6", "fw-edge-02")],
        "pan1_firewalls", "fwadmin", None, "FW_PASSWORD",
    )  # fmt: skip

    text = fp.read_text()
    assert text.startswith(
        EXISTING.rstrip("\n")
    )  # everything before is byte-for-byte what it was
    assert (
        "# main Panorama" in text
        and "# main firewall" in text
        and "# Lab inventory" in text
    )
    assert [f.ip for f in result.added] == ["10.1.1.5", "10.1.1.6"]

    inventory = load_inventory(fp)
    batch = inventory.get_batch("pan1_firewalls")
    assert (batch.user, batch.password_env) == ("fwadmin", "FW_PASSWORD")
    entries = batch.host_entries()
    assert [(e.host, e.name) for e in entries] == [
        ("10.1.1.5", "fw-edge-01"),
        ("10.1.1.6", "fw-edge-02"),
    ]
    assert (entries[0].serial, entries[0].model) == ("0123456789", "PA-3220")


def test_multiple_panoramas_each_append_their_own_batch(tmp_path):
    fp = _file(tmp_path)
    add_firewalls_to_inventory(
        fp, [fw("10.1.1.5", "a", panorama="pan1")], "pan1_firewalls"
    )
    add_firewalls_to_inventory(
        fp, [fw("10.2.2.5", "b", "S2", panorama="pan2")], "pan2_firewalls"
    )

    inventory = load_inventory(fp)
    assert [b.name for b in inventory.batches] == [
        "test_batch",
        "pan1_firewalls",
        "pan2_firewalls",
    ]
    assert inventory.host_names() == {"10.1.1.5": "a", "10.2.2.5": "b"}


def test_firewalls_are_added_to_an_existing_batch(tmp_path):
    fp = _file(tmp_path)
    add_firewalls_to_inventory(fp, [fw("10.9.9.9", "new-fw")], "test_batch")

    batch = load_inventory(fp).get_batch("test_batch")
    assert [e.host for e in batch.host_entries()] == [
        "192.0.2.10",
        "192.0.2.11",
        "10.9.9.9",
    ]
    assert batch.password == "secret2"  # the batch's login is untouched


def test_existing_entries_are_not_duplicated_but_get_their_hostname_filled_in(tmp_path):
    fp = _file(tmp_path)
    result = add_firewalls_to_inventory(
        fp,
        [
            fw("192.0.2.10", "fw-1", "S9", "PA-440"),
            fw("192.0.2.11", "fw-2"),
        ],
        "unused",
    )

    assert result.added == []
    assert {f.ip for f in result.updated} == {"192.0.2.10", "192.0.2.11"}
    text = fp.read_text()
    assert "# main firewall" in text and text.count("192.0.2.10") == 1
    inventory = load_inventory(fp)
    assert inventory.host_names() == {
        "192.0.2.10": "fw-1",
        "192.0.2.11": "fw-2",
    }
    assert inventory.get_batch("unused") is None  # no empty batch is created
    assert inventory.get_batch("test_batch").host_entries()[1].password == "other"

    again = add_firewalls_to_inventory(fp, [fw("192.0.2.10", "fw-1")], "unused")
    assert again.updated == [] and again.skipped[0][1] == "already in the inventory"


def test_an_existing_hostname_is_never_overwritten(tmp_path):
    fp = _file(
        tmp_path,
        EXISTING.replace(
            "      - 192.0.2.10       # main firewall\n",
            "      - host: 192.0.2.10\n        name: my-own-name\n",
        ),
    )
    add_firewalls_to_inventory(fp, [fw("192.0.2.10", "panorama-says-this")], "x")

    assert load_inventory(fp).host_names()["192.0.2.10"] == "my-own-name"


def test_firewalls_without_an_address_or_listed_twice_are_skipped(tmp_path):
    fp = _file(tmp_path)
    result = add_firewalls_to_inventory(
        fp, [fw(""), fw("10.5.5.5"), fw("10.5.5.5")], "b"
    )

    assert [f.ip for f in result.added] == ["10.5.5.5"]
    assert [reason for _, reason in result.skipped] == [
        "no management IP known to Panorama",
        "listed twice",
    ]


def test_a_new_inventory_file_is_created_private(tmp_path):
    fp = tmp_path / "new.yaml"
    add_firewalls_to_inventory(fp, [fw("10.1.1.1", "a")], "b", "u", "p")

    assert stat.S_IMODE(fp.stat().st_mode) == 0o600
    assert load_inventory(fp).get_batch("b").host_entries()[0].name == "a"


def test_backup_is_kept_and_permissions_preserved(tmp_path):
    fp = _file(tmp_path)
    fp.chmod(0o640)
    result = add_firewalls_to_inventory(fp, [fw("10.1.1.1")], "b")

    assert result.backup.read_text() == EXISTING
    assert stat.S_IMODE(fp.stat().st_mode) == 0o640


def test_nothing_is_written_when_there_is_nothing_to_change(tmp_path):
    fp = _file(tmp_path)
    result = add_firewalls_to_inventory(fp, [fw("")], "b")

    assert fp.read_text() == EXISTING and result.backup is None
    assert not fp.with_name("inv.yaml.bak").exists()


def test_an_invalid_result_is_rolled_back(tmp_path, monkeypatch):
    fp = _file(tmp_path)

    def broken(path):
        raise InventoryError("simulated problem")

    monkeypatch.setattr(discovery, "load_inventory", broken)
    with pytest.raises(InventoryError, match="left as it was"):
        add_firewalls_to_inventory(fp, [fw("10.1.1.1")], "b")

    assert fp.read_text() == EXISTING


def test_a_file_that_is_not_an_inventory_is_refused_untouched(tmp_path):
    fp = _file(tmp_path, "- just\n- a list\n")
    with pytest.raises(InventoryError):
        add_firewalls_to_inventory(fp, [fw("10.1.1.1")], "b")
    assert fp.read_text() == "- just\n- a list\n"


def test_known_hosts_lists_everything_with_names(tmp_path):
    fp = _file(tmp_path)
    add_firewalls_to_inventory(fp, [fw("10.1.1.5", "fw-a")], "b")

    known = known_hosts(load_inventory(fp))
    assert known["10.1.1.5"] == "fw-a"
    assert known["pan1.local"] is None and "192.0.2.10" in known
    assert known_hosts(None) == {}


def test_find_existing_matches_by_address_and_serial_but_never_by_hostname(tmp_path):
    from upgrade_assurance_cli.cli.discovery import find_existing

    fp = _file(
        tmp_path,
        EXISTING.replace(
            "      - 192.0.2.10       # main firewall\n",
            "      - host: 192.0.2.10\n        name: PA-VM\n        serial: S-MAIN\n",
        ),
    )
    inventory = load_inventory(fp)

    (by_address,) = find_existing(inventory, fw("192.0.2.10", "whatever", "S-X"))
    assert (by_address.matched_by, by_address.batch, by_address.where) == (
        "address",
        "test_batch",
        "batch 'test_batch'",
    )

    (by_serial,) = find_existing(inventory, fw("10.99.99.99", "whatever", "S-MAIN"))
    assert (by_serial.matched_by, by_serial.host) == ("serial", "192.0.2.10")

    assert (
        find_existing(inventory, fw("10.99.99.99", "PA-VM", "S-NEW")) == []
    )  # same hostname is not a match
    assert find_existing(None, fw("10.1.1.1")) == []
    assert by_address.missing_for(
        fw("192.0.2.10", "PA-VM", "S-MAIN", model="PA-440")
    ) == ["model"]


def test_existing_policy_also_add_puts_the_firewall_in_both_batches(tmp_path):
    fp = _file(tmp_path)
    result = add_firewalls_to_inventory(
        fp, [fw("192.0.2.10", "fw-1", "S9")], "second", existing="also_add"
    )

    inventory = load_inventory(fp)
    assert [e.host for e in inventory.get_batch("second").host_entries()] == [
        "192.0.2.10"
    ]
    assert (
        inventory.get_batch("test_batch").host_entries()[0].name == "fw-1"
    )  # updated where it was
    assert [f.ip for f in result.also_added] == ["192.0.2.10"]
    assert result.where_updated["192.0.2.10"] == ["batch 'test_batch'"]


def test_existing_policy_also_add_does_not_duplicate_inside_the_target_batch(tmp_path):
    fp = _file(tmp_path)
    add_firewalls_to_inventory(
        fp, [fw("192.0.2.10", "fw-1", "S9")], "test_batch", existing="also_add"
    )

    hosts = [e.host for e in load_inventory(fp).get_batch("test_batch").host_entries()]
    assert hosts.count("192.0.2.10") == 1


def test_existing_policy_skip_leaves_matching_firewalls_alone(tmp_path):
    fp = _file(tmp_path)
    result = add_firewalls_to_inventory(
        fp,
        [fw("192.0.2.10", "fw-1", "S9"), fw("10.7.7.7", "new")],
        "second",
        existing="skip",
    )

    inventory = load_inventory(fp)
    assert inventory.host_names() == {"10.7.7.7": "new"}
    assert [f.ip for f in result.added] == ["10.7.7.7"]
    assert "left as it is" in result.skipped[0][1]


def test_details_are_filled_in_everywhere_a_firewall_is_listed(tmp_path):
    text = EXISTING + """  - name: second_batch
    hosts:
      - 192.0.2.10
"""
    fp = _file(tmp_path, text)
    result = add_firewalls_to_inventory(fp, [fw("192.0.2.10", "fw-1", "S9")], "unused")

    inventory = load_inventory(fp)
    assert [e.name for e in inventory.get_batch("test_batch").host_entries()][:1] == [
        "fw-1"
    ]
    assert inventory.get_batch("second_batch").host_entries()[0].name == "fw-1"
    assert result.where_updated["192.0.2.10"] == [
        "batch 'test_batch'",
        "batch 'second_batch'",
    ]


def test_what_a_device_reports_replaces_a_changed_hostname_serial_and_model(tmp_path):
    fp = tmp_path / "inventory.yaml"
    fp.write_text(
        "firewalls:\n"
        "  - host: 192.0.2.1\n    name: old\n    serial: S-OLD\n    model: PA-440\n"
        "  - host: 192.0.2.2\n    name: other\n    serial: S-NEW\n"
    )
    result = discovery.fill_details(
        fp, {"192.0.2.1": {"name": "new", "serial": "S-NEW", "model": "PA-460"}}
    )
    entries = {e.host: e for e in load_inventory(fp).firewalls}
    one, other = entries["192.0.2.1"], entries["192.0.2.2"]
    assert (one.name, one.serial, one.model) == ("new", "S-NEW", "PA-460")
    assert (other.name, other.serial) == ("other", "S-NEW")  # matched by address only
    assert {c[0] for c in result.changes["192.0.2.1"]} == {"name", "serial", "model"}
    again = discovery.fill_details(
        fp, {"192.0.2.1": {"name": "new", "serial": "S-NEW", "model": "PA-460"}}
    )
    assert not again.updated and not again.changes
