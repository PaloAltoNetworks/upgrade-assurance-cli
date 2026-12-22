"""A demo of the web interface that runs against made-up firewalls.

`assurance-cli web --demo` uses this: an inventory in a temporary folder and simulated work that reports progress
like the real thing (stages, percentages, the occasional failure), without connecting to anything. It is for trying
the interface, showing it to someone, and testing it. Nothing here touches a real device or a real inventory.
"""

import datetime
import json
import os
import pathlib
import random
import tempfile
import time
import types

from upgrade_assurance_cli.cli import actions as real_actions
from upgrade_assurance_cli.cli.discovery import DiscoveredFirewall
from upgrade_assurance_cli.cli import capacity_run, filenames
from upgrade_assurance_cli.cli.capacity_collect import DeviceSnapshot
from upgrade_assurance_cli.cli.limits import Limits
from upgrade_assurance_cli.cli.exporter import (
    BACKUP_SUBFOLDERS,
    TECH_SUPPORT_TIMEOUT,
    BackupTypeEnum,
)
from upgrade_assurance_cli.cli import commands_run
from upgrade_assurance_cli.cli import snapshots as snapshots_module
from upgrade_assurance_cli.cli.facts import facts_path, save_facts
from upgrade_assurance_cli.cli.progress import reporter_for, run_with_progress
from upgrade_assurance_cli.cli.results import DeviceResult
from upgrade_assurance_cli.web import demo_fleet, hub
from upgrade_assurance_cli.web.service import Service

DEMO_INVENTORY = demo_fleet.inventory_yaml()

FAILING = {
    "10.20.1.13",
    "10.20.3.32",
}  # these always fail, so the failure paths can be seen
LOGIN_ERROR = "Login rejected - check the username and password used for this device"
CHECKS = [
    "ha",
    "ntp_sync",
    "candidate_config",
    "expired_licenses",
    "disk_usage",
    "dynamic_updates",
    "jobs",
]


def _profile(device):
    """The made-up device behind an inventory entry: the estate's own, or a plain one for a device added in the demo."""
    known = demo_fleet.BY_HOST.get(device.hostname)
    if known:
        return known
    name = device.name or f"fw-{device.hostname.replace('.', '-')}"
    return demo_fleet.Device(
        device.hostname, name, "PA-3220", "10.2.9-h1", "standalone", "", site="regional"
    )


def _pause(low: float, high: float, rnd: random.Random):
    time.sleep(rnd.uniform(low, high))


def _steps(
    progress,
    stage: str,
    rnd: random.Random,
    steps: int = 10,
    low: float = 0.1,
    high: float = 0.3,
):
    for i in range(steps + 1):
        progress(stage, int(i * 100 / steps))
        _pause(low, high, rnd)


class DemoActions:
    """The same functions as `upgrade_assurance_cli.cli.actions`, simulated."""

    def __init__(self, backup_path, store_path, snapshot_path):
        self.backup_path = backup_path
        self.store_path = store_path
        self.snapshot_path = snapshot_path
        self._after: set[str] = (
            set()
        )  # devices whose next snapshot is the one taken after their upgrade

    def run_backup(
        self,
        devices,
        export_type,
        backup_path,
        timeout=TECH_SUPPORT_TIMEOUT,
        interval=10,
    ):
        folder = pathlib.Path(backup_path) / BACKUP_SUBFOLDERS[export_type]

        def worker(device):
            progress, rnd = reporter_for(device.hostname), random.Random(
                device.hostname + export_type.value
            )
            profile = _profile(device)
            progress("Connecting")
            _pause(0.4, 0.9, rnd)
            if device.hostname in FAILING:
                return DeviceResult(
                    device.hostname, False, LOGIN_ERROR, name=device.name
                )
            size = rnd.randint(48, 140)
            if export_type == BackupTypeEnum.tech_support_file:
                progress("Requesting tech support file")
                _pause(0.3, 0.6, rnd)
                _steps(progress, "Generating tech support file", rnd, 14, 0.18, 0.34)
                for i in range(21):
                    progress(f"Downloading {size * i // 20} of {size} MB", i * 5)
                    _pause(0.05, 0.1, rnd)
            elif export_type == BackupTypeEnum.device_state:
                _steps(progress, "Downloading device state", rnd, 14, 0.12, 0.24)
            else:
                _steps(progress, "Exporting configuration", rnd, 8, 0.1, 0.2)
            progress("Saving")
            _pause(0.1, 0.3, rnd)
            xml = export_type == BackupTypeEnum.configuration
            target = folder / demo_fleet.name_of(
                export_type.value, profile, extension=".xml" if xml else ".tgz"
            )
            demo_fleet.write(
                target,
                (
                    demo_fleet.configuration_bytes(profile)
                    if xml
                    else demo_fleet.tech_support_bytes(profile)
                ),
            )
            return DeviceResult(
                device.hostname, True, output_file=str(target), name=device.name
            )

        return run_with_progress(
            worker, devices, f"Exporting {export_type.value} (demo)"
        )

    def run_readiness(
        self,
        devices,
        check_config,
        store_path,
        target_version=None,
        backup_path=None,
    ):
        store_path = pathlib.Path(store_path)
        plan = (
            [n for n, _ in check_config]
            if check_config and isinstance(check_config[0], tuple)
            else CHECKS
        )

        def worker(device):
            progress, rnd = reporter_for(device.hostname), random.Random(
                device.hostname
            )
            profile = _profile(device)
            progress("Connecting")
            _pause(0.3, 0.8, rnd)
            if device.hostname in FAILING:
                return DeviceResult(
                    device.hostname, False, LOGIN_ERROR, name=device.name
                )
            for number, check in enumerate(plan, 1):
                progress(
                    f"Check {number} of {len(plan)}: {check}",
                    int(number * 100 / len(plan)),
                )
                _pause(0.04, 0.14, rnd)
            report = demo_fleet.readiness_report(profile, plan, target_version)
            target = store_path / demo_fleet.name_of("readiness", profile)
            demo_fleet.write(target, demo_fleet.dumps(report))
            return DeviceResult(
                device.hostname, True, output_file=str(target), name=device.name
            )

        return run_with_progress(worker, devices, "Readiness checks (demo)")

    def run_snapshot(self, devices, check_config, snapshot_store_path):
        wanted = [
            next(iter(i)) if isinstance(i, dict) else i for i in check_config or []
        ] or None
        after = set(self._after)
        self._after = (
            set()
        )  # only the snapshot that follows a baseline lookup is an "after"
        labels = {
            "nics": "interfaces",
            "routes": "routing table",
            "bgp_peers": "BGP peers",
            "license": "licenses",
            "arp_table": "ARP table",
            "session_stats": "session statistics",
            "ip_sec_tunnels": "IPsec tunnels",
        }

        def worker(device):
            progress, rnd = reporter_for(device.hostname), random.Random(
                device.hostname
            )
            profile = _profile(device)
            progress("Connecting")
            _pause(0.3, 0.8, rnd)
            if device.hostname in FAILING:
                return DeviceResult(
                    device.hostname, False, LOGIN_ERROR, name=device.name
                )
            items = demo_fleet.snapshot_items(
                profile, wanted, after=device.hostname in after
            )
            for number, name in enumerate(items, 1):
                progress(
                    f"Reading {labels.get(name, name)}",
                    int(number * 100 / len(items)),
                )
                _pause(0.25, 0.55, rnd)
            target = pathlib.Path(snapshot_store_path) / demo_fleet.name_of(
                "snapshot", profile
            )
            demo_fleet.write(target, demo_fleet.dumps(items))
            return DeviceResult(
                device.hostname, True, output_file=str(target), name=device.name
            )

        return run_with_progress(worker, devices, "Snapshots (demo)")

    def run_capacity(
        self,
        devices,
        store_path,
        files=None,
        report_path=None,
        window=None,
        stat="average",
        warning=70,
        critical=90,
        overrides_path=None,
        on_report=None,
        backup_path=None,
        tech_support_timeout=None,
    ):
        """Made-up readings that go through the real analysis and the real report, with a few rows near their limits."""
        limits = Limits()
        snapshots = {}
        # tech support files that already exist (the workflow's first step made them) are read, not built again
        from_files = {}
        for f in files or []:
            found = filenames.parse(pathlib.Path(f).name)
            if found and found.address not in from_files:
                from_files[found.address] = types.SimpleNamespace(
                    hostname=found.address, name=found.name
                )
        devices = list(devices) + [
            d
            for host, d in from_files.items()
            if host not in {x.hostname for x in devices}
        ]

        def worker(device):
            progress, rnd = reporter_for(device.hostname), random.Random(
                device.hostname
            )
            progress("Connecting")
            _pause(0.4, 0.9, rnd)
            if device.hostname in FAILING:
                return DeviceResult(
                    device.hostname, False, LOGIN_ERROR, name=device.name
                )
            if device.hostname not in from_files:
                _steps(progress, "Generating tech support file", rnd, 10, 0.15, 0.3)
            _steps(progress, "Reading the tech support file", rnd, 6, 0.1, 0.2)
            snapshot = demo_fleet.capacity_snapshot(
                _profile(device), datetime.datetime.now(), limits
            )
            snapshots[device.hostname] = snapshot
            return DeviceResult(device.hostname, True, name=snapshot.hostname)

        results = run_with_progress(worker, devices, "Capacity (demo)")
        capacity_run.finish(
            results,
            snapshots,
            capacity_run.Options(
                warning=warning,
                critical=critical,
                window=window,
                stat=stat,
                limits=limits,
                store_path=pathlib.Path(store_path),
                report_path=pathlib.Path(report_path) if report_path else None,
                on_report=on_report,
            ),
        )
        return results

    def run_commands(
        self, devices, commands, store_path, report_path=None, on_report=None
    ):
        """Pretends to run the commands: each device answers with made-up output."""
        records = {}

        def worker(device):
            progress, rnd = reporter_for(device.hostname), random.Random(
                device.hostname
            )
            progress("Connecting")
            _pause(0.3, 0.8, rnd)
            if device.hostname in FAILING:
                return DeviceResult(
                    device.hostname, False, LOGIN_ERROR, name=device.name
                )
            done = []
            for n, command in enumerate(commands, 1):
                progress(
                    f"Running command {n} of {len(commands)}",
                    round(100 * (n - 1) / len(commands)),
                )
                _pause(0.2, 0.5, rnd)
                done.append({"command": command, "ok": True,
                             "output": f"(sample output of '{command}' from {device.name or device.hostname})"})  # fmt: skip
            hostname = device.name or f"fw-{device.hostname.replace('.', '-')}"
            records[device.hostname] = {
                "device": {"host": device.hostname, "name": device.name, "hostname": hostname, "model": "PA-VM",
                           "serial": None, "sw-version": "10.2.9"},
                "taken_at": datetime.datetime.now().isoformat(timespec="seconds"), "commands": done,
            }  # fmt: skip
            return DeviceResult(device.hostname, True, f"{len(done)} of {len(done)} commands returned output",
                                name=device.name)  # fmt: skip

        results = run_with_progress(worker, devices, "Running commands (demo)")
        if report_path and records:
            stamp = datetime.datetime.now()
            report = (
                pathlib.Path(report_path)
                / f"{commands_run.REPORT_PREFIX}{stamp:%Y-%m-%d_%H%M%S}.html"
            )
            report.parent.mkdir(parents=True, exist_ok=True)
            ordered = [records[r.hostname] for r in results if r.hostname in records]
            report.write_text(commands_run.render(ordered, list(commands), stamp))
            if on_report:
                on_report(report)
        return results

    def run_connectivity_check(self, devices):
        def worker(device):
            progress, rnd = reporter_for(device.hostname), random.Random(
                device.hostname
            )
            profile = _profile(device)
            progress("Connecting")
            _pause(0.3, 0.9, rnd)
            if device.hostname in FAILING:
                return DeviceResult(
                    device.hostname, False, LOGIN_ERROR, name=device.name
                )
            progress("Reading system information")
            _pause(0.4, 0.9, rnd)
            return DeviceResult(
                device.hostname,
                True,
                f"{profile.name} · {profile.model} · PAN-OS {profile.version} · up 86 days",
                name=profile.name,
                details={
                    "name": profile.name,
                    "serial": profile.serial,
                    "model": profile.model,
                    "facts": demo_fleet.facts_of(profile),
                },
            )

        return run_with_progress(worker, devices, "Connectivity check (demo)")

    def find_baselines(self, devices, snapshot_store_path, result_store_path=None):
        """The latest snapshot of each device. A device that has one is about to be snapshotted again, after its upgrade."""
        baselines = real_actions.find_baselines(
            devices, snapshot_store_path, result_store_path
        )
        self._after = {h for h, p in baselines.items() if p}
        return baselines

    def compare_with_baselines(
        self, results, baselines, comparison_config, result_store_path
    ):
        """The real comparison of the two snapshots, so what it finds is what the real tool would find."""
        return real_actions.compare_with_baselines(
            results, baselines, comparison_config, result_store_path
        )


def demo_fetch(host: str, user: str, password: str) -> list[DiscoveredFirewall]:
    """Firewalls a demo Panorama 'manages': some already in the demo inventory, some new, one disconnected."""
    time.sleep(0.8)
    rows = [
        (
            "10.20.1.11",
            "east-fw-01",
            "007900000010001",
            "PA-3220",
            "10.2.4-h2",
            True,
            "active",
        ),
        (
            "10.20.1.12",
            "east-fw-02",
            "007900000010002",
            "PA-3220",
            "10.2.4-h2",
            True,
            "passive",
        ),
        (
            "10.20.4.41",
            "south-fw-01",
            "007900000040001",
            "PA-5220",
            "10.2.7",
            True,
            "active",
        ),
        (
            "10.20.4.42",
            "south-fw-02",
            "007900000040002",
            "PA-5220",
            "10.2.7",
            True,
            "passive",
        ),
        ("10.20.4.43", "south-fw-03", "007900000040003", "PA-3410", "11.0.3", True, ""),
        (
            "10.20.4.44",
            "south-fw-04",
            "007900000040004",
            "PA-3410",
            "11.0.3",
            False,
            "",
        ),
        (
            "10.20.5.51",
            "dc-core-01",
            "007900000050001",
            "PA-5450",
            "11.1.2",
            True,
            "active",
        ),
        (
            "10.20.5.52",
            "dc-core-02",
            "007900000050002",
            "PA-5450",
            "11.1.2",
            True,
            "passive",
        ),
        ("", "retired-fw-09", "007900000090009", "PA-VM", "10.1.9", False, ""),
    ]
    return [
        DiscoveredFirewall(
            serial=s,
            ip=ip,
            hostname=h,
            model=m,
            sw_version=v,
            connected=c,
            ha_state=ha,
            panorama=host,
        )
        for ip, h, s, m, v, c, ha in rows
    ]


def seed_history(inventory, backups, store, snapshots, reports):
    """Two maintenance windows already under way, with the files their devices would have left by now.

    The firewalls of the first window are at different points of the path (see `demo_fleet`): some finished and
    compared after their upgrade, some waiting for it, some part way, some not started. The Panorama window has one
    Panorama upgraded and one to go. The files are real, in the real formats, so every page reads them as it would.
    """
    now = datetime.datetime.now()
    started = now - datetime.timedelta(hours=52)
    path = hub.windows_path(inventory)
    notes = {
        demo_fleet.FIREWALL_WINDOW: "Saturday 02:00 to 06:00. Passive firewalls first, then the actives after a failover.",
        demo_fleet.PANORAMA_WINDOW: "Sunday 01:00 to 03:00. The secondary first, then the primary.",
    }
    for name, hosts in demo_fleet.fleet_hosts().items():
        hub.save_window(path, name, hosts, notes[name], "", demo_fleet.TARGET_VERSION)
    windows = hub.load_windows(path)
    for window in windows.values():
        window["created"] = window["started"] = started.isoformat(timespec="seconds")
    hub._write_windows(path, windows)
    save_facts(
        facts_path(inventory),
        {
            d.host: demo_fleet.facts_of(d)
            for d in (*demo_fleet.FIREWALLS, *demo_fleet.OTHERS, *demo_fleet.PANORAMAS)
        },
    )

    limits = Limits()
    capacity, results = {}, []
    for device in (*demo_fleet.FIREWALLS, *demo_fleet.PANORAMAS):
        if not device.stage:
            continue

        def at(low: int, high: int) -> datetime.datetime:
            r = random.Random(f"{device.host}-{low}")
            return started + datetime.timedelta(
                hours=r.randint(low, high), minutes=r.randint(0, 55)
            )

        def put(folder, kind, when, data, extension=".json"):
            target = pathlib.Path(folder) / demo_fleet.name_of(
                kind, device, when.timestamp(), extension
            )
            demo_fleet.write(target, data)
            return target

        if device.stage in "AB":
            put(
                backups / BACKUP_SUBFOLDERS[BackupTypeEnum.tech_support_file],
                "tech-support",
                at(3, 6),
                demo_fleet.tech_support_bytes(device),
                ".tgz",
            )
        if device.stage in "ABC":
            if not device.panorama:
                put(
                    backups / BACKUP_SUBFOLDERS[BackupTypeEnum.device_state],
                    "device-state",
                    at(6, 8),
                    demo_fleet.tech_support_bytes(device),
                    ".tgz",
                )
            put(
                backups / BACKUP_SUBFOLDERS[BackupTypeEnum.configuration],
                "configuration",
                at(8, 10),
                demo_fleet.configuration_bytes(device),
                ".xml",
            )
            plan = [
                c["name"]
                for c in readiness_catalog()
                if c["default_on"]
                and c["scope"]
                in ("both", "panorama" if device.panorama else "firewall")
            ]
            put(
                store,
                "readiness",
                at(12, 20),
                demo_fleet.dumps(demo_fleet.readiness_report(device, plan)),
            )
        if device.stage in "AB":
            taken = at(20, 24)
            capacity[device.host] = demo_fleet.capacity_snapshot(device, taken, limits)
            results.append(DeviceResult(device.host, True, name=device.name))
            items = (
                snapshots_module.PANORAMA_ITEM_NAMES
                if device.panorama
                else snapshots_module.DEFAULT_ITEMS
            )
            before = put(
                snapshots,
                "snapshot",
                at(26, 30),
                demo_fleet.dumps(demo_fleet.snapshot_items(device, items)),
            )
            if device.stage == "A":  # upgraded: snapshotted again and compared
                moment = now - datetime.timedelta(
                    hours=random.Random(device.host).randint(1, 4)
                )
                after = put(
                    snapshots,
                    "snapshot",
                    moment,
                    demo_fleet.dumps(
                        demo_fleet.snapshot_items(device, items, after=True)
                    ),
                )
                real_actions.compare_snapshot_files(
                    before,
                    after,
                    snapshots_module.comparison_config(list(items), None),
                    store,
                )
    capacity_run.finish(
        results,
        capacity,
        capacity_run.Options(limits=limits, store_path=store, report_path=reports),
    )


def readiness_catalog():
    from upgrade_assurance_cli.cli import readiness

    return readiness.CATALOG


def create_demo_service() -> Service:
    """A service backed by a temporary demo inventory and simulated work, with two maintenance windows under way."""
    folder = pathlib.Path(tempfile.mkdtemp(prefix="ua-demo-"))
    os.environ.setdefault(
        "DEMO_LOGIN", "demo"
    )  # lets the demo inventory's password_env entries resolve
    inventory = folder / "demo-inventory.yaml"
    inventory.write_text(DEMO_INVENTORY)
    inventory.chmod(0o600)
    backups, store, snapshots = (
        folder / "backups",
        folder / "store",
        folder / "snapshots",
    )
    reports = folder / "reports"
    seed_history(inventory, backups, store, snapshots, reports)
    return Service(
        inventory_path=inventory,
        backup_path=backups,
        store_path=store,
        snapshot_path=snapshots,
        report_path=reports,
        actions=DemoActions(backups, store, snapshots),
        fetch=demo_fetch,
        demo=True,
    )
