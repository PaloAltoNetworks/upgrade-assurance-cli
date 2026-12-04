import json

import pytest

from upgrade_assurance_cli.cli.facts import (
    facts_path,
    filter_devices,
    ha_role,
    ha_summary,
    load_facts,
    normalize_ha,
    role_of_state,
    peering_details,
    find_pairs,
    read_ha,
    save_facts,
)
from upgrade_assurance_cli.cli.inventory import ResolvedDevice

ACTIVE = {
    "enabled": "yes",
    "group": {
        "mode": "Active-Passive",
        "running-sync": "synchronized",
        "local-info": {"state": "active"},
        "peer-info": {"state": "passive", "conn-ha1": {"conn-status": "up"}},
    },
}


def test_ha_state_is_read_from_the_devices_answer():
    ha = normalize_ha(ACTIVE)
    assert (ha["role"], ha["state"], ha["peer_state"], ha["sync"], ha["peer_link"]) == (
        "active", "active", "passive", "synchronized", "up",
    )  # fmt: skip
    assert ha_summary(ha) == "HA active, peer passive"
    assert (
        normalize_ha({"result": ACTIVE})["role"] == "active"
    )  # with or without the wrapper


@pytest.mark.parametrize(
    "state, role",
    [
        ("active-primary", "active"), ("active-secondary", "active"), ("passive", "passive"),
        ("non-functional", "attention"), ("suspended", "attention"), ("tentative", "attention"),
    ],
)  # fmt: skip
def test_every_ha_state_falls_into_one_group(state, role):
    result = {"enabled": "yes", "group": {"local-info": {"state": state}}}
    assert normalize_ha(result)["role"] == role


def test_a_firewall_without_ha_is_standalone_and_nonsense_is_unknown():
    assert normalize_ha({"enabled": "no"})["role"] == "standalone"
    assert ha_summary(normalize_ha({"enabled": "no"})) == "no HA"
    assert normalize_ha(None)["role"] == "unknown"
    assert normalize_ha("what")["role"] == "unknown"


def test_reading_the_state_never_raises():
    class Broken:
        def op_parser(self, command):
            raise RuntimeError("the device said no")

    class Good:
        def op_parser(self, command):
            assert command == "show high-availability state"
            return ACTIVE

    assert read_ha(Broken())["role"] == "unknown"
    assert read_ha(Good())["role"] == "active"


def test_facts_are_kept_next_to_the_inventory_and_merged(tmp_path):
    path = facts_path(tmp_path / "inventory.yaml")
    assert path == tmp_path / "inventory.state.json"
    assert load_facts(path) == {}  # nothing known yet
    save_facts(path, {"10.0.0.1": {"ha": {"role": "active"}, "sw_version": "10.2"}})
    save_facts(
        path,
        {
            "10.0.0.1": {"ha": {"role": "passive"}},
            "10.0.0.2": {"ha": {"role": "standalone"}},
        },
    )
    facts = load_facts(path)
    assert (
        ha_role(facts["10.0.0.1"]) == "passive"
        and facts["10.0.0.1"]["sw_version"] == "10.2"
    )
    assert (
        ha_role(facts["10.0.0.2"]) == "standalone"
        and ha_role(facts.get("10.0.0.3")) == "unknown"
    )
    assert path.stat().st_mode & 0o777 == 0o600
    path.write_text("{ not json")
    assert load_facts(path) == {}  # a damaged file just means nothing is known


def test_devices_can_be_filtered_by_ha_group():
    devices = [ResolvedDevice(h, "u", "p") for h in ("a", "b", "c", "d")]
    facts = {
        "a": {"ha": {"role": "active"}},
        "b": {"ha": {"role": "passive"}},
        "c": {"ha": {"role": "passive"}},
    }
    kept, left_out = filter_devices(devices, facts, {"passive"})
    assert [d.hostname for d in kept] == ["b", "c"] and left_out == 2
    kept, _ = filter_devices(devices, facts, {"unknown"})
    assert [d.hostname for d in kept] == ["d"]  # never checked
    assert filter_devices(devices, facts, None) == (devices, 0)
    json.dumps(facts)


def test_the_command_line_can_limit_a_run_to_one_ha_group(tmp_path, monkeypatch):
    from click.exceptions import Exit

    from upgrade_assurance_cli.cli.main import HaRoleEnum, get_devices_from_argument

    inventory = tmp_path / "inventory.yaml"
    inventory.write_text(
        "batches:\n  - name: b\n    user: admin\n    password: %(pw)s\n    hosts: [10.0.0.1, 10.0.0.2, 10.0.0.3]\n"
        % {"pw": "zq7" + "pw"}
    )
    save_facts(
        facts_path(inventory),
        {
            "10.0.0.1": {"ha": {"role": "active"}},
            "10.0.0.2": {"ha": {"role": "passive"}},
        },
    )
    monkeypatch.chdir(tmp_path)
    everyone = get_devices_from_argument(["b"], inventory, None, None)
    assert len(everyone) == 3
    passive = get_devices_from_argument(
        ["b"], inventory, None, None, [HaRoleEnum.passive]
    )
    assert [d.hostname for d in passive] == ["10.0.0.2"]
    unchecked = get_devices_from_argument(
        ["b"], inventory, None, None, [HaRoleEnum.unknown]
    )
    assert [d.hostname for d in unchecked] == ["10.0.0.3"]
    with pytest.raises(Exit):
        get_devices_from_argument(["b"], inventory, None, None, [HaRoleEnum.attention])


def _all(
    group, serial, mgmt, peer_serial=None, peer_mgmt=None, state="active", reason=None
):
    peer = {"state": "unknown" if not peer_serial else "passive"}
    if peer_serial:
        peer.update({"serial": peer_serial, "mgmt-ip": peer_mgmt + "/20"})
    peer["conn-ha1"] = {
        "conn-status": "up" if peer_serial else "down",
        **({"conn-desc": reason} if reason else {}),
    }
    return {
        "group": {
            "group-id": group,
            "local-info": {"state": state, "serial": serial, "mgmt-ip": mgmt + "/20"},
            "peer-info": peer,
        }
    }


def test_peering_details_are_read_from_the_devices_answer():
    details = peering_details(_all(43, "S1", "10.0.0.1", "S2", "10.0.0.2"))
    assert details == {
        "group_id": "43", "serial": "S1", "mgmt_ip": "10.0.0.1",
        "peer_serial": "S2", "peer_mgmt_ip": "10.0.0.2",
    }  # fmt: skip
    never = peering_details(
        _all(43, "S1", "10.0.0.1", reason="Never able to connect to peer")
    )
    assert (
        never["peer_link_reason"] == "Never able to connect to peer"
        and "peer_serial" not in never
    )
    assert peering_details(None) == {}


def test_a_passive_and_an_active_firewall_are_matched_as_peers():
    a = normalize_ha(ACTIVE, _all(43, "S1", "10.0.0.1", "S2", "10.0.0.2"))
    b = normalize_ha(
        {
            "enabled": "yes",
            "group": {
                "local-info": {"state": "passive"},
                "peer-info": {"state": "active"},
            },
        },
        _all(43, "S2", "10.0.0.2", "S1", "10.0.0.1", state="passive"),
    )
    pairs = find_pairs(
        {
            "10.0.0.1": {"ha": a},
            "10.0.0.2": {"ha": b},
            "10.0.0.9": {"ha": {"enabled": False}},
        }
    )
    assert pairs["10.0.0.1"] == {
        "host": "10.0.0.2",
        "serial": "S2",
        "mgmt_ip": "10.0.0.2",
        "confirmed": True,
    }
    assert pairs["10.0.0.2"]["host"] == "10.0.0.1" and pairs["10.0.0.2"]["confirmed"]
    assert "10.0.0.9" not in pairs  # standalone: nobody's peer


def test_pairs_are_found_by_serial_when_the_addresses_differ_and_one_sided_ones_say_so():
    a = {"enabled": True, "serial": "S1", "mgmt_ip": "192.168.1.1", "peer_serial": "S2"}
    b = {
        "enabled": True,
        "serial": "S2",
        "mgmt_ip": "192.168.1.2",
    }  # does not point back yet
    pairs = find_pairs({"fw-a": {"ha": a}, "fw-b": {"ha": b}})
    assert pairs["fw-a"]["host"] == "fw-b" and pairs["fw-a"]["confirmed"] is False
    assert "fw-b" not in pairs  # nothing known about its peer


def test_a_peer_outside_the_inventory_is_still_described():
    a = {
        "enabled": True,
        "serial": "S1",
        "peer_serial": "SX",
        "peer_mgmt_ip": "10.9.9.9",
    }
    pair = find_pairs({"fw-a": {"ha": a}})["fw-a"]
    assert (
        pair["host"] is None
        and pair["serial"] == "SX"
        and pair["mgmt_ip"] == "10.9.9.9"
    )


@pytest.mark.parametrize(
    "state, role",
    [
        ("primary-active", "active"), ("secondary-passive", "passive"), ("primary-suspended", "attention"),
        ("secondary-non-functional", "attention"), ("active-secondary", "active"), ("passive", "passive"),
        ("tentative", "attention"), ("", "attention"),
    ],
)  # fmt: skip
def test_panorama_ha_states_are_read_like_a_firewalls(state, role):
    assert role_of_state(state) == role


def test_a_panoramas_answer_has_no_group_and_is_still_understood():
    answer = {
        "enabled": "yes",
        "local-info": {"state": "primary-active", "mgmt-ip": "10.0.0.11/23"},
        "peer-info": {
            "state": "secondary-passive",
            "mgmt-ip": "10.0.0.12/23",
            "conn-ha1": {"conn-status": "up"},
        },
        "running-sync": "synchronized",
    }
    ha = normalize_ha(answer, answer)
    assert (ha["role"], ha["state"], ha["peer_state"], ha["sync"], ha["peer_link"]) == (
        "active", "primary-active", "secondary-passive", "synchronized", "up",
    )  # fmt: skip
    assert ha["mgmt_ip"] == "10.0.0.11" and ha["peer_mgmt_ip"] == "10.0.0.12"
