import json

import pytest

from upgrade_assurance_cli.cli import actions, panorama_snapshot as ps, snapshots

DEVICES = {
    "devices": {
        "entry": [
            {"@name": "S1", "serial": "S1", "hostname": "fw1", "ip-address": "10.0.0.1", "model": "PA-440",
             "sw-version": "11.1.4", "connected": "yes",
             "vsys": {"entry": {"@name": "vsys1", "shared-policy-status": "In Sync"}}},
            {"@name": "S2", "serial": "S2", "hostname": "fw2", "ip-address": "10.0.0.2", "model": "PA-440",
             "sw-version": "11.1.4", "connected": "yes", "template-status": "In Sync",
             "vsys": {"entry": {"@name": "vsys1", "shared-policy-status": None}}},
        ]
    }
}  # fmt: skip
COLLECTORS = {
    "log-collector-group": {
        "entry": {
            "@name": "default",
            "log-collector": {
                "entry": [
                    {"serial": "L1", "host-name": "lc1", "connected": "yes", "config-status": "In Sync",
                     "interlc-status": "connected", "logd": "GREEN", "vldmgr": "GREEN", "vlds": "GREEN",
                     "es": "GREEN", "searchengine-status": "Active"}
                ]
            },
        }
    }
}  # fmt: skip
HA = {
    "enabled": "yes",
    "local-info": {"state": "primary-active"},
    "peer-info": {"state": "secondary-passive", "conn-status": "up"},
    "running-sync": "synchronized",
}
LICENSES = {
    "licenses": {
        "entry": [
            {"feature": "Premium", "serial": "P1", "expires": "Never", "expired": "no"}
        ]
    }
}


class Panorama:
    def __init__(self, devices=DEVICES, collectors=COLLECTORS):
        self.answers = {
            "show devices all": devices,
            "show log-collector-group all": collectors,
            "show high-availability state": HA,
            "request license info": LICENSES,
        }

    def op_parser(self, command):
        if command not in self.answers:
            raise RuntimeError("not answered: " + command)
        return self.answers[command]


def test_a_panorama_snapshot_holds_its_five_items_in_the_library_layout():
    taken = ps.capture(Panorama())
    assert list(taken) == [
        "pano_devices",
        "pano_sync",
        "pano_log_collectors",
        "pano_ha",
        "license",
    ]
    assert all(v["state"] is True and v["status"] == "SUCCESS" for v in taken.values())
    assert taken["pano_devices"]["snapshot"]["S1"] == {
        "hostname": "fw1", "ip-address": "10.0.0.1", "model": "PA-440", "sw-version": "11.1.4", "connected": "yes",
    }  # fmt: skip
    assert taken["pano_sync"]["snapshot"]["S1"]["shared-policy-status"] == "In Sync"
    assert taken["pano_sync"]["snapshot"]["S2"]["template-status"] == "In Sync"
    assert taken["pano_log_collectors"]["snapshot"]["L1"]["logd"] == "GREEN"
    assert (
        taken["pano_ha"]["snapshot"]["this Panorama"]["peer-state"]
        == "secondary-passive"
    )
    assert taken["license"]["snapshot"]["Premium"]["expired"] == "no"


def test_an_item_the_panorama_cannot_give_does_not_stop_the_others():
    pano = Panorama()
    del pano.answers["show log-collector-group all"]
    taken = ps.capture(pano)
    assert (
        taken["pano_log_collectors"]["status"] == "ERROR"
        and taken["pano_log_collectors"]["snapshot"] is None
    )
    assert taken["pano_devices"]["status"] == "SUCCESS"


def test_only_the_items_asked_for_are_taken():
    assert list(ps.capture(Panorama(), ["pano_ha", "license"])) == [
        "pano_ha",
        "license",
    ]


def test_a_snapshot_is_recognised_as_a_panoramas():
    assert ps.is_panorama_snapshot(ps.capture(Panorama()))
    assert not ps.is_panorama_snapshot({"license": {}, "arp_table": {}})


def test_the_items_are_in_the_snapshot_catalog_and_are_split_from_the_firewalls():
    for name in ps.PANORAMA_ITEMS:
        assert name in snapshots.BY_NAME
    firewall, panorama = snapshots.split_items(["nics", "license", "pano_devices"])
    assert firewall == ["nics", "license"] and panorama == ["license", "pano_devices"]
    assert "pano_ha" not in [
        i["name"] for i in snapshots.CATALOG
    ]  # not offered for a firewall


def test_a_managed_firewall_that_drops_off_fails_the_post_upgrade_check(tmp_path):
    before = ps.capture(Panorama())
    gone = json.loads(json.dumps(DEVICES))
    gone["devices"]["entry"][0]["connected"] = "no"
    after = ps.capture(Panorama(devices=gone))
    left, right = (
        tmp_path / "snapshot_pano_P1_1700000000.json",
        tmp_path / "snapshot_pano_P1_1700000100.json",
    )
    left.write_text(json.dumps(before))
    right.write_text(json.dumps(after))
    config = snapshots.comparison_config(snapshots.PANORAMA_ITEM_NAMES, None)
    out, _ = actions.compare_snapshot_files(left, right, config, tmp_path / "results")
    result = json.loads(out.read_text())
    assert result["pano_devices"]["passed"] is False
    assert result["pano_ha"]["passed"] is True and result["license"]["passed"] is True
    same, _ = actions.compare_snapshot_files(left, left, config, tmp_path / "results2")
    assert all(v["passed"] for v in json.loads(same.read_text()).values())


def test_a_run_of_firewalls_and_panoramas_compares_each_kind_on_its_own_items(tmp_path):
    taken = ps.capture(Panorama())
    left = tmp_path / "snapshot_pano_P1_1700000000.json"
    left.write_text(json.dumps(taken))
    config = snapshots.comparison_config(
        ["nics", "license", "pano_devices"], None
    )  # both kinds asked for
    out, _ = actions.compare_snapshot_files(left, left, config, tmp_path / "results")
    assert set(json.loads(out.read_text())) == {
        "license",
        "pano_devices",
    }  # `nics` is not a Panorama's
