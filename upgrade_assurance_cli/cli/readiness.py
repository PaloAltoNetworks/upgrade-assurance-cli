"""Readiness checks: what can be checked, how a run is planned, and how each check is run.

The checks themselves come from the `panos-upgrade-assurance` library, plus a few of our own for upgrade planning
(is the target image downloaded, is the path to it sane, is the HA peer healthy, is there a recent backup). Around them
this module adds what the library does not do:

* every check runs on its own, so one that cannot run never hides the results of the others;
* a check that cannot apply to a device is skipped with a reason (no HA pair on a standalone firewall, no hardware
  sensors on a virtual machine), instead of reporting a misleading error;
* the checks, their settings and the target version can be chosen, and saved as a profile.

A result is always `{"state": bool, "status": SUCCESS|FAIL|ERROR|SKIPPED|WARNING, "reason": str}`, the library's own shape.
"""

import datetime
import json
import os
import pathlib
import re
import tempfile
import time
from typing import Any

from panos_upgrade_assurance.utils import CheckResult, CheckStatus, ConfigParser

from upgrade_assurance_cli.cli import commands as commands_module
from upgrade_assurance_cli.cli.facts import read_ha
from upgrade_assurance_cli.cli.utils import log

SUCCESS, FAIL, ERROR, SKIPPED = "SUCCESS", "FAIL", "ERROR", "SKIPPED"
# An advisory a check raises for information: it never stops the upgrade and is not a failure
WARNING = "WARNING"
STATUSES = (SUCCESS, FAIL, ERROR, SKIPPED, WARNING)

HEALTH_CHECKS = {
    "cdss_and_panorama_certificate_issue"
}  # the library's own health checks
OWN_CHECKS = {
    "device_certificate",
    "device_root_certificate_issue",
    "target_image",
    "recent_backup",
    "scheduled_backup",
    "disk_usage",
    "expired_certificates",
    "url_cloud_connectivity",
    "mlav_connectivity",
    "advanced_services_connectivity",
    "ace_connectivity",
    "custom_commands",
    "recent_crashes",
    "content_minimum",
    "master_key",
    "config_size",
    "chassis_ready",
    "ha_preemption",
    "vm_memory",
    "panorama_disk",
}
RETIRED = {
    "ha_peer",
    "free_disk_space",
    "upgrade_path",
    "dp_cpu_utilization",
    "mp_cpu_utilization",
    "mp_mem_utilization",
}  # no longer checks: a saved choice or file that names them still works
NEEDS_TARGET = {
    "target_image",
    "content_minimum",
    "vm_memory",
    "panorama_disk",
}  # these only make sense with a target version

CATEGORIES = [
    "Device state",
    "Licenses and support",
    "Resources",
    "Content and certificates",
    "Network",
    "Upgrade planning",
    "Health",
]


ROOT_CERT_ADVISORY = "https://live.paloaltonetworks.com/t5/customer-advisories/action-required-update-pan-os-before-april-30-2027-to-maintain/ta-p/1263022"
ROOT_CERT_DEADLINE = datetime.date(2027, 4, 30)


def _p(key, label, kind="int", default=None, **extra):
    return {"key": key, "label": label, "type": kind, "default": default, **extra}


# Every check: its settings, whether it is on in the standard profile, and what it is. `required` settings must be
# given before the check can run. `own` marks the checks that are ours rather than the library's.
CATALOG: list[dict] = [
    {"name": "ha", "label": "HA pair healthy", "category": "Device state", "default_on": True,
     "description": "Both firewalls of an HA pair are active/passive and in sync. Skipped on a firewall with no HA.",
     "params": [_p("skip_config_sync", "Skip the config sync test", "bool", False),
                _p("ignore_non_functional", "Accept a non-functional peer", "bool", False)]},
    {"name": "candidate_config", "label": "No uncommitted changes", "category": "Device state", "default_on": True,
     "description": "There is no pending commit or candidate configuration.", "params": []},
    {"name": "config_locks", "label": "No configuration locks", "category": "Device state", "default_on": True,
     "description": "Nobody holds a configuration or commit lock.", "params": []},
    {"name": "jobs", "label": "No running jobs", "category": "Device state", "default_on": True,
     "description": "No job is running or waiting on the firewall.", "params": []},
    {"name": "ntp_sync", "label": "Clock synced to NTP", "category": "Device state", "default_on": True,
     "description": "The firewall is synchronized with an NTP server.", "params": []},
    {"name": "planes_clock_sync", "label": "Management and data plane clocks", "category": "Device state", "default_on": True,
     "description": "The two clocks agree within a tolerance.",
     "params": [_p("diff_threshold", "Seconds of difference allowed", "int", 5, min=0, max=3600, send_default=True)]},
    {"name": "panorama", "label": "Connected to Panorama", "category": "Device state", "default_on": True,
     "description": "The firewall is connected to its Panorama. Skipped on a firewall that has no Panorama set up.", "params": []},
    {"name": "expired_licenses", "label": "No expired licenses", "category": "Licenses and support", "default_on": True,
     "description": "No license has expired.", "params": [_p("skip_licenses", "Licenses to ignore", "list", [])]},
    {"name": "active_support", "label": "Support contract active", "category": "Licenses and support", "default_on": True,
     "description": "The support license has not expired. The firewall must reach the update server.", "params": []},
    {"name": "config_size", "label": "Configuration size", "category": "Resources", "default_on": True, "own": True,
     "description": "The configuration is not close to the largest size the device supports. A configuration near the limit slows commits and uses more management memory. A firewall is checked against its own limit, Panorama against the limit for its model and mode, and a virtual firewall against the size recommended for its memory, where a high size is shown as a warning.",
     "params": [_p("threshold", "Threshold (% of the limit)", "int", 90, min=1, max=100)]},
    {"name": "environmentals", "label": "Hardware sensors", "category": "Resources", "default_on": True,
     "description": "Fans, power supplies and temperature raise no alarm. Skipped on virtual machines.",
     "params": [_p("components", "Only these (thermal, fantray, fan, power, power-supply)", "list", [])]},
    {"name": "certificates_requirements", "label": "Certificate strength", "category": "Content and certificates", "default_on": True,
     "description": "The firewall's certificates meet the key size and hash you require.",
     "params": [_p("rsa.hash_method", "RSA hash", "str", "sha256"), _p("rsa.key_size", "RSA key size", "int", 2048),
                _p("ecdsa.hash_method", "ECDSA hash", "str", "sha256"), _p("ecdsa.key_size", "ECDSA key size", "int", 256)]},
    {"name": "dynamic_updates", "label": "No content update in the window", "category": "Content and certificates", "default_on": True,
     "description": "No scheduled content update falls inside the window, which could disturb the upgrade.",
     "params": [_p("test_window", "Window (minutes, 60 to 10080)", "int", 60, min=60, max=10080)]},
    {"name": "content_version", "label": "Content version installed", "category": "Content and certificates", "default_on": False,
     "description": "The firewall already runs the content version you need.",
     "params": [_p("version", "Content version, like 8634-7678", "str", None, required=True)]},
    {"name": "global_jumbo_frame", "label": "Jumbo frames as expected", "category": "Network", "default_on": False,
     "description": "The global jumbo-frame setting is what you expect.",
     "params": [_p("mode", "Expected setting", "bool", True, required=True)]},
    {"name": "arp_entry_exist", "label": "ARP entries present", "category": "Network", "default_on": False, "repeat": True,
     "description": "Each ARP entry listed exists.",
     "params": [_p("ip", "IP address", "str", None, required=True), _p("interface", "Interface (optional)", "str", None)]},
    {"name": "ip_sec_tunnel_status", "label": "IPsec tunnels up", "category": "Network", "default_on": False, "repeat": True,
     "description": "Each IPsec tunnel listed is up.",
     "params": [_p("tunnel_name", "Tunnel name", "str", None, required=True), _p("proxy_ids", "Proxy IDs (optional)", "list", []),
                _p("require_all_active", "Every proxy ID must be up", "bool", False)]},
    {"name": "session_exist", "label": "Critical sessions present", "category": "Network", "default_on": False, "repeat": True,
     "description": "Each session listed, one you depend on, exists.",
     "params": [_p("source", "Source", "str", None, required=True), _p("destination", "Destination", "str", None, required=True),
                _p("dest_port", "Destination port", "str", None, required=True)]},
    {"name": "custom_commands", "label": "Command output", "category": "Custom", "default_on": False, "own": True,
     "repeat": True,
     "description": "Runs operational commands of your choice and checks that their output contains, or does not contain, the "
                    "text you give. Values in a command go in double quotes, for example show interface \"ethernet1/1\". A few commands need the XML form, such as <show><arp><entry name='all'/></arp></show>.",
     "params": [_p("command", "Command", "str", None, required=True),
                _p("text", "Text to look for", "str", None, required=True),
                _p("absent", "Must not appear", "bool", False)]},
    {"name": "target_image", "label": "Target image downloaded", "category": "Upgrade planning", "default_on": True, "own": True,
     "description": "The target software image, and the base image it needs, are already on the firewall. The base image is the .0 release of the target's release (11.1.0 for 11.1, 11.2.0 for 11.2), and 12.1.2 for 12.1 and 12.2.2 for 12.2, which have no earlier public release. It is only needed when the firewall runs another release. Shown as a warning. Needs a target version.",
     "params": []},
    {"name": "recent_backup", "label": "Recent backup exists", "category": "Upgrade planning", "default_on": True, "own": True,
     "description": "A device state or configuration export of this device, made with this tool, is not older than the limit (30 days by default).",
     "params": [_p("max_age_days", "Not older than (days)", "int", 30, min=1, max=365)]},
    {"name": "device_root_certificate_issue", "label": "PAN-OS root certificate (G2)", "category": "Content and certificates", "default_on": True, "own": True,
     "description": "The PAN-OS version includes the G2 root certificate. Older versions lose their connection to the Palo Alto Networks cloud services (threat, WildFire, URL and DNS services, logging, Strata Cloud Manager) after 30 April 2027. Minimum version by release: 10.1.14, 10.2.11, 11.0.5, 11.1.4; every 11.2 and 12.1 release has it; 10.0 and earlier must upgrade. " + ROOT_CERT_ADVISORY,
     "params": []},
    {"name": "device_certificate", "label": "Device certificate valid", "category": "Content and certificates", "default_on": True, "own": True,
     "description": "The device has a valid device certificate, which the cloud services use to recognize it. Needs a superuser login; skipped without one.",
     "params": [_p("warn_days", "Also flag when it expires within (days)", "int", 30, min=0, max=365)]},
    {"name": "cdss_and_panorama_certificate_issue", "label": "Cloud and Panorama certificate issue", "category": "Certificates", "default_on": True,
     "description": "The firewall is not affected by the certificate expiry that hit the cloud services and Panorama connections in 2024: it runs a fixed PAN-OS version, or fixed content and has restarted since. Every release from 11.2 on is not affected.", "params": []},
    {"name": "disk_usage", "label": "Disk partitions not full", "category": "Resources", "default_on": True, "own": True,
     "description": "Each key partition is under its usage limit.",
     "params": [_p("root", "Root (/) limit, default 95 (%)", "int", 95, min=1, max=100),
                _p("shm", "/dev/shm limit, default 85 (%)", "int", 85, min=1, max=100),
                _p("panrepo", "/opt/panrepo limit, default 80 (%)", "int", 80, min=1, max=100),
                _p("pancfg", "/opt/pancfg limit, default 90 (%)", "int", 90, min=1, max=100),
                _p("panlogs", "/opt/panlogs limit, default 97 (%)", "int", 97, min=1, max=100)]},
    {"name": "expired_certificates", "label": "No expired certificates", "category": "Content and certificates", "default_on": True, "own": True,
     "description": "None of the certificates configured on the device has expired or is about to. The built-in trusted root store is not listed.",
     "params": [_p("warn_days", "Also flag those expiring within (days)", "int", 30, min=0, max=3650)]},
    {"name": "content_minimum", "label": "Content version meets the target's minimum", "category": "Content and certificates", "default_on": True, "own": True,
     "description": "The installed content release is at least the minimum Palo Alto Networks requires for the target PAN-OS release. Minimum content release by target: 11.1 needs 8761, 11.2 needs 8902, 12.1 needs 9007, 12.2 needs 9007 (9157 for 12.2.4 and later). Runs when a target version is chosen.",
     "params": []},
    {"name": "vm_memory", "label": "Virtual firewall memory", "category": "Upgrade planning", "default_on": True, "own": True,
     "description": "The virtual firewall has the memory the target PAN-OS release requires: 8 GB for PAN-OS 12.1.2 or later, and 14 GB for 12.2.2 or later. With 8 to 14 GB the session capacity is reduced, which is shown as a warning. Does not apply to hardware firewalls or Panorama. Needs a target version.",
     "params": []},
    {"name": "panorama_disk", "label": "Virtual Panorama disk", "category": "Upgrade planning", "default_on": True, "own": True,
     "description": "The virtual Panorama has the 224 GB disk that PAN-OS 12.1.2 or later requires, including 12.2 releases. Shown as a warning when the disk looks smaller: migrate the disk to 224 GB before the upgrade. Does not apply to firewalls or M-Series Panorama. Needs a target version.",
     "params": []},
    {"name": "master_key", "label": "Master key advisory", "category": "Backup and recovery", "default_on": True, "own": True,
     "description": "Advises on the master key. A default master key is not recommended, and from PAN-OS 12.2.2 it starts a 60-day grace period, which can be extended to 120 days, after which commits and HA synchronization fail until a non-default key is set. A non-default key must be kept safe, because restoring a backup after a rollback or in disaster recovery requires it. Shown as a warning for every device; it never stops the upgrade.",
     "params": []},
    {"name": "ha_preemption", "label": "HA preemption disabled", "category": "Device state", "default_on": True, "own": True,
     "description": "Preemption is turned off on the HA pair, so a device does not take the active role back by itself in the middle of an upgrade and cause an unwanted failover. Does not apply to a device that is not in an HA pair.",
     "params": []},
    {"name": "chassis_ready", "label": "Data plane ready", "category": "Device state", "default_on": True, "own": True,
     "description": "The firewall reports that its data plane has started and the chassis is ready to pass traffic. Not available on Panorama.",
     "params": []},
    {"name": "scheduled_backup", "label": "Scheduled configuration backup", "category": "Upgrade planning", "default_on": True, "own": True,
     "description": "A scheduled configuration export is set up, so there is always a recent backup to return to.", "params": []},
    {"name": "url_cloud_connectivity", "label": "URL filtering cloud connected", "category": "Health", "default_on": True, "own": True,
     "description": "The firewall is connected to the URL filtering cloud. Skipped when no URL filtering license is installed.", "params": []},
    {"name": "mlav_connectivity", "label": "MLAV cloud connected", "category": "Health", "default_on": True, "own": True,
     "description": "The firewall is connected to the machine-learning antivirus cloud.", "params": []},
    {"name": "advanced_services_connectivity", "label": "Advanced services cloud connected", "category": "Health", "default_on": True, "own": True,
     "description": "The connections to the Advanced Services clouds (WildFire upload, Advanced DNS and others) are up.", "params": []},
    {"name": "ace_connectivity", "label": "App-ID Cloud Engine connected", "category": "Health", "default_on": True, "own": True,
     "description": "The firewall is connected to the App-ID Cloud Engine (ACE). Skipped when the firewall is not licensed for it.",
     "params": []},
    {"name": "recent_crashes", "label": "No recent process crashes", "category": "Health", "default_on": True, "own": True,
     "description": "No process has crashed recently: the device holds no crash files from the last days.",
     "params": [_p("max_age_days", "Look back (days)", "int", 3, min=1, max=30)]},
]  # fmt: skip

# What each check is worth, and where it applies. P1: fix before the upgrade. P2: fix, or accept knowingly.
# P3: good to know. Change a priority here and every verdict, grid and report follows.
PRIORITY = {
    "ha": 1, "candidate_config": 1, "config_locks": 1, "jobs": 1,
    "disk_usage": 1, "target_image": 2, "recent_backup": 2, "active_support": 1,
    "ntp_sync": 2, "panorama": 1, "content_minimum": 1, "vm_memory": 1, "panorama_disk": 1, "expired_licenses": 2, "environmentals": 2, "dynamic_updates": 2,
    "expired_certificates": 2, "url_cloud_connectivity": 2, "advanced_services_connectivity": 2,
    "device_root_certificate_issue": 3, "cdss_and_panorama_certificate_issue": 2, "device_certificate": 2,
    "planes_clock_sync": 2, "certificates_requirements": 2, "content_version": 3, "global_jumbo_frame": 2,
    "arp_entry_exist": 2, "ip_sec_tunnel_status": 2, "session_exist": 2, "scheduled_backup": 3, "master_key": 3, "ha_preemption": 1, "chassis_ready": 1, "config_size": 2,
    "mlav_connectivity": 3, "ace_connectivity": 3, "recent_crashes": 2, "custom_commands": 2,
}  # fmt: skip
# Checks that make no sense on Panorama, and the ones that only make sense there. Everything else applies to both.
FIREWALL_ONLY = {
    "panorama", "planes_clock_sync", "environmentals", "chassis_ready", "vm_memory", "global_jumbo_frame",
    "arp_entry_exist", "ip_sec_tunnel_status", "session_exist", "dynamic_updates", "content_version",
    "certificates_requirements", "cdss_and_panorama_certificate_issue",
    "url_cloud_connectivity", "mlav_connectivity", "advanced_services_connectivity", "ace_connectivity",
}  # fmt: skip
PANORAMA_ONLY = {"scheduled_backup", "panorama_disk"}
PRIORITY_NAMES = {1: "P1", 2: "P2", 3: "P3"}
for _check in CATALOG:
    _check["priority"] = PRIORITY.get(_check["name"], 2)
    _check["scope"] = (
        "panorama" if _check["name"] in PANORAMA_ONLY
        else "firewall" if _check["name"] in FIREWALL_ONLY else "both"
    )  # fmt: skip

# How the checks are grouped: the groups in the order an upgrade is prepared, and the checks of each in the order they
# are shown and run. Every check belongs to exactly one group.
GROUPS = [
    ("Device state", ["ha", "ha_preemption", "panorama", "chassis_ready", "candidate_config", "config_locks", "jobs", "recent_crashes", "ntp_sync",
                      "planes_clock_sync"]),
    ("Resources", ["disk_usage", "config_size", "environmentals"]),
    ("Backup and recovery", ["recent_backup", "scheduled_backup", "master_key"]),
    ("Licenses and support", ["expired_licenses", "active_support"]),
    ("Certificates", ["expired_certificates", "device_certificate", "device_root_certificate_issue",
                      "certificates_requirements", "cdss_and_panorama_certificate_issue"]),
    ("Cloud services", ["url_cloud_connectivity", "mlav_connectivity", "advanced_services_connectivity",
                        "ace_connectivity"]),
    ("Upgrade planning", ["target_image", "vm_memory", "panorama_disk", "content_minimum", "content_version", "dynamic_updates"]),
    ("Network", ["global_jumbo_frame", "arp_entry_exist", "ip_sec_tunnel_status", "session_exist"]),
    ("Custom", ["custom_commands"]),
]  # fmt: skip
CATEGORIES[:] = [group for group, _ in GROUPS]
_position = {}
for _group, _names in GROUPS:
    for _name in _names:
        _position[_name] = len(_position)
for _check in CATALOG:
    _check["category"] = next(
        group for group, names in GROUPS if _check["name"] in names
    )
CATALOG.sort(key=lambda c: _position[c["name"]])

BY_NAME = {c["name"]: c for c in CATALOG}
LIBRARY_CHECKS = {c["name"] for c in CATALOG} - OWN_CHECKS - HEALTH_CHECKS
VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-[a-z]*(\d+))?$")


def catalog_view() -> dict:
    return {"categories": CATEGORIES, "checks": CATALOG}


def standard_selection() -> list[dict]:
    """The checks that are on by default, each with the settings shown in the catalog."""
    return [{"name": c["name"], "params": {}} for c in CATALOG if c["default_on"]]


# ----------------------------------------------------------------------------------------------------------------
# Turning a selection into a plan
# ----------------------------------------------------------------------------------------------------------------


class ReadinessError(Exception):
    """A selection that cannot be run (an unknown check, a missing setting)."""


def _coerce(spec: dict, value: Any) -> Any:
    kind = spec["type"]
    if kind == "int":
        if isinstance(value, bool) or not str(value).strip().lstrip("-").isdigit():
            raise ReadinessError(f"'{spec['label']}' must be a whole number")
        number = int(value)
        if ("min" in spec and number < spec["min"]) or (
            "max" in spec and number > spec["max"]
        ):
            raise ReadinessError(
                f"'{spec['label']}' must be between {spec.get('min')} and {spec.get('max')}"
            )
        return number
    if kind == "bool":
        return value is True or str(value).lower() in ("true", "yes", "1")
    if kind == "list":
        if isinstance(value, str):
            value = [v.strip() for v in value.split(",") if v.strip()]
        if not isinstance(value, list):
            raise ReadinessError(f"'{spec['label']}' must be a list")
        return [str(v) for v in value]
    text = str(value).strip()
    if len(text) > 300 or any(ord(c) < 32 for c in text):
        raise ReadinessError(f"'{spec['label']}' is not valid")
    return text


def _nest(flat: dict) -> dict:
    """{'rsa.key_size': 2048} -> {'rsa': {'key_size': 2048}}"""
    nested: dict = {}
    for key, value in flat.items():
        node = nested
        *parents, leaf = key.split(".")
        for parent in parents:
            node = node.setdefault(parent, {})
        node[leaf] = value
    return nested


def _settle(
    spec: dict, given: dict, target_version: str | None, nest: bool = True
) -> dict:
    """One set of settings for a check, checked against its catalog entry. Raises ReadinessError."""
    flat: dict = {}
    for param in spec["params"]:
        key = param["key"]
        if key in given and given[key] not in (None, ""):
            flat[key] = _coerce(param, given[key])
        elif param.get("send_default"):  # the library's own default would be too strict
            flat[key] = param["default"]
        if param.get("required") and key not in flat:
            raise ReadinessError(
                f"The check '{spec['label']}' needs '{param['label']}'"
            )
        if param.get("from_target") and target_version and key not in flat:
            flat[key] = target_version
    return _nest(flat) if nest else flat


def build_plan(
    selection: list[dict], target_version: str | None = None
) -> list[tuple[str, dict]]:
    """The ordered (check, settings) list to run. Settings left out take the catalog default only where the library
    would otherwise skip the check; the library's own defaults apply to the rest. Raises ReadinessError.
    """
    if target_version and not VERSION.match(target_version):
        raise ReadinessError(
            f"'{target_version}' is not a PAN-OS version like 11.1.4 or 10.2.7-h3"
        )
    plan: list[tuple[str, dict]] = []
    seen = set()
    for item in selection:
        name = item["name"]
        if name in RETIRED:
            continue
        spec = BY_NAME.get(name)
        if spec is None:
            raise ReadinessError(f"There is no readiness check called '{name}'")
        if name in seen:
            continue
        seen.add(name)
        given = item.get("params") or {}
        if spec.get("repeat"):
            rows = given.get("rows") if isinstance(given.get("rows"), list) else [given]
            settled = [
                _settle(spec, row, target_version)
                for row in rows
                if isinstance(row, dict)
                and any(v not in (None, "", [], False) for v in row.values())
            ]
            if not settled:
                first = next(p for p in spec["params"] if p.get("required"))
                raise ReadinessError(
                    f"The check '{spec['label']}' needs '{first['label']}'"
                )
            plan.append((name, {"rows": settled}))
            continue
        flat = _settle(spec, given, target_version, nest=False)
        if name in NEEDS_TARGET and not target_version:
            continue  # nothing to check against: left out rather than reported as skipped
        plan.append((name, _nest(flat)))
    if target_version:  # the checks that exist because of a target version
        for name in sorted(NEEDS_TARGET - seen):
            plan.append((name, {}))
    return plan


def selection_from_dialect(config: list | None) -> list[dict]:
    """A selection from the library's own configuration list (strings and single-key dicts, `!name` to leave one out),
    which is what --config-path files use."""
    config = [
        c
        for c in config or []
        if (next(iter(c)) if isinstance(c, dict) else str(c)).lstrip("!") not in RETIRED
    ]
    parsed = ConfigParser(
        valid_elements=set(BY_NAME),
        requested_config=config,
        explicit_elements=set(),
    ).prepare_config()
    selection = []
    for item in parsed:
        if isinstance(item, dict):
            name, params = next(iter(item.items()))
            selection.append({"name": name, "params": _flatten(params or {})})
        else:
            selection.append({"name": item, "params": {}})
    # the library hands them back in no particular order: use the catalog's, so every run goes the same way
    position = {c["name"]: i for i, c in enumerate(CATALOG)}
    return sorted(selection, key=lambda item: position[item["name"]])


def _flatten(params: dict, prefix: str = "") -> dict:
    flat = {}
    for key, value in params.items():
        if isinstance(value, dict):
            flat.update(_flatten(value, f"{prefix}{key}."))
        else:
            flat[f"{prefix}{key}"] = value
    return flat


# ----------------------------------------------------------------------------------------------------------------
# Running a plan on one device
# ----------------------------------------------------------------------------------------------------------------


def _result(status: str, reason: str = "") -> dict:
    return {"state": status == SUCCESS, "status": status, "reason": reason}


def device_context(
    proxy, backup_path: pathlib.Path | None = None, address: str = ""
) -> dict:
    """What the device is, read once: it decides which checks apply. Never raises."""
    context: dict = {"backup_path": backup_path, "address": address, "ha": {}}
    try:
        info = proxy.op_parser("show system info").get("system") or {}
        context.update(
            family=info.get("family"),
            model=info.get("model"),
            sw_version=info.get("sw-version"),
            serial=info.get("serial"),
            system_mode=str(info.get("system-mode", "")).lower(),
            vm_cores=info.get("vm-cores"),
            vm_mode=info.get("vm-mode"),
            vm_mem_kb=info.get("vm-mem"),
            hostname=info.get("hostname"),
            is_vm=str(info.get("family", "")).lower() == "vm",
            is_panorama=str(info.get("system-mode", "")).lower() == "panorama"
            or str(info.get("model", "")).startswith(("M-", "Panorama")),
        )
    except Exception as e:
        log.warning(f"Could not read the device's identity before the checks: {e}")
    context["ha"] = read_ha(proxy)
    return context


def not_applicable(name: str, context: dict) -> str | None:
    """Why a check cannot apply to this device, or None."""
    ha = context.get("ha") or {}
    scope = BY_NAME[name]["scope"]
    if context.get("is_panorama") and scope == "firewall":
        return "Panorama: this check is for firewalls."
    if context.get("is_panorama") is False and scope == "panorama":
        return "Firewall: this check is for Panorama."
    if name == "ha" and ha.get("enabled") is False:
        return "Standalone firewall: there is no HA pair to check."
    if name == "environmentals" and context.get("is_vm"):
        return "Virtual machine: it has no hardware sensors."
    return None


def _parse_version(text: str | None):
    match = VERSION.match(text or "")
    if not match:
        return None
    major, minor, patch, hotfix = match.groups()
    return int(major), int(minor), int(patch), int(hotfix or 0)


def _images(proxy) -> dict:
    """The software images the firewall knows, by version, with whether each is downloaded. Read from the firewall itself
    ('request system software info'): the update server is not asked."""
    answer = proxy.op_parser("request system software info")
    entries = ((answer or {}).get("sw-updates") or {}).get("versions", {}).get(
        "entry"
    ) or []
    if isinstance(entries, dict):
        entries = [entries]
    return {
        e["version"]: e for e in entries if isinstance(e, dict) and e.get("version")
    }


def check_ha_peer(proxy, context, params) -> dict:
    """The HA link and sync, read from the device's own HA state: the HA check for a Panorama, which the library's does not know."""
    ha = context.get("ha") or {}
    if not ha.get("enabled"):
        return _result(SKIPPED, "Standalone firewall: there is no HA peer to check.")
    problems = []
    if ha.get("peer_link") and ha["peer_link"] != "up":
        problems.append(f"the link to the peer is {ha['peer_link']}")
    if ha.get("peer_state") in (None, "unknown"):
        problems.append("the peer's state is unknown (it may be unreachable)")
    sync = ha.get("sync")
    if sync and sync not in ("synchronized", "unknown"):
        problems.append(f"the configuration is {sync}")
    if not problems:
        return _result(SUCCESS)
    text = "; ".join(problems)
    return _result(FAIL, text[0].upper() + text[1:] + ".")


# The base image of each PAN-OS release, which a later release of it is installed over: the .0 release, except for
# 12.1 and 12.2, whose first public release is 12.1.2 and 12.2.2 (there is no 12.1.0, 12.1.1 or 12.2.0 to download).
BASE_IMAGE = {
    (11, 1): (11, 1, 0),
    (11, 2): (11, 2, 0),
    (12, 1): (12, 1, 2),
    (12, 2): (12, 2, 2),
}


def _base_image(version) -> tuple | None:
    """The base image a target needs, or None when the target is that image itself (or earlier)."""
    if not version:
        return None
    base = BASE_IMAGE.get(version[:2], (version[0], version[1], 0))
    return base if version[:3] > base else None


def check_target_image(proxy, context, params) -> dict:
    target = params.get("target_version")
    if not target:
        return _result(SKIPPED, "No target version was chosen.")
    wanted = _parse_version(target)
    try:
        images = _images(proxy)
    except Exception as e:
        return _result(
            ERROR, f"The software images on the firewall could not be read: {e}"
        )
    image = (
        images.get(target) or {}
    )  # a version the firewall does not list is not downloaded
    missing = []
    if str(image.get("downloaded", "")).lower() != "yes":
        missing.append(target)
    running = _parse_version(context.get("sw_version"))
    base = _base_image(wanted)
    if base and not (running and running[:2] == wanted[:2]):
        name = ".".join(str(n) for n in base)
        if str((images.get(name) or {}).get("downloaded", "")).lower() != "yes":
            missing.append(f"{name} (the base image)")
    if missing:
        return _result(FAIL, "Not downloaded yet: " + ", ".join(missing) + ".")
    return _result(SUCCESS)


# The oldest content release each PAN-OS release line accepts, as published by Palo Alto Networks. Keyed by (major,
# minor); an entry in MIN_CONTENT_FROM raises the minimum from that release of the line on.
MIN_CONTENT = {(11, 1): 8761, (11, 2): 8902, (12, 1): 9007, (12, 2): 9007}
MIN_CONTENT_FROM = {(12, 2): {(12, 2, 4): 9157}}


def minimum_content(target: str) -> int | None:
    version = _parse_version(target)
    if not version or version[:2] not in MIN_CONTENT:
        return None
    minimum = MIN_CONTENT[version[:2]]
    for start, needed in MIN_CONTENT_FROM.get(version[:2], {}).items():
        if version[:3] >= start:
            minimum = max(minimum, needed)
    return minimum


# From the release notes, "Changes to Default Behavior": 12.1.2 needs 8 GB of memory on a virtual firewall (with 8 to 14 GB
# the session capacity is reduced) and a 224 GB disk on a virtual Panorama; 12.2.2 needs 14 GB of memory.
VM_MEMORY_GB = (
    (12, 2, 2, 14),
    (12, 1, 2, 8),
)  # (major, minor, patch, GB), the highest first
VM_PANORAMA_DISK_GB = 224
VM_SESSION_REDUCING_GB = 14


def _disk_gigabytes(text: str) -> float:
    """The size of the disk, taken as the sum of its partitions in 'show system disk-space' (the virtual disk itself is
    not shown)."""
    units = {"K": 1 / 1024 / 1024, "M": 1 / 1024, "G": 1, "T": 1024}
    total = 0.0
    for line in text.splitlines():
        cells = line.split()
        if len(cells) >= 6 and (
            cells[0] == "/dev/root" or cells[0].startswith("/dev/sd")
        ):
            number, unit = cells[1][:-1], cells[1][-1:].upper()
            try:
                total += float(number) * units[unit]
            except (ValueError, KeyError):
                continue
    return total


def check_vm_memory(proxy, context, params) -> dict:
    target_text = params.get("target_version")
    target = _parse_version(target_text)
    if target is None:
        return _result(SKIPPED, "No target version was chosen.")
    if not context.get("is_vm"):
        return _result(SKIPPED, "This is not a virtual firewall.")
    try:
        memory = int(context.get("vm_mem_kb")) / 1024 / 1024
    except (TypeError, ValueError):
        return _result(
            SKIPPED, "The memory of this virtual firewall could not be read."
        )
    needed = next(
        (gb for *version, gb in VM_MEMORY_GB if target[:3] >= tuple(version)), None
    )
    if needed is None:
        return _result(
            SKIPPED, f"{target_text} has no memory requirement for a virtual firewall."
        )
    if (
        memory < needed - 0.5
    ):  # the memory shown is a little under the size given to the machine
        return _result(
            FAIL,
            f"{target_text} needs at least {needed} GB of memory and this virtual firewall has {memory:.0f} GB.",
        )
    if needed < VM_SESSION_REDUCING_GB and memory < VM_SESSION_REDUCING_GB - 0.5:
        return _result(
            WARNING,
            f"This virtual firewall has {memory:.0f} GB of memory: it meets the minimum of {needed} GB for {target_text}, "
            "but with 8 to 14 GB the session capacity is reduced.",
        )
    return _result(SUCCESS, f"{memory:.0f} GB of memory (minimum {needed} GB).")


def check_panorama_disk(proxy, context, params) -> dict:
    target_text = params.get("target_version")
    target = _parse_version(target_text)
    if target is None:
        return _result(SKIPPED, "No target version was chosen.")
    if not (context.get("is_panorama") and context.get("vm_mode")):
        return _result(SKIPPED, "This is not a virtual Panorama.")
    if target[:3] < (12, 1, 2):
        return _result(
            SKIPPED, f"{target_text} has no disk requirement for a virtual Panorama."
        )
    gigabytes = _disk_gigabytes(_text(proxy.op_parser("show system disk-space")))
    if gigabytes == 0:
        return _result(
            SKIPPED, "The disk size of this virtual Panorama could not be read."
        )
    if gigabytes < VM_PANORAMA_DISK_GB * 0.8:
        return _result(
            WARNING,
            f"{target_text} needs a virtual Panorama with a {VM_PANORAMA_DISK_GB} GB disk, and about {gigabytes:.0f} GB "
            f"of disk partitions were found. Confirm the disk size, and migrate the disk to {VM_PANORAMA_DISK_GB} GB "
            "before the upgrade if it is smaller.",
        )
    return _result(
        SUCCESS,
        f"About {gigabytes:.0f} GB of disk found (minimum {VM_PANORAMA_DISK_GB} GB).",
    )


def check_content_minimum(proxy, context, params) -> dict:
    target = params.get("target_version")
    if not target:
        return _result(SKIPPED, "No target version was chosen.")
    needed = minimum_content(target)
    if needed is None:
        return _result(
            SKIPPED,
            f"The minimum content release for {target} is not known to this tool.",
        )
    installed = proxy.get_content_db_version()
    match = re.match(r"(\d+)", installed or "")
    if not match:
        return _result(
            ERROR, f"Could not read the installed content version ('{installed}')."
        )
    if int(match.group(1)) < needed:
        return _result(
            FAIL,
            f"Content release {match.group(1)} is installed; {target} needs {needed} or later.",
        )
    return _result(SUCCESS, f"Content release {match.group(1)} (minimum {needed}).")


def check_recent_backup(proxy, context, params) -> dict:
    folder = context.get("backup_path")
    if not folder:
        return _result(SKIPPED, "No backup folder is set.")
    days = int(params.get("max_age_days") or 30)
    names = [
        n
        for n in (
            context.get("serial"),
            (context.get("address") or "").replace(":", "-"),
        )
        if n
    ]
    newest = 0.0
    for sub in ("device-states", "configurations"):
        for path in (
            (pathlib.Path(folder) / sub).glob("*")
            if (pathlib.Path(folder) / sub).is_dir()
            else []
        ):
            if any(
                f"_{n}_" in path.name or path.name.startswith(f"{n}_") for n in names
            ):
                newest = max(newest, path.stat().st_mtime)
    if not newest:
        return _result(
            FAIL, "No device state or configuration export of this firewall was found."
        )
    age = (time.time() - newest) / 86400
    if age > days:
        return _result(FAIL, f"The newest export is {age:.0f} days old (limit {days}).")
    return _result(SUCCESS)


def _text(value) -> str:
    return value if isinstance(value, str) else json.dumps(value, default=str)


def _percent_used(proxy) -> dict[str, int]:
    """Used percentage per mount point, from 'show system disk-space'."""
    used: dict[str, int] = {}
    for row in _text(proxy.op_parser("show system disk-space")).splitlines()[1:]:
        cells = row.split()
        if len(cells) >= 6 and cells[4].endswith("%") and cells[4][:-1].isdigit():
            used[cells[5]] = int(cells[4][:-1])
    return used


def check_disk_usage(proxy, context, params) -> dict:
    limits = {
        "/": int(params.get("root") or 95),
        "/dev/shm": int(params.get("shm") or 85),
        "/opt/panrepo": int(params.get("panrepo") or 80),
        "/opt/pancfg": int(params.get("pancfg") or 90),
        "/opt/panlogs": int(params.get("panlogs") or 97),
    }
    used = _percent_used(proxy)
    over = [
        f"{mount} is {used[mount]}% full (limit {limit}%)"
        for mount, limit in limits.items()
        if used.get(mount, 0) > limit
    ]
    if not used:
        return _result(ERROR, "The disk usage could not be read.")
    within = ", ".join(
        f"{m} {used[m]}% (limit {limit}%)"
        for m, limit in limits.items()
        if m in used and used[m] <= limit
    )
    if over:
        # every partition is reported, not only the ones over their limit
        text = "; ".join(over).capitalize() + "."
        return _result(
            FAIL, text + (f" Within their limits: {within}." if within else "")
        )
    return _result(
        SUCCESS,
        ", ".join(
            f"{m} {used[m]}% (limit {limit}%)"
            for m, limit in limits.items()
            if m in used
        ),
    )


def check_expired_certificates(proxy, context, params) -> dict:
    warn_days = int(params.get("warn_days") or 0)
    try:
        certificates = proxy.get_certificates()
    except KeyError:
        certificates = {}  # no certificate section in the configuration
    now = time.time()
    expired, soon = [], []
    for name, cert in certificates.items():
        try:
            left = (float(cert.get("expiry-epoch")) - now) / 86400
        except (TypeError, ValueError):
            continue
        if left < 0:
            expired.append(
                f"{name} (expired {cert.get('not-valid-after', '')})".strip()
            )
        elif left <= warn_days:
            soon.append(f"{name} (expires in {left:.0f} days)")
    if expired:
        return _result(
            FAIL,
            "Expired: "
            + ", ".join(expired)
            + ("; expiring soon: " + ", ".join(soon) if soon else "")
            + ".",
        )
    if soon:
        return _result(FAIL, "Expiring soon: " + ", ".join(soon) + ".")
    return _result(
        SUCCESS,
        (
            f"{len(certificates)} certificates checked."
            if certificates
            else "No certificates are configured."
        ),
    )


def _master_key_fields(output) -> dict[str, str]:
    """The master key properties as {name without spaces, dashes or capitals: value}. The device answers in text
    ('Master key expires at: unspecified') or, through the API, as fields ('expire-at: 0').
    """
    pairs: list[tuple[str, str]] = []

    def walk(value, key=""):
        if isinstance(value, dict):
            for name, inner in value.items():
                walk(inner, str(name))
        elif isinstance(value, list):
            for inner in value:
                walk(inner, key)
        elif isinstance(value, str) and ":" in value and not key:
            for line in value.splitlines():
                name, _, rest = line.partition(":")
                if rest.strip():
                    pairs.append((name, rest.strip()))
        elif value is not None and key:
            pairs.append((key, str(value).strip()))

    walk(output)
    return {re.sub(r"[^a-z0-9]", "", n.lower()): v for n, v in pairs}


MASTER_KEY_DEFAULT = (
    "The master key is the default one. A non-default key is recommended. From PAN-OS 12.2.2 a default key starts a "
    "60-day grace period (extendable to a maximum of 120 days), after which commits and HA synchronization fail "
    "until a non-default key is set."
)
MASTER_KEY_CUSTOM = (
    "A non-default master key is set. Make sure you have this key: restoring a backup, a device state or a "
    "configuration after a rollback or in disaster recovery requires it."
)


def check_master_key(proxy, context, params) -> dict:
    """An advisory: it is a warning whatever the key is, with the advice that fits."""
    fields = _master_key_fields(proxy.op_parser("show system masterkey-properties"))
    default = next(
        (
            v
            for k, v in fields.items()
            if "default" in k and k.endswith(("key", "mkey"))
        ),
        "",
    ).lower()
    if default in ("yes", "no"):  # PAN-OS 12.2.2 and later say it outright
        return _result(
            WARNING, MASTER_KEY_DEFAULT if default == "yes" else MASTER_KEY_CUSTOM
        )
    if fields.get("onhsm", fields.get("masterkeyonhsm", "")).lower() == "yes":
        return _result(WARNING, MASTER_KEY_CUSTOM)
    expiry = next(
        (
            v
            for k, v in fields.items()
            if k.startswith(("expireat", "masterkeyexpires"))
        ),
        None,
    )
    if expiry is None:
        return _result(SKIPPED, "The device did not report its master key.")
    if expiry.lower() in ("unspecified", "0", "none", ""):
        return _result(WARNING, MASTER_KEY_DEFAULT)
    return _result(WARNING, MASTER_KEY_CUSTOM)


# The largest configuration file (MB) Palo Alto Networks recommends for each firewall model, from the article
# "How to mitigate configuration size reaching device capacity limit". Limits may rise in newer releases.
CONFIG_SIZE_LIMIT_MB = {
    "PA-410": 23, "PA-415": 18, "PA-440": 35, "PA-445": 35, "PA-450": 35, "PA-460": 35,
    "PA-820": 30, "PA-850": 30, "PA-1410": 35, "PA-1420": 35,
    "PA-3250": 40, "PA-3260": 40, "PA-3410": 35, "PA-3420": 35, "PA-3430": 50, "PA-3440": 50,
    "PA-5220": 86, "PA-5260": 86, "PA-5280": 86,
    "PA-5410": 55, "PA-5420": 55, "PA-5430": 55, "PA-5440": 55, "PA-5450": 65,
    "PA-5540": 105, "PA-5550": 105, "PA-5560": 105, "PA-5570": 105, "PA-5580": 105,
    "PA-7050": 125, "PA-7080": 125, "PA-7500": 125,
}  # fmt: skip


def _config_bytes(text) -> int | None:
    found = re.search(r"(\d+)\s*bytes", _text(text))
    return int(found.group(1)) if found else None


def _device_config_limit(proxy) -> int | None:
    """The largest configuration the firewall itself says it supports, in bytes (None when it says nothing or 0)."""
    try:
        text = _text(proxy.op_parser("debug management-server max-config-size show"))
    except Exception as e:
        log.info(f"The device did not report its maximum configuration size: {e}")
        return None
    found = re.search(r"Bytes\)\s*:\s*(0x[0-9a-fA-F]+|\d+)", text)
    return (int(found.group(1), 0) or None) if found else None


# The largest total configuration file (MB) of a Panorama, from "Total Configuration Size for Panorama". In Panorama
# mode it is 80 MB whatever the model; in Management Only mode it depends on the model. A virtual Panorama is 120 MB at
# 16 vCPUs and 128 GB of memory and 150 MB at 56 vCPUs and 256 GB: the smaller figure is used, as the size is not read.
PANORAMA_MODE_LIMIT_MB = 80
PANORAMA_MANAGEMENT_ONLY_LIMIT_MB = {
    "M-200": 120, "M-300": 150, "M-500": 120, "M-600": 150, "M-700": 180, "PANORAMA": 120,
}  # fmt: skip


def _committed_config_bytes(proxy) -> int | None:
    """The size of the last commit's configuration ('Committed Total Size' of show system last-commit-info)."""
    try:
        text = _text(proxy.op_parser("show system last-commit-info"))
    except Exception as e:
        log.info(f"The size of the last commit could not be read: {e}")
        return None
    found = re.search(r"configSize\W+(\d+)|Committed Total Size:\s*(\d+)", text)
    return int(found.group(1) or found.group(2)) if found else None


# The configuration size recommended for a virtual firewall by its memory (MB, the top of each recommended range):
# up to 20 MB for 2 vCPUs and about 4.5 to 6.5 GB (VM-50, VM-100), 25 to 35 MB for 4 to 8 vCPUs and 8 to 16 GB
# (VM-300, VM-500), 40 to 50 MB or more for 16 or more vCPUs and 32 GB or more (VM-700, VM-Flex).
def _vm_config_limit(context) -> tuple[int, str] | None:
    try:
        gigabytes = int(context.get("vm_mem_kb")) / 1024 / 1024
    except (TypeError, ValueError):
        return None
    if gigabytes < 7.5:
        return 20, "a firewall with up to 6.5 GB of memory"
    if gigabytes < 24:
        return 35, "a firewall with 8 to 16 GB of memory"
    return 50, "a firewall with 32 GB of memory or more"


def _check_panorama_config_size(proxy, context, params) -> dict:
    model = str(context.get("model") or "").upper()
    if context.get("system_mode") == "panorama":
        limit_mb, where = PANORAMA_MODE_LIMIT_MB, "the Panorama mode limit"
    else:
        limit_mb = PANORAMA_MANAGEMENT_ONLY_LIMIT_MB.get(model)
        where = "the Management Only mode limit"
    if limit_mb is None:
        return _result(
            SKIPPED,
            f"No maximum configuration size is known for {model or 'this Panorama'}.",
        )
    size = _committed_config_bytes(proxy)
    if size is None:
        return _result(
            ERROR, "The size of the configuration could not be read from the device."
        )
    threshold = params.get("threshold", 90)
    percent = size * 100 / (limit_mb * 1024 * 1024)
    shown = f"The committed configuration is {size / 1024 / 1024:.1f} MB, {percent:.0f}% of {where} ({limit_mb} MB)."
    return _result(
        FAIL if percent > threshold else SUCCESS,
        shown + (f" The threshold is {threshold}%." if percent > threshold else ""),
    )


def _check_vm_config_size(proxy, context, params) -> dict:
    """Advisory: a virtual firewall has no fixed limit, so a size near the recommended one is a warning, never a failure."""
    sized = _vm_config_limit(context)
    if sized is None:
        return _result(
            SKIPPED,
            "The memory of this virtual firewall is not known, so no recommended size applies.",
        )
    limit_mb, tier = sized
    size = _committed_config_bytes(proxy)
    if size is None:
        return _result(
            ERROR, "The size of the configuration could not be read from the device."
        )
    threshold = params.get("threshold", 90)
    percent = size * 100 / (limit_mb * 1024 * 1024)
    shown = f"The committed configuration is {size / 1024 / 1024:.1f} MB, {percent:.0f}% of the {limit_mb} MB recommended for {tier}."
    if percent > threshold:
        return _result(
            WARNING,
            shown
            + " A larger configuration may slow commits and use more management memory: consider more memory for the virtual firewall or a smaller configuration.",
        )
    return _result(SUCCESS, shown)


def check_config_size(proxy, context, params) -> dict:
    if context.get("is_panorama"):
        return _check_panorama_config_size(proxy, context, params)
    if context.get("is_vm"):
        return _check_vm_config_size(proxy, context, params)
    """The candidate configuration against the largest the firewall supports: the limit the device reports, or else the
    size Palo Alto Networks recommends for the model."""
    model = str(context.get("model") or "")
    limit = _device_config_limit(proxy)
    where = "the limit of the firewall"
    if limit is None:
        limit_mb = CONFIG_SIZE_LIMIT_MB.get(model.upper())
        if limit_mb is None:
            return _result(
                SKIPPED,
                f"No maximum configuration size is known for {model or 'this device'}.",
            )
        limit, where = limit_mb * 1024 * 1024, "the recommended size"
    threshold = params.get("threshold", 90)
    size = _config_bytes(
        proxy.op_parser("show management-server candidate config-size")
    )
    if size is None:
        return _result(ERROR, "The device did not report its configuration size.")
    percent = size * 100 / limit
    shown = f"The candidate configuration is {size / 1024 / 1024:.1f} MB, {percent:.0f}% of {where} ({limit / 1024 / 1024:.0f} MB)."
    if percent > threshold:
        return _result(FAIL, f"{shown} The threshold is {threshold}%.")
    return _result(SUCCESS, shown)


def check_ha_preemption(proxy, context, params) -> dict:
    """Preemption off on both devices of an HA pair: a device that takes the active role back in the middle of an
    upgrade causes a failover nobody planned. Reads the device's own HA state, on a firewall and on a Panorama.
    """
    answer = proxy.op_parser("show high-availability state") or {}
    if str(answer.get("enabled", "")).lower() != "yes":
        return _result(SKIPPED, "HA is not set up on this device.")
    group = (
        answer.get("group") if isinstance(answer.get("group"), dict) else answer
    )  # a firewall nests it
    local = (group.get("local-info") or {}).get("preemptive")
    peer = (group.get("peer-info") or {}).get("preemptive")
    local = None if local is None else str(local).lower()
    peer = None if peer is None else str(peer).lower()
    if local is None:
        return _result(
            SKIPPED, "The device does not report whether preemption is enabled."
        )
    enabled = [
        who
        for who, value in (("this device", local), ("its peer", peer))
        if value == "yes"
    ]
    if enabled:
        return _result(
            FAIL,
            f"Preemption is enabled on {' and on '.join(enabled)}. Disable it to prevent an unwanted failover during the upgrade.",
        )
    note = "" if peer is not None else " The peer did not report its setting."
    return _result(SUCCESS, "Preemption is disabled." + note)


def check_chassis_ready(proxy, context, params) -> dict:
    """The chassis answers 'yes' once its data plane is up. A device that does not know the command is skipped."""
    try:
        text = _text(proxy.op_parser("show chassis-ready")).strip().strip('"').lower()
    except Exception as e:
        log.info(f"The device did not answer show chassis-ready: {e}")
        return _result(
            SKIPPED, "This device does not report whether its chassis is ready."
        )
    if text.startswith("yes"):
        return _result(SUCCESS, "The data plane is ready.")
    if text.startswith("no"):
        return _result(
            FAIL, "The data plane is not ready: it has not finished starting."
        )
    return _result(SKIPPED, "This device does not report whether its chassis is ready.")


def check_scheduled_backup(proxy, context, params) -> dict:
    configuration = proxy.op_parser("show config running")
    if "scheduled-config-export" in _text(configuration):
        return _result(SUCCESS)
    return _result(FAIL, "No scheduled configuration export is set up.")


def _cloud_lines(text: str) -> list[str]:
    return [
        line.split(":", 1)[1].strip()
        for line in text.splitlines()
        if line.strip().startswith("Cloud connection")
    ]


def check_url_cloud_connectivity(proxy, context, params) -> dict:
    status = (proxy.op_parser("show url-cloud status") or {}).get(
        "url-cloud-status"
    ) or {}
    if str(status.get("license", "")).lower() not in ("valid", ""):
        return _result(SKIPPED, f"URL filtering license: {status.get('license')}.")
    connection = str(status.get("cloud-connection", "")).lower()
    if connection == "connected":
        return _result(SUCCESS)
    return _result(
        FAIL, f"The URL filtering cloud connection is {connection or 'not reported'}."
    )


def check_mlav_connectivity(proxy, context, params) -> dict:
    states = [
        s.lower()
        for s in _cloud_lines(_text(proxy.op_parser("show mlav cloud-status")))
    ]
    if not states:
        return _result(SKIPPED, "The firewall reports no MLAV cloud service.")
    if all(s == "connected" for s in states):
        return _result(SUCCESS)
    return _result(
        FAIL, "The MLAV cloud connection is " + ", ".join(sorted(set(states))) + "."
    )


def check_advanced_services_connectivity(proxy, context, params) -> dict:
    output = proxy.op_parser("show ctd-agent status security-client")
    text = (
        "\n".join(output["member"])
        if isinstance(output, dict) and isinstance(output.get("member"), list)
        else _text(output.get("member") if isinstance(output, dict) else output)
    )
    clients, down = 0, []
    for block in re.split(r"(?m)^(?=Security Client )", text):
        name = re.match(r"Security Client (\w+)", block)
        states = _cloud_lines(block)
        if not name or not states:
            continue
        clients += 1
        if any(s.lower() != "connected" for s in states):
            down.append(name.group(1))
    if not clients:
        return _result(SKIPPED, "The firewall reports no Advanced Services connection.")
    if down:
        return _result(FAIL, "Not connected: " + ", ".join(down) + ".")
    return _result(SUCCESS, f"{clients} connections up.")


def check_ace_connectivity(proxy, context, params) -> dict:
    text = _text(proxy.op_parser("show cloud-appid connection-to-cloud"))
    if "license check failed" in text.lower():
        return _result(
            SKIPPED, "The firewall is not licensed for the App-ID Cloud Engine."
        )
    state = re.search(r"Cloud connection:\s*(\S+)", text)
    if not state:
        return _result(
            SKIPPED, "The firewall reports no App-ID Cloud Engine connection."
        )
    if state.group(1).lower() == "connected":
        return _result(SUCCESS)
    return _result(FAIL, f"The App-ID Cloud Engine connection is {state.group(1)}.")


_MONTHS = {
    m: n
    for n, m in enumerate(
        (
            "Jan",
            "Feb",
            "Mar",
            "Apr",
            "May",
            "Jun",
            "Jul",
            "Aug",
            "Sep",
            "Oct",
            "Nov",
            "Dec",
        ),
        1,
    )
}


def crash_files(
    text: str, now: datetime.datetime
) -> list[tuple[str, datetime.datetime]]:
    """The crash files in the output of `show system files` (an `ls -l` of each crash folder): path and time. A file
    from the last six months shows a time and no year, so it gets the latest year that does not put it in the future.
    """
    found, folder = [], ""
    for line in text.splitlines():
        line = line.rstrip()
        if line.endswith(":") and line.startswith("/"):
            folder = line[:-1].rstrip("/")
            continue
        cells = line.split()
        if len(cells) < 9 or not line.startswith("-") or cells[5] not in _MONTHS:
            continue  # a folder, a total, or not a file
        month, day, when = _MONTHS[cells[5]], int(cells[6]), cells[7]
        try:
            if ":" in when:
                hour, minute = (int(x) for x in when.split(":"))
                stamp = datetime.datetime(now.year, month, day, hour, minute)
                if stamp > now + datetime.timedelta(days=1):
                    stamp = stamp.replace(year=now.year - 1)
            else:
                stamp = datetime.datetime(int(when), month, day)
        except ValueError:
            continue
        found.append((f"{folder}/{' '.join(cells[8:])}", stamp))
    return found


def check_recent_crashes(proxy, context, params) -> dict:
    days = int(params.get("max_age_days") or 3)
    text = _text(proxy.op_parser("show system files"))
    if "/var/cores" not in text and "/cores" not in text:
        return _result(ERROR, "The crash folders could not be read.")
    now = datetime.datetime.now()
    files = crash_files(text, now)
    recent = sorted(
        (f for f in files if f[1] >= now - datetime.timedelta(days=days)),
        key=lambda f: f[1],
        reverse=True,
    )
    if recent:
        listed = ", ".join(f"{path} ({when:%d %b %H:%M})" for path, when in recent[:5])
        more = f" and {len(recent) - 5} more" if len(recent) > 5 else ""
        return _result(
            FAIL,
            f"{len(recent)} crash file{'s' if len(recent) != 1 else ''} from the last {days} days: {listed}{more}.",
        )
    older = len(files) - len(recent)
    return _result(
        SUCCESS,
        f"No crash files from the last {days} days"
        + (f" ({older} older)." if older else "."),
    )


def check_config_locks(proxy, context, params) -> dict:
    """Panorama has no virtual systems, so the library's lock query (which names them) does not apply there."""
    held = []
    for kind, label in (("config-locks", "configuration"), ("commit-locks", "commit")):
        entries = (proxy.op_parser(f"show {kind}") or {}).get(kind) or {}
        entry = entries.get("entry") if isinstance(entries, dict) else None
        for item in entry if isinstance(entry, list) else [entry] if entry else []:
            owner = item.get("name") if isinstance(item, dict) else None
            held.append(f"a {label} lock" + (f" held by {owner}" if owner else ""))
    if held:
        return _result(FAIL, "There is " + ", and ".join(held) + ".")
    return _result(SUCCESS)


# The PAN-OS versions that include the G2 root certificate: the first release of each train that has it (11.2 and
# everything after it has it from the start).
ROOT_CERT_FIXED = {
    (10, 1): (10, 1, 14),
    (10, 2): (10, 2, 11),
    (11, 0): (11, 0, 5),
    (11, 1): (11, 1, 4),
}


def root_certificate_fixed(version: tuple) -> bool:
    if version[:2] >= (11, 2):
        return True
    need = ROOT_CERT_FIXED.get(version[:2])
    return bool(need and version[:3] >= need)


def check_root_certificate(proxy, context, params) -> dict:
    running = context.get("sw_version")
    version = _parse_version(running)
    if not version:
        return _result(ERROR, f"Could not read the PAN-OS version ('{running}').")
    if root_certificate_fixed(version):
        return _result(SUCCESS, f"PAN-OS {running} includes the G2 root certificate.")
    days = (ROOT_CERT_DEADLINE - datetime.date.today()).days
    when = (
        f"in {days} days, on 30 April 2027"
        if days > 0
        else "on 30 April 2027, which has passed"
    )
    need = ROOT_CERT_FIXED.get(version[:2])
    upgrade = (
        "{}.{}.{} or later, or 11.2 or 12.1 or later".format(*need)
        if need
        else "10.1.14, 10.2.11, 11.0.5 or 11.1.4 or later, or 11.2 or 12.1 or later"
    )
    return _result(
        FAIL,
        f"PAN-OS {running} does not include the G2 root certificate: connections to the Palo Alto Networks cloud services "
        f"stop {when}. Upgrade to {upgrade}.",
    )


def check_device_certificate(proxy, context, params) -> dict:
    try:
        answer = proxy.op_parser("show device-certificate status")
    except Exception as e:
        if "superuser" in str(e).lower():
            return _result(
                SKIPPED, "Reading the device certificate needs a superuser login."
            )
        raise
    info = (
        (answer or {}).get("device-certificate") if isinstance(answer, dict) else None
    )
    if not isinstance(info, dict):
        return _result(FAIL, "The device reports no device certificate.")
    validity = str(info.get("validity", "")).strip()
    if str(info.get("status", "")).lower() != "success" or validity.lower() != "valid":
        reason = (
            info.get("msg") or f"The device certificate is {validity or 'not valid'}."
        )
        return _result(
            FAIL,
            f"{reason} (valid until {info.get('not_valid_after', 'unknown')})".strip(),
        )
    try:
        left = int(info.get("seconds-to-expire")) / 86400
    except (TypeError, ValueError):
        return _result(SUCCESS)
    warn = int(params.get("warn_days") or 0)
    if left <= warn:
        return _result(
            FAIL,
            f"The device certificate expires in {left:.0f} days, on {info.get('not_valid_after', '')}.",
        )
    return _result(SUCCESS, f"Valid until {info.get('not_valid_after', '')}.")


def check_custom_command(proxy, context, params) -> dict:
    command, text = params.get("command") or "", str(params.get("text") or "")
    try:
        output = commands_module.run(proxy._fw, command)
    except commands_module.CommandError as e:
        return _result(ERROR, str(e))
    found = text.lower() in output.lower()
    if params.get("absent"):
        return (
            _result(FAIL, f"'{text}' appears in the output.")
            if found
            else _result(SUCCESS)
        )
    return (
        _result(SUCCESS) if found else _result(FAIL, f"'{text}' is not in the output.")
    )


OWN_RUNNERS = {
    "device_root_certificate_issue": check_root_certificate,
    "device_certificate": check_device_certificate,
    "target_image": check_target_image,
    "recent_backup": check_recent_backup,
    "content_minimum": check_content_minimum,
    "disk_usage": check_disk_usage,
    "expired_certificates": check_expired_certificates,
    "scheduled_backup": check_scheduled_backup,
    "master_key": check_master_key,
    "config_size": check_config_size,
    "chassis_ready": check_chassis_ready,
    "ha_preemption": check_ha_preemption,
    "vm_memory": check_vm_memory,
    "panorama_disk": check_panorama_disk,
    "url_cloud_connectivity": check_url_cloud_connectivity,
    "mlav_connectivity": check_mlav_connectivity,
    "advanced_services_connectivity": check_advanced_services_connectivity,
    "ace_connectivity": check_ace_connectivity,
    "recent_crashes": check_recent_crashes,
    "custom_commands": check_custom_command,
}


def row_label(name: str, row: dict) -> str:
    """How a row of a repeated check is named in its result."""
    if name == "arp_entry_exist":
        return str(row.get("ip", "")) + (
            f" on {row['interface']}" if row.get("interface") else ""
        )
    if name == "ip_sec_tunnel_status":
        return str(row.get("tunnel_name", ""))
    if name == "session_exist":
        return f"{row.get('source')} to {row.get('destination')} port {row.get('dest_port')}"
    if name == "custom_commands":
        return f"'{row.get('command')}'"
    return ", ".join(str(v) for v in row.values())


def run_rows(checks, name: str, rows: list[dict], context: dict) -> dict:
    """A repeated check: each row on its own, then one result. It fails if any row fails and says which."""
    outcomes = [
        (row_label(name, row), _run_one(checks, name, row, context)) for row in rows
    ]
    failed = [(label, r) for label, r in outcomes if status_of(r) == FAIL]
    broken = [(label, r) for label, r in outcomes if status_of(r) == ERROR]
    if failed or broken:
        status = FAIL if failed else ERROR
        detail = "; ".join(
            f"{label}: {r.get('reason') or 'did not pass'}"
            for label, r in failed + broken
        )
        passed = len(outcomes) - len(failed) - len(broken)
        return _result(status, f"{passed} of {len(outcomes)} as expected. {detail}")
    if all(status_of(r) == SKIPPED for _, r in outcomes):
        return outcomes[0][1]
    return _result(
        SUCCESS, "All as expected: " + ", ".join(label for label, _ in outcomes) + "."
    )


def run_one(checks, name: str, params: dict, context: dict) -> dict:
    """One check, never raising, and worded for the person reading it: only a P1 check fails; a finding of any other
    check is a warning. What the library calls an error (such as no NTP server being set) is a finding, not a failure
    of the tool; an own check that could not read what it needs still says so as an error.
    """
    result = _run_one(checks, name, params, context)
    status = presented(name, result)
    return result if status == status_of(result) else {**result, "status": status}


def presented(name: str, result: dict) -> str:
    """The status of a result as it is shown. Only a P1 check fails. Anything else that is not as it should be, and a
    check that could not read what it needs or could not run, is a warning: nothing is shown as an error.
    """
    status = status_of(result)
    if status == ERROR or (status == FAIL and priority_of(name) > 1):
        return WARNING
    return status


def _run_one(checks, name: str, params: dict, context: dict) -> dict:
    why = not_applicable(name, context)
    if why:
        return _result(SKIPPED, why)
    if isinstance(params.get("rows"), list):
        return run_rows(checks, name, params["rows"], context)
    try:
        if name == "config_locks" and context.get("is_panorama"):
            return check_config_locks(checks._node, context, params)
        if name == "ha" and context.get("is_panorama"):
            return check_ha_peer(
                checks._node, context, params
            )  # the library's HA check does not know Panorama
        if name in OWN_RUNNERS:
            return OWN_RUNNERS[name](
                checks._node,
                context,
                {**params, "target_version": context.get("target_version")},
            )
        if name == "cdss_and_panorama_certificate_issue":
            version = _parse_version(context.get("sw_version"))
            if version and version[:2] >= (
                11,
                2,
            ):  # the library's table of fixed releases stops at 11.1
                return _result(
                    SUCCESS, f"PAN-OS {context['sw_version']} is not affected."
                )
        library_config = [{name: params}] if params else [name]
        if name in HEALTH_CHECKS:
            return checks.run_health_checks(library_config)[name]
        try:
            result = checks.run_readiness_checks(library_config)[name]
        except KeyError as e:
            if name == "ntp_sync" and "synched" in str(
                e
            ):  # the firewall gave no NTP status at all: none is set up
                return _result(
                    FAIL,
                    "No NTP server is configured, or the firewall does not report its NTP status.",
                )
            raise
        if (
            name == "panorama"
            and "not configured with panorama" in str(result.get("reason", "")).lower()
        ):
            return _result(SKIPPED, "No Panorama is set up on this firewall.")
        return result
    except Exception as e:
        log.warning(f"Check {name} could not run: {e}")
        log.debug(
            f"Check {name} could not run", exc_info=True
        )  # the trace is for troubleshooting, not for the screen
        return _result(ERROR, f"The check could not run: {e}")


def run_plan(checks, plan: list[tuple[str, dict]], context: dict) -> dict[str, dict]:
    """The result of every check in the plan, in order. One failing to run does not stop the rest."""
    return {name: run_one(checks, name, params, context) for name, params in plan}


# ----------------------------------------------------------------------------------------------------------------
# Verdicts
# ----------------------------------------------------------------------------------------------------------------


def status_of(result: dict) -> str:
    status = result.get("status")
    if status in STATUSES:
        return status
    return (
        SUCCESS if result.get("state") else FAIL
    )  # a result saved before statuses were kept


# What to do when a check does not pass: the advice shown with a result and put in the exported reports.
REMEDIATION = {
    "ha": "Bring both firewalls to active/passive, with the link up and the configuration in sync. Resolve a suspended or non-functional peer first.",
    "candidate_config": "Commit or revert the pending changes before the upgrade.",
    "config_locks": "Ask the administrator who holds the lock to release it, or remove it.",
    "jobs": "Wait for the running jobs to finish.",
    "ntp_sync": "Configure a reachable NTP server and wait for the clock to synchronize.",
    "planes_clock_sync": "Fix the NTP configuration; the clocks then agree. If the difference stays above the limit, collect a tech support file and open a case with Palo Alto Networks Support (TAC).",
    "panorama": "Restore the connection to Panorama.",
    "expired_licenses": "Renew or remove the expired licenses.",
    "active_support": "Renew the support contract, and make sure the device can reach the update server.",
    "disk_usage": "Free space on the partition named in the result, or investigate what is filling it.",
    "environmentals": "Check the fan, power supply or temperature named in the result.",
    "certificates_requirements": "Replace the certificates that are weaker than required.",
    "expired_certificates": "Renew or remove the certificates named in the result.",
    "dynamic_updates": "Move the scheduled content update out of the upgrade window.",
    "content_version": "Install the content version the upgrade needs.",
    "content_minimum": "Install a newer content release before the upgrade.",
    "global_jumbo_frame": "Set the global jumbo-frame option as expected, or turn this check off.",
    "arp_entry_exist": "Check the neighbor and the link.",
    "ip_sec_tunnel_status": "Bring the tunnel up before the upgrade.",
    "session_exist": "Check the application or the path.",
    "target_image": "Download the target image, and its base image, to the device.",
    "recent_backup": "Export a device state or configuration with this tool.",
    "vm_memory": "Give the virtual firewall at least the memory the target release needs, as the result says, before the upgrade.",
    "panorama_disk": "Migrate the disk of the virtual Panorama to 224 GB before the upgrade.",
    "ha_preemption": "Disable preemption in the HA election settings of both devices to prevent an unwanted failover, commit, and turn it on again after the upgrade if you use it.",
    "chassis_ready": "Wait for the data plane to finish starting and run the check again. If it does not become ready, collect a tech support file and open a case with Palo Alto Networks Support (TAC).",
    "config_size": "Reduce the number of address, address group, service, service group, FQDN and EDL objects, and delete unused security and NAT policies. If the configuration still does not fit, talk to Palo Alto Networks about a larger platform.",
    "master_key": "Use a non-default master key (Device > Master Key and Diagnostics) and keep a copy of it in a safe place: restoring a backup, a device state or a configuration after a rollback or in disaster recovery requires it.",
    "scheduled_backup": "Set up a scheduled configuration export on Panorama (Panorama > Scheduled Config Export).",
    "device_root_certificate_issue": "Upgrade PAN-OS to 10.1.14, 10.2.11, 11.0.5, 11.1.4, 11.2, 12.1 or later before 30 April 2027.",
    "device_certificate": "Fetch a new device certificate (Device > Setup > Management > Device Certificate > Get certificate, which needs a one-time password from the Customer Support Portal) and check that the device can reach the certificate service.",
    "cdss_and_panorama_certificate_issue": "Follow Palo Alto Networks' advisory for the certificate.",
    "url_cloud_connectivity": "Check the device's route to the URL filtering cloud and the license.",
    "mlav_connectivity": "Check the device's route to the cloud services.",
    "advanced_services_connectivity": "Check the device's route to the Advanced Services clouds (WildFire, DNS Security and others).",
    "ace_connectivity": "Check the device's route to the App-ID Cloud Engine and its SaaS Security license.",
    "custom_commands": "Look at the command's output on the device: the text you gave is missing, or appears when it should not.",
    "recent_crashes": "Find out which process crashed and why before the upgrade; open a case with Palo Alto Networks Support (TAC) and attach a tech support file.",
}  # fmt: skip
# A Palo Alto Networks article for each check that has one, shown with the check's result whatever it is
_KB = "https://knowledgebase.paloaltonetworks.com/KCSArticleDetail?id="
_DOCS = "https://docs.paloaltonetworks.com/"
KB_ARTICLES = {
    "ha": _KB + "kA14u000000HELJCA4&lang=en_US",
    "panorama": _DOCS + "panorama/10-1/panorama-admin/troubleshooting/recover-managed-device-connectivity-to-panorama",
    "expired_licenses": _KB + "kA14u000000HArQCAW&lang=en_US",
    "active_support": _KB + "kA14u000000HArQCAW&lang=en_US",
    "recent_backup": _DOCS + "panorama/10-2/panorama-admin/administer-panorama/manage-panorama-and-firewall-configuration-backups/save-and-export-panorama-and-firewall-configurations",
    "scheduled_backup": _KB + "kA14u0000004OQ7CAM",
    "config_size": _KB + "kA14u000000bqUICAY&lang=en_US",
    "master_key": _DOCS + "pan-os/9-1/pan-os-admin/certificate-management/configure-the-master-key",
    "device_root_certificate_issue": ROOT_CERT_ADVISORY,
    "expired_certificates": _DOCS + "pan-os/11-1/pan-os-admin/certificate-management/obtain-certificates",
    "disk_usage": _KB + "kA10g000000ClaJCAS",
    "recent_crashes": _KB + "kA10g000000ClfUCAS",
    "url_cloud_connectivity": _DOCS + "advanced-url-filtering/administration/troubleshooting/pan-db-cloud-connectivity-issues",
    "mlav_connectivity": _KB + "kA14u000000HDuDCAW",
    "advanced_services_connectivity": _KB + "kA14u000000g1JMCAY",
    "ace_connectivity": _KB + "kA1Ki000000kA7TKAU",
}  # fmt: skip


def remediation_for(name: str, status: str) -> str:
    """The advice for a check that did not pass, followed by the check's article when it has one. A check that passed
    or was skipped gets only the article."""
    article = KB_ARTICLES.get(name)
    more = f"More information: {article}" if article else ""
    if status == SUCCESS or status == SKIPPED:
        return more
    if status == ERROR:
        advice = "The check could not read what it needs: make sure the device is reachable and the login can read it, then run it again."
    else:
        advice = REMEDIATION.get(name, "")
    return f"{advice} {more}".strip()


def status_label(name: str, status: str) -> str:
    """The word used for a result in reports: OK, BLOCKER (a failed P1 check), WARNING, NOTE, COULD NOT CHECK or SKIPPED."""
    if status == SUCCESS:
        return "OK"
    if status == SKIPPED:
        return "SKIPPED"
    if status == WARNING:
        return "WARNING"
    if status == ERROR:
        return "COULD NOT CHECK"
    return {1: "BLOCKER", 2: "WARNING", 3: "NOTE"}[priority_of(name)]


def priority_of(name: str) -> int:
    return BY_NAME[name]["priority"] if name in BY_NAME else 2


def summarize(results: dict[str, dict]) -> dict:
    """Counts and a verdict for one device. A skipped check is neither a pass nor a failure.

    The verdict follows the priority of what went wrong: a failed P1 check means not ready; a failed P2 check, or any
    check that could not run, means review; a failed P3 check is only noted (`advisories`).
    `by_priority` counts the open problems (failed or could not run) per priority, so a report can lead with P1.
    """
    counts = {s: 0 for s in STATUSES}
    by_priority = {name: 0 for name in PRIORITY_NAMES.values()}
    blocking = review = advisories = 0
    for name, result in results.items():
        status = presented(name, result)
        counts[status] += 1
        if status == WARNING:
            by_priority[PRIORITY_NAMES[priority_of(name)]] += 1
            if priority_of(name) == 3:
                advisories += 1
            else:
                review += 1
            continue
        if status not in (FAIL, ERROR):
            continue
        priority = priority_of(name)
        by_priority[PRIORITY_NAMES[priority]] += 1
        if status == FAIL and priority == 1:
            blocking += 1
        elif status == ERROR or priority == 2:
            review += 1
        else:
            advisories += 1
    failed = counts[FAIL] + counts[ERROR]
    problems = (
        failed + counts[WARNING]
    )  # everything that needs a look: failures and warnings
    verdict = "not_ready" if blocking else "review" if review else "ready"
    return {
        "counts": counts,
        "problems": problems,
        "failed": failed,
        "verdict": verdict,
        "by_priority": by_priority,
        "blockers": blocking,
        "warnings": review,
        "advisories": advisories,
    }


# ----------------------------------------------------------------------------------------------------------------
# Profiles: a saved choice of checks, settings and target version
# ----------------------------------------------------------------------------------------------------------------

PROFILES_FILE = "readiness-profiles.json"


def profiles_path(inventory_path) -> pathlib.Path | None:
    return (
        pathlib.Path(inventory_path).with_name(PROFILES_FILE)
        if inventory_path
        else None
    )


def load_profiles(path: pathlib.Path | None) -> dict[str, dict]:
    if not path or not pathlib.Path(path).exists():
        return {}
    try:
        data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError) as e:
        log.warning(f"Could not read {path}: {e}")
        return {}


def _write_profiles(path: pathlib.Path, profiles: dict):
    descriptor, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as fh:
            json.dump(profiles, fh, indent=2, sort_keys=True)
        os.replace(temp, path)
    except Exception:
        if os.path.exists(temp):
            os.unlink(temp)
        raise


def save_profile(
    path: pathlib.Path,
    name: str,
    selection: list[dict],
    target_version: str | None,
):
    build_plan(selection, target_version)  # refuses a selection that could not run
    profiles = load_profiles(path)
    profiles[name] = {
        "checks": selection,
        "target_version": target_version or "",
    }
    _write_profiles(path, profiles)


def delete_profile(path: pathlib.Path, name: str):
    profiles = load_profiles(path)
    if profiles.pop(name, None) is None:
        raise ReadinessError(f"There is no profile called '{name}'")
    _write_profiles(path, profiles)
