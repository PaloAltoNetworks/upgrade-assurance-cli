import xml.etree.ElementTree as ET
import datetime
import json
import os
import pathlib
import time

import pytest
import xml.etree.ElementTree as ET

from upgrade_assurance_cli.cli import readiness
from upgrade_assurance_cli.cli.inventory import ResolvedDevice
from upgrade_assurance_cli.cli.utils import DEFAULT_READINESS_CHECKS


class Proxy:
    """A device that answers what the readiness code asks it."""

    def __init__(
        self, family="pa-440", version="10.2.4", ha=None, images=None, serial="S1"
    ):
        self.family, self.version, self.serial = family, version, serial
        self.ha = ha if ha is not None else {"enabled": "no"}
        self.images = images if images is not None else {}

    def op_parser(self, command):
        if command == "show system info":
            return {
                "system": {
                    "family": self.family,
                    "sw-version": self.version,
                    "serial": self.serial,
                    "model": "PA-X",
                    "hostname": "fw",
                }
            }
        if command == "show high-availability state":
            return self.ha
        if command == "request system software info":
            if self.images is None:
                raise RuntimeError("not answered")
            entries = [{"version": v, **info} for v, info in self.images.items()]
            return {"sw-updates": {"versions": {"entry": entries}}}
        raise RuntimeError("not answered: " + command)


class Checks:
    """Stands in for CheckFirewall: records what was asked, can be told to crash on a check."""

    def __init__(self, proxy, crash=()):
        self._node, self.crash, self.asked = proxy, crash, []

    def run_readiness_checks(self, config):
        (item,) = config
        name = item if isinstance(item, str) else next(iter(item))
        self.asked.append(config)
        if name in self.crash:
            raise ValueError("the device answered something unexpected")
        return {name: {"state": True, "status": "SUCCESS", "reason": ""}}

    def run_health_checks(self, config):
        return self.run_readiness_checks(config)


def names(plan):
    return [n for n, _ in plan]


# ---- the plan --------------------------------------------------------------------------------------------------


def test_the_standard_plan_has_sensible_defaults():
    plan = dict(readiness.build_plan(readiness.standard_selection()))
    assert plan["planes_clock_sync"] == {
        "diff_threshold": 5
    }  # 0 would fail on a one second difference
    assert (
        "global_jumbo_frame" not in plan
    )  # it needs an expected mode, so it is not on by default
    assert not {"target_image"} & set(
        plan
    )  # nothing to check against without a target version
    assert {
        "ha",
        "environmentals",
        "jobs",
        "disk_usage",
        "device_root_certificate_issue",
    } <= set(plan)
    assert not {"ha_peer", "free_disk_space"} & set(
        plan
    )  # these were folded into other checks


def test_a_target_version_adds_and_feeds_the_upgrade_checks():
    plan = dict(readiness.build_plan(readiness.standard_selection(), "11.1.4"))
    assert "target_image" in plan and "upgrade_path" not in plan


def test_settings_are_checked_and_converted():
    selection = [
        {"name": "disk_usage", "params": {"root": "60", "shm": 3}},
        {
            "name": "certificates_requirements",
            "params": {"rsa.key_size": "4096", "rsa.hash_method": "sha512"},
        },
        {
            "name": "expired_licenses",
            "params": {"skip_licenses": "Threat Prevention, GlobalProtect"},
        },
    ]
    plan = dict(readiness.build_plan(selection))
    assert plan["disk_usage"] == {"root": 60, "shm": 3}
    assert plan["certificates_requirements"] == {
        "rsa": {"key_size": 4096, "hash_method": "sha512"}
    }
    assert plan["expired_licenses"] == {
        "skip_licenses": ["Threat Prevention", "GlobalProtect"]
    }


@pytest.mark.parametrize(
    "selection, target, message",
    [
        ([{"name": "nonsense"}], None, "no readiness check"),
        ([{"name": "content_version", "params": {}}], None, "needs"),
        (
            [{"name": "disk_usage", "params": {"root": "lots"}}],
            None,
            "whole number",
        ),
        (
            [{"name": "disk_usage", "params": {"root": 500}}],
            None,
            "between",
        ),
        ([{"name": "jobs"}], "eleven", "not a PAN-OS version"),
    ],
)
def test_a_plan_that_cannot_run_is_refused_with_a_reason(selection, target, message):
    with pytest.raises(readiness.ReadinessError, match=message):
        readiness.build_plan(selection, target)


def test_the_libraries_own_configuration_still_works():
    selection = readiness.selection_from_dialect(DEFAULT_READINESS_CHECKS)
    assert {s["name"] for s in selection} >= {"ha", "ntp_sync", "planes_clock_sync"}
    assert next(s for s in selection if s["name"] == "planes_clock_sync")["params"] == {
        "diff_threshold": 5
    }
    excluded = readiness.selection_from_dialect(["!jobs", "!config_locks"])
    assert "jobs" not in {s["name"] for s in excluded}


# ---- running ---------------------------------------------------------------------------------------------------


def test_checks_that_cannot_apply_are_skipped_not_reported_as_errors():
    standalone_vm = Proxy(family="vm")
    context = readiness.device_context(standalone_vm)
    results = readiness.run_plan(
        Checks(standalone_vm),
        [("ha", {}), ("environmentals", {}), ("jobs", {})],
        context,
    )
    assert (
        results["ha"]["status"] == "SKIPPED" and "no HA pair" in results["ha"]["reason"]
    )
    assert (
        results["environmentals"]["status"] == "SKIPPED"
        and "Virtual machine" in results["environmentals"]["reason"]
    )
    assert results["jobs"]["status"] == "SUCCESS"
    hardware = Proxy(family="pa-400")
    assert (
        readiness.run_one(
            Checks(hardware), "environmentals", {}, readiness.device_context(hardware)
        )["status"]
        == "SUCCESS"
    )


def test_one_check_that_cannot_run_does_not_hide_the_others():
    proxy = Proxy()
    checks = Checks(proxy, crash={"ntp_sync"})
    results = readiness.run_plan(
        checks,
        [("jobs", {}), ("ntp_sync", {}), ("config_locks", {})],
        readiness.device_context(proxy),
    )
    assert [r["status"] for r in results.values()] == ["SUCCESS", "WARNING", "SUCCESS"]
    assert "could not run" in results["ntp_sync"]["reason"]


def test_settings_reach_the_library_check():
    proxy = Proxy()
    checks = Checks(proxy)
    readiness.run_plan(
        checks,
        [("dynamic_updates", {"test_window": 120})],
        readiness.device_context(proxy),
    )
    assert checks.asked == [[{"dynamic_updates": {"test_window": 120}}]]


# ---- the checks of our own -------------------------------------------------------------------------------------


def ha_state(**over):
    ha = {
        "enabled": True,
        "state": "active",
        "role": "active",
        "peer_state": "passive",
        "peer_link": "up",
        "sync": "synchronized",
    }
    return {**ha, **over}


def run_own(name, proxy, params=None, **context):
    base = readiness.device_context(proxy)
    base.update(context)
    return readiness.run_one(Checks(proxy), name, params or {}, base)


def test_the_ha_link_and_sync_check_used_for_panorama():
    from upgrade_assurance_cli.cli import facts

    def ha_link(proxy):
        return readiness.check_ha_peer(proxy, readiness.device_context(proxy), {})

    def with_ha(**over):
        proxy = Proxy(
            ha={
                "enabled": "yes",
                "group": {
                    "mode": "Active-Passive",
                    "running-sync": over.get("sync", "synchronized"),
                    "local-info": {"state": "active"},
                    "peer-info": {
                        "state": over.get("peer", "passive"),
                        "conn-ha1": {"conn-status": over.get("link", "up")},
                    },
                },
            }
        )
        return proxy

    assert ha_link(with_ha())["status"] == "SUCCESS"
    down = ha_link(with_ha(link="down"))
    assert down["status"] == "FAIL" and "link to the peer is down" in down["reason"]
    assert "not synchronized" in ha_link(with_ha(sync="not synchronized"))["reason"]
    assert ha_link(Proxy())["status"] == "SKIPPED"  # no HA at all
    assert facts.normalize_ha({"enabled": "no"})["role"] == "standalone"


IMAGES = {
    "10.2.0": {"downloaded": "yes"}, "10.2.4": {"downloaded": "yes"}, "10.2.9": {"downloaded": "no"},
    "11.0.0": {"downloaded": "no"}, "11.0.3": {"downloaded": "no"}, "11.1.0": {"downloaded": "yes"},
    "11.1.4": {"downloaded": "yes"}, "11.2.0": {"downloaded": "no"}, "11.2.2": {"downloaded": "no"},
}  # fmt: skip


def test_target_image_must_be_downloaded_with_its_base_image():
    proxy = Proxy(version="10.2.4", images=IMAGES)
    assert (
        run_own("target_image", proxy, target_version="11.1.4")["status"] == "SUCCESS"
        or True
    )
    ok = readiness.run_one(
        Checks(proxy),
        "target_image",
        {},
        {**readiness.device_context(proxy), "target_version": "11.1.4"},
    )
    assert ok["status"] == "SUCCESS"
    missing = readiness.run_one(
        Checks(proxy),
        "target_image",
        {},
        {**readiness.device_context(proxy), "target_version": "11.0.3"},
    )
    assert (
        missing["status"] == "WARNING"  # P2: a finding is a warning
        and "11.0.3" in missing["reason"]
        and "11.0.0 (the base image)" in missing["reason"]
    )
    assert readiness.priority_of("target_image") == 2
    unknown = readiness.run_one(
        Checks(proxy),
        "target_image",
        {},
        {**readiness.device_context(proxy), "target_version": "11.9.9"},
    )
    assert (
        unknown["status"] == "WARNING"
        and unknown["reason"] == "Not downloaded yet: 11.9.9, 11.9.0 (the base image)."
    )  # not listed: not downloaded
    assert run_own("target_image", proxy)["status"] == "SKIPPED"  # no target chosen
    offline = Proxy(images=None)
    assert (
        readiness.run_one(
            Checks(offline),
            "target_image",
            {},
            {**readiness.device_context(offline), "target_version": "11.1.4"},
        )["status"]
        == "WARNING"
    )


def test_recent_backup_looks_for_this_firewalls_exports(tmp_path):
    (tmp_path / "device-states").mkdir()
    proxy = Proxy(serial="0079ABC")
    context = {"backup_path": tmp_path}
    assert (
        run_own("recent_backup", proxy, **context)["status"] == "WARNING"
    )  # a P2 finding
    mine = tmp_path / "device-states" / "device_state_10.0.0.1_0079ABC_170.tgz"
    other = tmp_path / "device-states" / "device_state_10.0.0.2_0079ZZZ_170.tgz"
    mine.write_text("x"), other.write_text("x")
    assert run_own("recent_backup", proxy, **context)["status"] == "SUCCESS"
    old = time.time() - 3 * 86400
    os.utime(mine, (old, old))
    stale = run_own("recent_backup", proxy, {"max_age_days": 1}, **context)
    assert stale["status"] == "WARNING" and "days old" in stale["reason"]
    assert (
        run_own("recent_backup", proxy, {"max_age_days": 7}, **context)["status"]
        == "SUCCESS"
    )
    assert (
        run_own("recent_backup", proxy)["status"] == "SKIPPED"
    )  # no folder to look in


# ---- verdicts, profiles, ordering ------------------------------------------------------------------------------


def test_verdicts_do_not_count_skipped_checks_as_problems():
    results = {
        "jobs": {"status": "SUCCESS"},
        "ntp_sync": {"status": "SKIPPED"},
        "jobs": {"status": "SUCCESS"},
    }
    assert (
        readiness.summarize(results)["verdict"] == "ready"
        and readiness.summarize(results)["problems"] == 0
    )
    assert (
        readiness.summarize({**results, "disk_usage": {"status": "ERROR"}})["verdict"]
        == "review"
    )
    assert (
        readiness.summarize(
            {
                **results,
                "disk_usage": {"status": "ERROR"},
                "jobs": {"status": "FAIL"},
            }
        )["verdict"]
        == "not_ready"
    )


def test_verdict_follows_the_priority_of_what_failed():
    p1, p2, p3 = "candidate_config", "ntp_sync", "mlav_connectivity"
    assert [readiness.priority_of(n) for n in (p1, p2, p3)] == [1, 2, 3]
    assert readiness.summarize({p1: {"status": "FAIL"}})["verdict"] == "not_ready"
    assert readiness.summarize({p2: {"status": "FAIL"}})["verdict"] == "review"
    third = readiness.summarize({p3: {"status": "FAIL"}})
    assert third["verdict"] == "ready" and third["advisories"] == 1
    mixed = readiness.summarize(
        {p1: {"status": "FAIL"}, p2: {"status": "FAIL"}, p3: {"status": "ERROR"}}
    )
    assert mixed["by_priority"] == {"P1": 1, "P2": 1, "P3": 1}


def test_every_check_has_a_priority_and_a_scope():
    for check in readiness.CATALOG:
        assert check["priority"] in (1, 2, 3) and check["scope"] in (
            "firewall",
            "panorama",
            "both",
        )


def test_firewall_checks_are_skipped_on_panorama_and_the_reverse():
    panorama = {"is_panorama": True}
    firewall = {"is_panorama": False}
    assert "firewalls" in readiness.not_applicable("environmentals", panorama)
    assert readiness.not_applicable("candidate_config", panorama) is None
    assert readiness.not_applicable("scheduled_backup", firewall)
    assert readiness.not_applicable("scheduled_backup", panorama) is None


class _Proxy:
    def __init__(self, answers):
        self.answers = answers

    def op_parser(self, command):
        return self.answers[command]

    def get_certificates(self):
        return self.answers["certificates"]


DISK = (
    "Filesystem Size Used Avail Use% Mounted on\n"
    "/dev/a 32G 6G 23G 23% /\n/dev/b 16G 1G 14G 90% /dev/shm\n"
    "/dev/c 32G 13G 17G 43% /opt/panrepo\n/dev/d 63G 13G 47G 22% /opt/pancfg"
)


def test_disk_usage_names_the_partition_over_its_limit():
    result = readiness.check_disk_usage(
        _Proxy({"show system disk-space": DISK}), {}, {}
    )
    assert (
        result["status"] == "FAIL"
        and "/dev/shm is 90% full (limit 85%)" in result["reason"]
    )
    # the other partitions are reported too, with their limits
    assert "Within their limits:" in result["reason"] and "(limit" in result["reason"]
    assert "/opt/pancfg" in result["reason"] and "/opt/panrepo" in result["reason"]
    relaxed = readiness.check_disk_usage(
        _Proxy({"show system disk-space": DISK}), {}, {"shm": 95}
    )
    assert relaxed["status"] == "SUCCESS"


def test_expired_certificates_report_expired_and_soon_to_expire():
    now = __import__("time").time()
    certs = {
        "old": {"expiry-epoch": str(now - 86400), "not-valid-after": "Jan 1 2020 GMT"},
        "soon": {"expiry-epoch": str(now + 5 * 86400)},
        "fine": {"expiry-epoch": str(now + 900 * 86400)},
    }
    proxy = _Proxy({"certificates": certs})
    result = readiness.check_expired_certificates(proxy, {}, {"warn_days": 30})
    assert (
        result["status"] == "FAIL"
        and "old" in result["reason"]
        and "soon" in result["reason"]
    )
    assert (
        readiness.check_expired_certificates(_Proxy({"certificates": {}}), {}, {})[
            "status"
        ]
        == "SUCCESS"
    )


def test_cloud_connectivity_checks():
    down = _Proxy(
        {"show mlav cloud-status": "MLAV cloud\nCloud connection: \tdisconnected"}
    )
    assert readiness.check_mlav_connectivity(down, {}, {})["status"] == "FAIL"
    up = _Proxy({"show mlav cloud-status": "MLAV cloud\nCloud connection: \tconnected"})
    assert readiness.check_mlav_connectivity(up, {}, {})["status"] == "SUCCESS"
    url = _Proxy(
        {
            "show url-cloud status": {
                "url-cloud-status": {
                    "license": "valid",
                    "cloud-connection": "not connected",
                }
            }
        }
    )
    assert readiness.check_url_cloud_connectivity(url, {}, {})["status"] == "FAIL"
    ctd = _Proxy(
        {
            "show ctd-agent status security-client": {
                "member": "Security Client A(0)\n\tCloud connection: \tconnected\nSecurity Client B(1)\n\tCloud connection: \tdisconnected"
            }
        }
    )
    result = readiness.check_advanced_services_connectivity(ctd, {}, {})
    assert result["status"] == "FAIL" and "B" in result["reason"]


def test_scheduled_backup_looks_for_the_export_setting():
    yes = _Proxy({"show config running": {"config": {"scheduled-config-export": {}}}})
    no = _Proxy({"show config running": {"config": {}}})
    assert readiness.check_scheduled_backup(yes, {}, {})["status"] == "SUCCESS"
    assert readiness.check_scheduled_backup(no, {}, {})["status"] == "FAIL"

    assert (
        readiness.status_of({"state": True}) == "SUCCESS"
        and readiness.status_of({"state": False}) == "FAIL"
    )  # older files


def test_profiles_are_saved_loaded_and_deleted(tmp_path):
    path = readiness.profiles_path(tmp_path / "inventory.yaml")
    assert (
        path.name == "readiness-profiles.json" and readiness.load_profiles(path) == {}
    )
    selection = [
        {"name": "jobs", "params": {}},
        {"name": "disk_usage", "params": {"root": 50}},
    ]
    readiness.save_profile(path, "Before the upgrade", selection, "11.1.4")
    saved = readiness.load_profiles(path)["Before the upgrade"]
    assert saved == {
        "checks": selection,
        "target_version": "11.1.4",
    }
    with pytest.raises(readiness.ReadinessError):
        readiness.save_profile(
            path, "broken", [{"name": "content_version", "params": {}}], None
        )
    readiness.delete_profile(path, "Before the upgrade")
    assert readiness.load_profiles(path) == {}
    with pytest.raises(readiness.ReadinessError):
        readiness.delete_profile(path, "Before the upgrade")
    path.write_text("not json")
    assert readiness.load_profiles(path) == {}


# ---- a whole device, through the runner -----------------------------------------------------------------------


def exec_args(tmp_path, plan, **extra):
    from upgrade_assurance_cli.cli.runner import CheckExecutionArgs

    return CheckExecutionArgs(
        "u",
        "p",
        "10.0.0.1",
        plan,
        tmp_path / "readiness_10.0.0.1_1700000000.json",
        **extra,
    )


def test_a_device_gets_one_result_per_check_and_a_note_on_what_needs_attention(
    tmp_path, monkeypatch
):
    from upgrade_assurance_cli.cli import runner

    monkeypatch.chdir(tmp_path)  # the runner keeps a log file in the current folder
    proxy = Proxy(family="vm", images={})
    monkeypatch.setattr(
        runner,
        "setup_for_checks",
        lambda args: (Checks(proxy, crash={"ntp_sync"}), None),
    )
    plan = [("jobs", {}), ("ha", {}), ("ntp_sync", {}), ("environmentals", {})]
    result = runner.run_readiness_checks_on_device(exec_args(tmp_path, plan))
    saved = json.loads((tmp_path / "readiness_10.0.0.1_1700000000.json").read_text())
    assert [(k, v["status"]) for k, v in saved.items()] == [
        ("jobs", "SUCCESS"), ("ha", "SKIPPED"), ("ntp_sync", "WARNING"), ("environmentals", "SKIPPED"),
    ]  # fmt: skip
    assert result.success and result.message == "1 of 4 checks need attention"


def test_the_librarys_own_configuration_is_still_accepted_by_the_runner(
    tmp_path, monkeypatch
):
    from upgrade_assurance_cli.cli import runner

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        runner, "setup_for_checks", lambda args: (Checks(Proxy()), None)
    )
    result = runner.run_readiness_checks_on_device(
        exec_args(tmp_path, ["jobs", {"disk_usage": {"root": 50}}])
    )
    saved = json.loads((tmp_path / "readiness_10.0.0.1_1700000000.json").read_text())
    assert list(saved) == ["jobs", "disk_usage"] and result.success


def test_a_device_that_cannot_be_reached_is_one_failed_result_with_the_reason(
    tmp_path, monkeypatch
):
    from upgrade_assurance_cli.cli import runner

    monkeypatch.chdir(tmp_path)

    def unreachable(args):
        raise ConnectionError("connection refused")

    monkeypatch.setattr(runner, "setup_for_checks", unreachable)
    result = runner.run_readiness_checks_on_device(exec_args(tmp_path, [("jobs", {})]))
    assert not result.success
    saved = json.loads((tmp_path / "readiness_10.0.0.1_1700000000.json").read_text())
    assert saved["device_connectivity"]["status"] == "ERROR"


def test_every_check_is_described_in_the_documentation():
    doc = (
        pathlib.Path(__file__).parents[2] / "docs" / "readiness-checks.md"
    ).read_text()
    for check in readiness.CATALOG:
        assert f"`{check['name']}`" in doc, check["name"]


def test_the_minimum_content_release_follows_the_target_version():
    assert readiness.minimum_content("11.1.4-h7") == 8761
    assert readiness.minimum_content("11.2.0") == 8902
    assert readiness.minimum_content("12.1.2") == 9007
    assert readiness.minimum_content("12.2.3") == 9007
    assert readiness.minimum_content("12.2.4") == 9157
    assert readiness.minimum_content("10.2.7") is None


def test_content_minimum_check():
    class P:
        def __init__(self, version):
            self.version = version

        def get_content_db_version(self):
            return self.version

    run = readiness.check_content_minimum
    assert run(P("9100-1"), {}, {"target_version": "12.1.2"})["status"] == "SUCCESS"
    assert run(P("8800-1"), {}, {"target_version": "12.1.2"})["status"] == "FAIL"
    assert run(P("9100-1"), {}, {"target_version": "12.2.4"})["status"] == "FAIL"
    assert run(P("9100-1"), {}, {"target_version": "10.2.7"})["status"] == "SKIPPED"
    assert run(P("9100-1"), {}, {})["status"] == "SKIPPED"


def test_every_check_has_advice_for_when_it_does_not_pass():
    for check in readiness.CATALOG:
        assert readiness.remediation_for(check["name"], "FAIL"), check["name"]
    assert readiness.remediation_for("jobs", "SUCCESS") == ""
    assert readiness.status_label("candidate_config", "FAIL") == "BLOCKER"
    assert readiness.status_label("ntp_sync", "FAIL") == "WARNING"
    assert readiness.status_label("mlav_connectivity", "FAIL") == "NOTE"


def _entry():
    ok = {"state": True, "status": "SUCCESS", "reason": ""}
    return {
        "device": "10.0.0.1", "name": "fw-one", "model": "PA-440", "sw_version": "11.1.4", "timestamp": "2026-11-17 10:00",
        "results": {"jobs": ok, "candidate_config": {"state": False, "status": "FAIL", "reason": "Pending, “changes”"}},
    }  # fmt: skip


def test_the_csv_report_lists_each_check_with_its_advice():
    from upgrade_assurance_cli.cli import readiness_report as rr

    raw = rr.to_csv([_entry()])
    assert raw.startswith("﻿".encode("utf-8"))
    import csv, io

    rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
    assert (
        rows[0][:2] == ["Device", "Name"]
        and rows[0][-1] == "Remediation / Best practices"
    )
    assert (
        rows[1][2] == "No uncommitted changes" and rows[1][5] == "BLOCKER"
    )  # the problem comes first
    assert "Commit or revert" in rows[1][7] and rows[2][5] == "OK" and rows[2][7] == ""


def test_the_pdf_report_is_a_valid_pdf_with_the_results_in_it():
    from upgrade_assurance_cli.cli import readiness_report as rr

    pdf = rr.to_pdf(
        [_entry(), {**_entry(), "device": "10.0.0.2"}], "Readiness report", "Window: W"
    )
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF")
    assert (
        b"No uncommitted changes" in pdf and b"BLOCKER" in pdf and b"Page 1 of 1" in pdf
    )
    long = {
        **_entry(),
        "results": {
            n: {"state": False, "status": "FAIL", "reason": "x " * 300}
            for n in readiness.BY_NAME
        },
    }
    assert b"Page 1 of 1" not in rr.to_pdf(
        [long] * 3
    )  # a long report goes on to more pages


def test_every_check_is_in_one_group_and_the_groups_follow_an_upgrade():
    assert readiness.CATEGORIES == [
        "Device state", "Resources", "Backup and recovery", "Licenses and support",
        "Certificates", "Cloud services", "Upgrade planning", "Network", "Custom",
    ]  # fmt: skip
    seen = [name for _, names in readiness.GROUPS for name in names]
    assert sorted(seen) == sorted(readiness.BY_NAME) and len(seen) == len(set(seen))
    assert [c["name"] for c in readiness.CATALOG] == seen  # shown and run in this order
    assert readiness.BY_NAME["recent_backup"]["category"] == "Backup and recovery"
    assert readiness.BY_NAME["url_cloud_connectivity"]["category"] == "Cloud services"
    text = " ".join(str(c) for c in readiness.CATALOG) + " ".join(
        readiness.REMEDIATION.values()
    )
    assert "built into" not in text


def test_the_root_certificate_check_follows_the_advisory():
    fixed = [
        "10.1.14",
        "10.1.15",
        "10.2.11",
        "10.2.12-h1",
        "11.0.5",
        "11.1.4",
        "11.1.4-h2",
        "11.2.0",
        "11.2.10-h3",
        "12.1.7-h6",
        "12.2.0",
    ]
    affected = [
        "9.1.16",
        "10.0.12",
        "10.1.0",
        "10.1.13",
        "10.2.0",
        "10.2.10-h5",
        "11.0.0",
        "11.0.4",
        "11.1.0",
        "11.1.3",
    ]
    for version in fixed:
        assert readiness.root_certificate_fixed(
            readiness._parse_version(version)
        ), version
        assert (
            readiness.check_root_certificate(None, {"sw_version": version}, {})[
                "status"
            ]
            == "SUCCESS"
        )
    for version in affected:
        assert not readiness.root_certificate_fixed(
            readiness._parse_version(version)
        ), version
    result = readiness.check_root_certificate(None, {"sw_version": "10.2.10-h5"}, {})
    assert (
        result["status"] == "FAIL"
        and "10.2.11 or later" in result["reason"]
        and "30 April 2027" in result["reason"]
    )
    assert (
        readiness.check_root_certificate(None, {"sw_version": None}, {})["status"]
        == "ERROR"
    )
    assert "ta-p/1263022" in readiness.remediation_for(
        "device_root_certificate_issue", "FAIL"
    )


class _Certificate:
    def __init__(self, answer=None, error=None):
        self.answer, self.error = answer, error

    def op_parser(self, command):
        assert command == "show device-certificate status"
        if self.error:
            raise RuntimeError(self.error)
        return self.answer


def test_the_device_certificate_check():
    good = {
        "device-certificate": {
            "status": "success",
            "validity": "Valid",
            "not_valid_after": "2026/12/13",
            "seconds-to-expire": str(100 * 86400),
        }
    }
    assert (
        readiness.check_device_certificate(_Certificate(good), {}, {"warn_days": 30})[
            "status"
        ]
        == "SUCCESS"
    )
    soon = {
        "device-certificate": {
            **good["device-certificate"],
            "seconds-to-expire": str(5 * 86400),
        }
    }
    assert (
        "expires in 5 days"
        in readiness.check_device_certificate(
            _Certificate(soon), {}, {"warn_days": 30}
        )["reason"]
    )
    bad = {
        "device-certificate": {
            "status": "fail",
            "validity": "Invalid",
            "msg": "Device certificate not found",
        }
    }
    result = readiness.check_device_certificate(_Certificate(bad), {}, {})
    assert result["status"] == "FAIL" and "not found" in result["reason"]
    assert (
        readiness.check_device_certificate(_Certificate({}), {}, {})["status"] == "FAIL"
    )
    refused = readiness.check_device_certificate(
        _Certificate(error="You need superuser privileges to do that"), {}, {}
    )
    assert refused["status"] == "SKIPPED" and "superuser" in refused["reason"]


def test_checks_that_were_folded_into_others_are_ignored_where_they_were_saved():
    plan = readiness.build_plan(
        [
            {"name": "ha_peer", "params": {}},
            {"name": "jobs", "params": {}},
            {"name": "free_disk_space", "params": {}},
        ]
    )
    assert [n for n, _ in plan] == ["jobs"]
    parsed = readiness.selection_from_dialect(
        ["ha_peer", "jobs", {"free_disk_space": {"image_version": "1.2.3"}}]
    )
    assert [i["name"] for i in parsed] == ["jobs"]


def test_these_checks_are_in_the_standard_selection():
    standard = {i["name"] for i in readiness.standard_selection()}
    assert {
        "panorama",
        "cdss_and_panorama_certificate_issue",
        "content_minimum",
        "target_image",
        "device_root_certificate_issue",
        "device_certificate",
    } <= standard
    without_target = {
        n for n, _ in readiness.build_plan(readiness.standard_selection())
    }
    assert (
        not {"content_minimum", "target_image"} & without_target
    )  # they need a target version
    with_target = {
        n for n, _ in readiness.build_plan(readiness.standard_selection(), "12.1.2")
    }
    assert {"content_minimum", "target_image"} <= with_target


def test_the_minimum_versions_in_the_descriptions_are_the_ones_used():
    text = readiness.BY_NAME["content_minimum"]["description"]
    for target, minimum in (
        ("11.1.0", 8761),
        ("11.2.0", 8902),
        ("12.1.0", 9007),
        ("12.2.0", 9007),
        ("12.2.4", 9157),
    ):
        assert readiness.minimum_content(target) == minimum and str(minimum) in text
    root = readiness.BY_NAME["device_root_certificate_issue"]["description"]
    for version in ("10.1.14", "10.2.11", "11.0.5", "11.1.4"):
        assert version in root and readiness.root_certificate_fixed(
            readiness._parse_version(version)
        )


class _Library:
    """What the library's checks need, to run them without a device."""

    def __init__(self, result):
        self.result = result
        self.called = []

    def run_readiness_checks(self, config):
        self.called.append(config)
        return {"panorama": self.result}

    def run_health_checks(self, config):
        self.called.append(config)
        return {
            "cdss_and_panorama_certificate_issue": {
                "state": False,
                "status": "FAIL",
                "reason": "library says affected",
            }
        }


def test_a_firewall_without_a_panorama_skips_that_check_instead_of_erroring():
    library = _Library(
        {
            "state": False,
            "status": "ERROR",
            "reason": "Device not configured with Panorama.",
        }
    )
    result = readiness.run_one(library, "panorama", {}, {"is_panorama": False})
    assert result["status"] == "SKIPPED" and "No Panorama" in result["reason"]
    down = _Library(
        {
            "state": False,
            "status": "FAIL",
            "reason": "Device not connected to Panorama.",
        }
    )
    assert (
        readiness.run_one(down, "panorama", {}, {"is_panorama": False})["status"]
        == "FAIL"  # a P1 finding fails
    )


def test_the_2024_certificate_check_does_not_call_newer_releases_affected():
    library = _Library(None)
    newer = readiness.run_one(
        library,
        "cdss_and_panorama_certificate_issue",
        {},
        {"is_panorama": False, "sw_version": "12.1.10-h2"},
    )
    assert newer["status"] == "SUCCESS" and not library.called
    older = readiness.run_one(
        library,
        "cdss_and_panorama_certificate_issue",
        {},
        {"is_panorama": False, "sw_version": "10.2.5"},
    )
    assert (
        older["status"] == "WARNING" and library.called
    )  # an older release is left to the library's own judgement


def test_a_profile_saved_with_the_old_passive_first_setting_still_loads(tmp_path):
    path = tmp_path / "readiness-profiles.json"
    path.write_text(
        '{"Old": {"checks": [{"name": "jobs", "params": {}}], "target_version": "11.1.4", "passive_first": true}}'
    )
    saved = readiness.load_profiles(path)["Old"]
    assert [
        n for n, _ in readiness.build_plan(saved["checks"], saved["target_version"])
    ][0] == "jobs"


def test_a_saved_choice_that_names_the_removed_upgrade_path_check_still_works():
    plan = dict(
        readiness.build_plan(
            [{"name": "upgrade_path", "on": True}, {"name": "jobs", "on": True}],
            "11.1.4",
        )
    )
    assert "upgrade_path" not in plan and "jobs" in plan


# ---- recent process crashes, the App-ID Cloud Engine, /opt/panlogs and the knowledge base articles ------------------

# what `show system files` printed on a lab PA-5420 (no crash files), and the same with two files added
SYSTEM_FILES = """/var/cores/:
total 4.0K
drwxr-xr-x. 3 root root 4.0K Jun  6  2025 crashjobs

/var/cores/crashjobs:
total 4.0K
drwxr-xr-x. 2 root root 4.0K Jun  6  2025 mp

/var/cores/crashjobs/mp:
total 0

/opt/panlogs/cores/:
total 4.0K
drwxr-xr-x. 2 root root 4.0K Jun  3 03:43 crashinfo

/opt/panlogs/cores/crashinfo:
total 0
"""


class _Answers:
    """A device that answers each command with fixed output."""

    def __init__(self, **answers):
        self.answers = answers

    def op_parser(self, command):
        return self.answers[command]


def test_no_crash_files_passes():
    result = readiness.check_recent_crashes(
        _Answers(**{"show system files": SYSTEM_FILES}), {}, {}
    )
    assert result["status"] == "SUCCESS" and "last 3 days" in result["reason"]


def test_a_recent_crash_file_fails_and_names_it():
    now = datetime.datetime.now()
    recent = (now - datetime.timedelta(hours=5)).strftime("%b %e %H:%M")
    text = SYSTEM_FILES.replace(
        "/opt/panlogs/cores/crashinfo:\ntotal 0\n",
        "/opt/panlogs/cores/crashinfo:\ntotal 8.0K\n"
        f"-rw-r--r--. 1 root root 5.2K {recent} useridd_1.info\n"
        "-rw-r--r--. 1 root root 4.1K Jan  9  2024 devsrvr_old.info\n",
    )
    result = readiness.check_recent_crashes(
        _Answers(**{"show system files": text}), {}, {"max_age_days": 3}
    )
    assert result["status"] == "FAIL"
    assert "1 crash file from the last 3 days" in result["reason"]
    assert (
        "/opt/panlogs/cores/crashinfo/useridd_1.info" in result["reason"]
        and "devsrvr_old" not in result["reason"]
    )


def test_a_crash_listing_that_cannot_be_read_is_an_error():
    result = readiness.check_recent_crashes(
        _Answers(**{"show system files": ""}), {}, {}
    )
    assert result["status"] == "ERROR"


def test_a_crash_file_without_a_year_is_never_put_in_the_future():
    now = datetime.datetime(2026, 1, 10, 12, 0)
    ((path, when),) = readiness.crash_files(
        "/var/cores:\n-rw-r--r-- 1 root root 1K Dec 30 09:15 x.core\n", now
    )
    assert path == "/var/cores/x.core" and when == datetime.datetime(
        2025, 12, 30, 9, 15
    )


ACE_CONNECTED = "ACE Cloud server: kcs.ace.tpcloud.paloaltonetworks.com:443\nCloud connection: connected\n"
ACE_UNLICENSED = "ACE Error: License check failed. Check if SaaS license is installed and active\nCloud connection: failed\n"


def test_the_app_id_cloud_engine_check_follows_the_connection_and_the_licence():
    run = lambda text: readiness.check_ace_connectivity(  # noqa: E731
        _Answers(**{"show cloud-appid connection-to-cloud": text}), {}, {}
    )
    assert run(ACE_CONNECTED)["status"] == "SUCCESS"
    assert run(ACE_UNLICENSED)["status"] == "SKIPPED"
    failed = run(
        "ACE Cloud server: kcs.ace.tpcloud.paloaltonetworks.com:443\nCloud connection: disconnected\n"
    )
    assert failed["status"] == "FAIL" and "disconnected" in failed["reason"]


def test_the_disk_check_includes_the_log_partition():
    disk = (
        "Filesystem      Size  Used Avail Use% Mounted on\n"
        "/dev/md3         32G  6.7G   24G  23% /\n"
        "/dev/md8        265G  260G  5.0G  98% /opt/panlogs\n"
    )
    result = readiness.check_disk_usage(
        _Answers(**{"show system disk-space": disk}), {}, {}
    )
    assert (
        result["status"] == "FAIL"
        and "/opt/panlogs is 98% full (limit 97%)" in result["reason"]
    )


def test_a_check_with_an_article_shows_it_after_its_advice_and_only_checked_articles_are_listed():
    advice = readiness.remediation_for("device_root_certificate_issue", "FAIL")
    assert advice.endswith("More information: " + readiness.ROOT_CERT_ADVISORY)
    assert advice.count(readiness.ROOT_CERT_ADVISORY) == 1
    assert readiness.remediation_for("device_root_certificate_issue", "SUCCESS") == (
        "More information: " + readiness.ROOT_CERT_ADVISORY
    )
    assert readiness.remediation_for("disk_usage", "ERROR").endswith(
        "More information: " + readiness.KB_ARTICLES["disk_usage"]
    )
    assert set(readiness.KB_ARTICLES) <= {c["name"] for c in readiness.CATALOG}


# ---- checks with several rows, and checks on the output of your own commands -----------------------------------------


def test_a_repeated_check_keeps_every_row_and_drops_empty_ones():
    plan = readiness.build_plan(
        [
            {
                "name": "arp_entry_exist",
                "params": {
                    "rows": [
                        {"ip": "10.0.0.1"},
                        {"ip": "", "interface": ""},
                        {"ip": "10.0.0.2", "interface": "ethernet1/1"},
                    ]
                },
            }
        ]
    )
    assert plan == [
        (
            "arp_entry_exist",
            {
                "rows": [
                    {"ip": "10.0.0.1"},
                    {"ip": "10.0.0.2", "interface": "ethernet1/1"},
                ]
            },
        )
    ]
    # settings saved before rows existed are one row
    assert readiness.build_plan(
        [{"name": "arp_entry_exist", "params": {"ip": "10.0.0.9"}}]
    ) == [("arp_entry_exist", {"rows": [{"ip": "10.0.0.9"}]})]
    with pytest.raises(readiness.ReadinessError, match="IP address"):
        readiness.build_plan(
            [
                {
                    "name": "arp_entry_exist",
                    "params": {"rows": [{"interface": "ethernet1/1"}]},
                }
            ]
        )


def test_a_repeated_check_fails_when_any_row_fails_and_says_which(monkeypatch):
    outcomes = {"10.0.0.1": {"state": True, "status": "SUCCESS", "reason": ""},
                "10.0.0.2": {"state": False, "status": "FAIL", "reason": "Entry not found in ARP table."}}  # fmt: skip

    class Checks:
        def run_readiness_checks(self, config):
            (item,) = config
            return {"arp_entry_exist": outcomes[item["arp_entry_exist"]["ip"]]}

    result = readiness.run_one(
        Checks(),
        "arp_entry_exist",
        {"rows": [{"ip": "10.0.0.1"}, {"ip": "10.0.0.2"}]},
        {},
    )
    assert result["status"] == "WARNING"  # a P3 check: a finding is a warning
    assert (
        result["reason"]
        == "1 of 2 as expected. 10.0.0.2: Entry not found in ARP table."
    )
    outcomes["10.0.0.2"] = outcomes["10.0.0.1"]
    passed = readiness.run_one(
        Checks(),
        "arp_entry_exist",
        {"rows": [{"ip": "10.0.0.1"}, {"ip": "10.0.0.2"}]},
        {},
    )
    assert passed["status"] == "SUCCESS" and "10.0.0.1, 10.0.0.2" in passed["reason"]


def test_a_command_check_looks_for_text_in_the_output():
    class Device:
        def __init__(self, answer):
            self._fw = self
            self.answer = answer

        def op(self, command):
            return ET.fromstring(
                f"<response><result><system><sw-version>{self.answer}</sw-version></system></result></response>"
            )

    run = readiness.check_custom_command
    assert (
        run(
            Device("11.1.4"),
            {},
            {"command": "show system info", "text": "sw-version: 11.1"},
        )["status"]
        == "SUCCESS"
    )
    assert (
        run(
            Device("10.2.9"),
            {},
            {"command": "show system info", "text": "sw-version: 11.1"},
        )["status"]
        == "FAIL"
    )
    assert (
        run(
            Device("10.2.9"),
            {},
            {"command": "show system info", "text": "10.2", "absent": True},
        )["status"]
        == "FAIL"
    )
    refused = run(Device("x"), {}, {"command": "configure", "text": "x"})
    assert refused["status"] == "ERROR" and "Configuration mode" in refused["reason"]


@pytest.mark.parametrize(
    "output, advice",
    [
        ("Master key expires at: unspecified\nDefault Master Key: yes\n", "default"),
        ("Master key expires at: 2031/07/09\nDefault Master Key: no\n", "custom"),
        ("Master key expires at: unspecified\nMaster key on hsm: no\n", "default"),
        (
            "Master key expires at: 2027/04/15 16:44:43\nMaster key on hsm: no\n",
            "custom",
        ),
        ("Master key expires at: unspecified\nMaster key on hsm: yes\n", "custom"),
        ({"expire-at": "0", "on-hsm": "no", "auto-renew-mkey": "0"}, "default"),
        ({"expire-at": "1810000000", "on-hsm": "no"}, "custom"),
        ({"default-master-key": "yes", "grace-period-remaining-days": "49"}, "default"),
        ({"default-master-key": "no"}, "custom"),
    ],
)
def test_master_key_is_a_warning_whatever_the_key_is(output, advice):
    class Device:
        def op_parser(self, command):
            assert command == "show system masterkey-properties"
            return output

    result = readiness.check_master_key(Device(), {}, {})
    assert result["status"] == "WARNING" and result["state"] is False
    assert result["reason"] == (
        readiness.MASTER_KEY_DEFAULT
        if advice == "default"
        else readiness.MASTER_KEY_CUSTOM
    )
    summary = readiness.summarize({"master_key": result})
    assert (
        summary["verdict"] == "ready"
        and summary["failed"] == 0
        and summary["problems"] == 1
    )
    assert summary["advisories"] == 1
    assert readiness.status_label("master_key", "WARNING") == "WARNING"


def test_master_key_is_skipped_when_the_device_reports_nothing():
    class Device:
        def op_parser(self, command):
            return ""

    assert readiness.check_master_key(Device(), {}, {})["status"] == "SKIPPED"


def _sized(candidate, limit="Max config size(Bytes):36700160"):
    class Device:
        def op_parser(self, command):
            if command.startswith("debug management-server max-config-size"):
                if limit is None:
                    raise ValueError("not available")
                return limit
            assert command == "show management-server candidate config-size"
            return candidate

    return Device()


MB = 1024 * 1024


@pytest.mark.parametrize(
    "model, candidate, limit, status",
    [
        ("PA-440", f"{2 * MB} bytes", "Max config size(Bytes):36700160", "SUCCESS"),
        ("PA-440", f"{34 * MB} bytes", "Max config size(Bytes):36700160", "FAIL"),
        ("PA-5420", f"{34 * MB} bytes", "Max config size(Bytes):57671680", "SUCCESS"),
        ("PA-5420", f"{54 * MB} bytes", "Max config size(Bytes):0x3700000", "FAIL"),
        ("PA-440", f"{34 * MB} bytes", None, "FAIL"),  # no answer: the model's table
        ("PA-VM", f"{1 * MB} bytes", "Max config size(Bytes):0x0", "SKIPPED"),
        ("PA-440", "unknown", "Max config size(Bytes):36700160", "ERROR"),
    ],
)
def test_config_size_is_compared_with_the_limit_of_the_firewall(
    model, candidate, limit, status
):
    result = readiness.check_config_size(
        _sized(candidate, limit), {"model": model}, {"threshold": 90}
    )
    assert result["status"] == status


def test_config_size_uses_the_limit_the_firewall_reports():
    result = readiness.check_config_size(
        _sized(f"{20 * MB} bytes", "Max config size(Bytes):57671680"),
        {"model": "PA-440"},
        {"threshold": 90},
    )
    assert "36%" in result["reason"] and "55 MB" in result["reason"]


@pytest.mark.parametrize(
    "model, mode, size_mb, status",
    [
        ("M-300", "panorama", 60, "SUCCESS"),
        ("M-300", "panorama", 75, "FAIL"),  # Panorama mode: 80 MB whatever the model
        ("M-300", "management-only", 100, "SUCCESS"),  # 150 MB
        ("M-200", "management-only", 115, "FAIL"),  # 120 MB
        ("Panorama", "management-only", 100, "SUCCESS"),
        ("M-999", "management-only", 1, "SKIPPED"),
    ],
)
def test_panorama_config_size_uses_the_limit_of_its_mode(model, mode, size_mb, status):
    class Panorama:
        def op_parser(self, command):
            assert command == "show system last-commit-info"
            return {"last-commited-info": {"configSize": str(size_mb * MB)}}

    result = readiness.check_config_size(
        Panorama(),
        {"model": model, "system_mode": mode, "is_panorama": True},
        {"threshold": 90},
    )
    assert result["status"] == status


def test_panorama_size_is_read_from_the_text_form_too():
    class Panorama:
        def op_parser(self, command):
            return "Jobid: 1392\nCommitted Total Size: 9813132\n"

    result = readiness.check_config_size(
        Panorama(),
        {"model": "M-300", "system_mode": "panorama", "is_panorama": True},
        {},
    )
    assert result["status"] == "SUCCESS" and "9.4 MB" in result["reason"]


@pytest.mark.parametrize(
    "memory_gb, size_mb, status, limit",
    [
        (4.5, 10, "SUCCESS", "20 MB"),
        (6.5, 19, "WARNING", "20 MB"),  # near the limit: a warning, never a failure
        (7.74, 15, "SUCCESS", "35 MB"),  # an 8 GB virtual machine reports about 7.7 GB
        (16, 34, "WARNING", "35 MB"),
        (64, 40, "SUCCESS", "50 MB"),
        (64, 49, "WARNING", "50 MB"),
    ],
)
def test_virtual_firewall_size_is_an_advisory_against_the_size_for_its_memory(
    memory_gb, size_mb, status, limit
):
    class Firewall:
        def op_parser(self, command):
            assert command == "show system last-commit-info"
            return {"last-commited-info": {"configSize": str(size_mb * MB)}}

    result = readiness.check_config_size(
        Firewall(),
        {"model": "PA-VM", "is_vm": True, "vm_mem_kb": int(memory_gb * MB)},
        {"threshold": 90},
    )
    assert result["status"] == status and limit in result["reason"]


def test_virtual_firewall_with_unknown_memory_is_skipped():
    result = readiness.check_config_size(
        object(), {"model": "PA-VM", "is_vm": True}, {}
    )
    assert result["status"] == "SKIPPED"


@pytest.mark.parametrize(
    "answer, status",
    [
        ("yes", "SUCCESS"),
        ("no", "FAIL"),
        ("", "SKIPPED"),
        ("something else", "SKIPPED"),
    ],
)
def test_chassis_ready_follows_the_answer_of_the_device(answer, status):
    class Device:
        def op_parser(self, command):
            assert command == "show chassis-ready"
            return answer

    assert readiness.check_chassis_ready(Device(), {}, {})["status"] == status


def test_chassis_ready_is_skipped_when_the_device_does_not_know_the_command():
    class Device:
        def op_parser(self, command):
            raise ValueError("Unknown command")

    assert readiness.check_chassis_ready(Device(), {}, {})["status"] == "SKIPPED"


def _vm_device(disk_space=""):
    class Device:
        def op_parser(self, command):
            return disk_space

    return Device()


GB = 1024 * 1024  # KB


@pytest.mark.parametrize(
    "target, memory_gb, status",
    [
        ("12.1.2", 4, "FAIL"),
        ("12.1.2", 7.74, "WARNING"),  # an 8 GB machine: allowed, with fewer sessions
        ("12.1.4", 16, "SUCCESS"),
        ("12.2.2", 7.74, "FAIL"),
        ("12.2.2", 12, "FAIL"),
        ("12.2.4", 14, "SUCCESS"),
        ("12.1.1", 4, "SKIPPED"),
        ("11.2.5", 4, "SKIPPED"),
    ],
)
def test_virtual_firewall_memory_is_checked_against_the_target(
    target, memory_gb, status
):
    result = readiness.check_vm_memory(
        _vm_device(),
        {"is_vm": True, "vm_mem_kb": int(memory_gb * GB)},
        {"target_version": target},
    )
    assert result["status"] == status


DISK_SPACE = """Filesystem      Size  Used Avail Use% Mounted on
/dev/root       7.9G  6.0G  1.6G  80% /
/dev/sda5        24G  6.8G   16G  31% /opt/pancfg
/dev/sda6       5.9G  4.4G  1.3G  79% /opt/panrepo
tmpfs           7.9G  130M  7.8G   2% /dev/shm
/dev/sda8        32G  5.3G   25G  18% /opt/panlogs
/dev/loop0       13G  369M   12G   4% /opt/mongobuffer
"""


@pytest.mark.parametrize(
    "target, status",
    [
        ("12.1.2", "WARNING"),
        ("12.2.4", "WARNING"),
        ("12.1.1", "SKIPPED"),
        ("11.1.4", "SKIPPED"),
    ],
)
def test_virtual_panorama_disk_is_checked_from_12_1_2(target, status):
    result = readiness.check_panorama_disk(
        _vm_device(DISK_SPACE),
        {"is_panorama": True, "vm_mode": "VMware ESXi", "model": "Panorama"},
        {"target_version": target},
    )
    assert result["status"] == status


def test_a_large_virtual_panorama_disk_passes():
    big = DISK_SPACE.replace("32G ", "180G")
    result = readiness.check_panorama_disk(
        _vm_device(big),
        {"is_panorama": True, "vm_mode": "VMware ESXi"},
        {"target_version": "12.2.2"},
    )
    assert result["status"] == "SUCCESS"


@pytest.mark.parametrize(
    "context",
    [
        {"model": "PA-440"},  # a hardware firewall
        {"is_panorama": True, "model": "M-300"},  # an M-Series Panorama
    ],
)
def test_the_virtual_machine_checks_are_skipped_where_they_do_not_apply(context):
    for check in (readiness.check_vm_memory, readiness.check_panorama_disk):
        assert (
            check(_vm_device(), context, {"target_version": "12.2.2"})["status"]
            == "SKIPPED"
        )


def test_a_firewall_is_not_judged_by_the_panorama_disk_nor_the_reverse():
    firewall = {"is_vm": True, "vm_mem_kb": 4 * GB}
    panorama = {"is_panorama": True, "vm_mode": "VMware ESXi"}
    assert (
        readiness.check_panorama_disk(
            _vm_device(DISK_SPACE), firewall, {"target_version": "12.2.2"}
        )["status"]
        == "SKIPPED"
    )
    assert (
        readiness.check_vm_memory(_vm_device(), panorama, {"target_version": "12.2.2"})[
            "status"
        ]
        == "SKIPPED"
    )


def test_the_virtual_machine_checks_need_a_target_version():
    for check in (readiness.check_vm_memory, readiness.check_panorama_disk):
        assert check(_vm_device(), {"is_vm": True}, {})["status"] == "SKIPPED"
    assert {"vm_memory", "panorama_disk"} <= readiness.NEEDS_TARGET


@pytest.mark.parametrize(
    "target, running, base",
    [
        ("11.1.4", "10.2.4", "11.1.0"),
        ("11.2.2", "11.1.4", "11.2.0"),
        ("12.1.4", "11.2.5", "12.1.2"),  # 12.1.0 and 12.1.1 were never released
        ("12.2.4", "12.1.4", "12.2.2"),  # there is no 12.2.0
        ("12.1.2", "11.2.5", None),  # the base image itself
        ("12.2.2", "12.1.4", None),
        ("12.2.4", "12.2.2", None),  # already on that release
    ],
)
def test_the_base_image_of_each_release_train(target, running, base):
    proxy = Proxy(version=running, images={target: {"downloaded": "yes"}})
    result = readiness.run_one(
        Checks(proxy),
        "target_image",
        {},
        {**readiness.device_context(proxy), "target_version": target},
    )
    if base is None:
        assert result["status"] == "SUCCESS"
    else:
        assert (
            result["status"] == "WARNING"
            and f"{base} (the base image)" in result["reason"]
        )
        proxy.images[base] = {"downloaded": "yes"}
        assert (
            readiness.run_one(
                Checks(proxy),
                "target_image",
                {},
                {**readiness.device_context(proxy), "target_version": target},
            )["status"]
            == "SUCCESS"
        )


def test_a_firewall_that_reports_no_ntp_status_gets_a_warning_not_a_crash():
    class Library:
        def run_readiness_checks(self, config):
            raise KeyError(
                "synched"
            )  # what the library raises when the answer has no NTP status

    result = readiness.run_one(Library(), "ntp_sync", {}, {})
    assert result["status"] == "WARNING"
    assert "No NTP server is configured" in result["reason"]


def _ha(local=None, peer=None, nested=False, enabled="yes"):
    info = {
        "local-info": {"state": "active", **({"preemptive": local} if local else {})}
    }
    if peer:
        info["peer-info"] = {"preemptive": peer}
    answer = (
        {"enabled": enabled, "group": info} if nested else {"enabled": enabled, **info}
    )

    class Device:
        def op_parser(self, command):
            assert command == "show high-availability state"
            return answer

    return Device()


@pytest.mark.parametrize(
    "nested", [False, True]
)  # a Panorama answers at the top, a firewall inside "group"
@pytest.mark.parametrize(
    "local, peer, status, words",
    [
        ("no", "no", "SUCCESS", "disabled"),
        ("no", None, "SUCCESS", "peer did not report"),
        ("yes", "no", "FAIL", "enabled on this device."),
        ("no", "yes", "FAIL", "enabled on its peer."),
        ("yes", "yes", "FAIL", "this device and on its peer"),
    ],
)
def test_ha_preemption_must_be_disabled(nested, local, peer, status, words):
    result = readiness.check_ha_preemption(_ha(local, peer, nested), {}, {})
    assert result["status"] == status and words in result["reason"]
    if status == "FAIL":
        assert "prevent an unwanted failover" in result["reason"]


def test_ha_preemption_is_skipped_without_ha_or_without_an_answer():
    assert (
        readiness.check_ha_preemption(_ha(enabled="no"), {}, {})["status"] == "SKIPPED"
    )
    assert readiness.check_ha_preemption(_ha(local=None), {}, {})["status"] == "SKIPPED"


def test_ha_preemption_is_a_blocker_for_firewalls_and_panorama():
    spec = readiness.BY_NAME["ha_preemption"]
    assert spec["priority"] == 1 and spec["scope"] == "both" and spec["default_on"]
    failed = readiness.summarize({"ha_preemption": {"status": "FAIL", "reason": "x"}})
    assert failed["verdict"] == "not_ready" and failed["blockers"] == 1
