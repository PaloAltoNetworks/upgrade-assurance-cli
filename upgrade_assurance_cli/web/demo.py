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

from upgrade_assurance_cli.cli.actions import Comparison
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
from upgrade_assurance_cli.cli.progress import reporter_for, run_with_progress
from upgrade_assurance_cli.cli.results import DeviceResult
from upgrade_assurance_cli.web.service import Service

DEMO_INVENTORY = """\
# A demo inventory: made-up firewalls, no real passwords.
panoramas:
  - host: 10.20.0.1
    name: panorama-demo
    user: admin
    password_env: DEMO_LOGIN

batches:
  - name: lab-east
    user: admin
    password_env: DEMO_LOGIN
    hosts:
      - host: 10.20.1.11
        name: east-fw-01
        serial: '007900000010001'
        model: PA-3220
      - host: 10.20.1.12
        name: east-fw-02
        serial: '007900000010002'
        model: PA-3220
      - host: 10.20.1.13
        name: east-fw-03
        serial: '007900000010003'
        model: PA-3220
      - host: 10.20.1.14
        name: east-fw-04
        serial: '007900000010004'
        model: PA-440

  - name: lab-west
    hosts:
      - host: 10.20.2.21
        name: west-fw-01
        model: PA-VM
      - host: 10.20.2.22
        name: west-fw-02
        model: PA-VM
      - 10.20.2.23

  - name: edge-sites
    user: admin
    hosts:
      - host: 10.20.3.31
        name: edge-branch-a
        model: PA-440
      - host: 10.20.3.32
        name: edge-branch-b
        model: PA-440
        password_env: DEMO_LOGIN
"""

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


def _pause(low: float, high: float, rnd: random.Random):
    time.sleep(rnd.uniform(low, high))


def _serial(device, rnd: random.Random) -> str:
    """The serial in the inventory, or a made-up one, as the real tool would read it from the device."""
    return device.serial or "0079" + str(rnd.randint(10**10, 10**11 - 1))


def _demo_name(kind: str, device, rnd: random.Random, suffix: str = ".json") -> str:
    """The standard file name (see `filenames`), as the real tool would write it for this device."""
    model = rnd.choice(["PA-3220", "PA-440", "PA-5220", "PA-460"])
    return filenames.build(
        kind,
        device.hostname,
        name=device.name,
        model=model,
        serial=_serial(device, rnd),
        extension=suffix,
    )


def _demo_ha(rnd: random.Random) -> dict:
    """A made-up HA state, so every group can be seen in the demo."""
    kind = rnd.choice(["active", "passive", "standalone", "standalone", "attention"])
    if kind == "standalone":
        return {"enabled": False, "role": "standalone", "state": "standalone"}
    peer = "passive" if kind == "active" else "active"
    if kind == "attention":
        return {"enabled": True, "mode": "Active-Passive", "state": "non-functional",
                "role": "attention", "peer_state": "active", "peer_link": "down", "sync": "unknown"}  # fmt: skip
    return {"enabled": True, "mode": "Active-Passive", "state": kind, "role": kind,
            "peer_state": peer, "peer_link": "up", "sync": "synchronized"}  # fmt: skip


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

    def __init__(
        self,
        backup_path: pathlib.Path,
        store_path: pathlib.Path,
        snapshot_path: pathlib.Path,
    ):
        self.backup_path = backup_path
        self.store_path = store_path
        self.snapshot_path = snapshot_path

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
            progress("Connecting")
            _pause(0.3, 0.9, rnd)
            if device.hostname in FAILING:
                return DeviceResult(
                    device.hostname, False, LOGIN_ERROR, name=device.name
                )
            size = rnd.randint(30, 95)
            if export_type == BackupTypeEnum.tech_support_file:
                progress("Requesting tech support file")
                _pause(0.3, 0.6, rnd)
                _steps(progress, "Generating tech support file", rnd, 12, 0.2, 0.5)
                for i in range(21):
                    progress(f"Downloading {size * i // 20} of {size} MB", i * 5)
                    _pause(0.04, 0.1, rnd)
            elif export_type == BackupTypeEnum.device_state:
                progress("Downloading device state")
                _pause(0.8, 1.8, rnd)
            else:
                progress("Exporting configuration")
                _pause(0.6, 1.4, rnd)
            progress("Saving")
            _pause(0.1, 0.3, rnd)
            suffix = ".xml" if export_type == BackupTypeEnum.configuration else ".tgz"
            name = _demo_name(export_type.value, device, rnd, suffix)
            return DeviceResult(
                device.hostname, True, output_file=str(folder / name), name=device.name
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
        # the checks that were asked for, or a few if the old-style list was given
        plan = (
            [n for n, _ in check_config]
            if check_config and isinstance(check_config[0], tuple)
            else CHECKS
        )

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
            role = _demo_ha(random.Random(device.hostname + "ha"))["role"]
            report = {}
            for number, check in enumerate(plan, 1):
                progress(
                    f"Check {number} of {len(plan)}: {check}",
                    int(number * 100 / len(plan)),
                )
                _pause(0.05, 0.2, rnd)
                if check == "ha" and role == "standalone":
                    status, reason = (
                        "SKIPPED",
                        "Standalone firewall: there is no HA pair to check.",
                    )
                elif check == "environmentals" and rnd.random() < 0.5:
                    status, reason = (
                        "SKIPPED",
                        "Virtual machine: it has no hardware sensors.",
                    )
                elif check == "target_image" and not target_version:
                    status, reason = "SKIPPED", "No target version was chosen."
                elif check == "ntp_sync" and rnd.random() < 0.25:
                    status, reason = "ERROR", "No NTP server configured."
                elif rnd.random() < 0.12:
                    status, reason = (
                        "FAIL",
                        f"{check} did not meet the requirement (demo)",
                    )
                else:
                    status, reason = "SUCCESS", ""
                report[check] = {
                    "state": status == "SUCCESS",
                    "status": status,
                    "reason": reason,
                }
            store_path.mkdir(parents=True, exist_ok=True)
            target = store_path / _demo_name("readiness", device, rnd)
            target.write_text(json.dumps(report, indent=2))
            return DeviceResult(
                device.hostname, True, output_file=str(target), name=device.name
            )

        return run_with_progress(worker, devices, "Readiness checks (demo)")

    def run_snapshot(self, devices, check_config, snapshot_store_path):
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
            progress("Taking snapshots")
            _pause(1.0, 2.0, rnd)
            target = pathlib.Path(snapshot_store_path) / _demo_name(
                "snapshot", device, rnd
            )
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
            progress("Reading the firewall")
            _pause(0.6, 1.4, rnd)
            model = rnd.choice(["PA-3220", "PA-440", "PA-5220", "PA-460"])
            snapshot = DeviceSnapshot(
                source="live", host=device.hostname, hostname=device.name or f"fw-{device.hostname.replace('.', '-')}",
                serial=_serial(device, rnd), model=model, family=model.split("-")[1], sw_version="10.2." + str(rnd.randint(3, 9)),
                uptime=f"{rnd.randint(2, 90)} days, {rnd.randint(0, 23)}:{rnd.randint(10, 59)}:{rnd.randint(10, 59)}",
                taken_at=datetime.datetime.now(),
            )  # fmt: skip
            for metric in limits.metrics:
                published = limits.limit(model, metric["key"])
                if published and published.value:
                    share = (
                        rnd.choice(
                            [0.02, 0.05, 0.1, 0.18, 0.3, 0.45, 0.62, 0.74, 0.93, 1.04]
                        )
                        if rnd.random() < 0.35
                        else rnd.uniform(0, 0.25)
                    )
                    snapshot.counts[metric["key"]] = (
                        round(published.value * share, 1)
                        if published.unit == "Mbps"
                        else int(published.value * share)
                    )
            snapshot.session_maximum = limits.limit(model, "max_sessions").value
            wave = [rnd.randint(1, 60) for _ in range(24)]
            snapshot.session_history = {
                "hour": {"average": [w // 2 for w in wave], "maximum": wave},
                "day": {"average": [rnd.randint(1, 30) for _ in range(7)], "maximum": [rnd.randint(30, 80) for _ in range(7)]},
                "week": {"average": [rnd.randint(1, 25) for _ in range(13)], "maximum": [rnd.randint(25, 90) for _ in range(13)]},
            }  # fmt: skip
            snapshots[device.hostname] = snapshot
            return DeviceResult(device.hostname, True, name=snapshot.hostname)

        results = run_with_progress(worker, devices, "Capacity (demo)")
        capacity_run.finish(
            results, snapshots,
            capacity_run.Options(
                warning=warning, critical=critical, window=window, stat=stat, limits=limits,
                store_path=pathlib.Path(store_path),
                report_path=pathlib.Path(report_path) if report_path else None, on_report=on_report,
            ),
        )  # fmt: skip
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
            progress("Connecting")
            _pause(0.3, 0.9, rnd)
            if device.hostname in FAILING:
                return DeviceResult(
                    device.hostname, False, LOGIN_ERROR, name=device.name
                )
            progress("Reading system information")
            _pause(0.4, 0.9, rnd)
            hostname = device.name or f"fw-{device.hostname.replace('.', '-')}"
            return DeviceResult(
                device.hostname,
                True,
                f"{hostname} · PA-VM · PAN-OS 10.2.{rnd.randint(3, 9)} · up 41 days",
                name=hostname,
                details={
                    "name": hostname,
                    "serial": "0079" + str(rnd.randint(10**10, 10**11 - 1)),
                    "model": "PA-VM",
                    "facts": {
                        "ha": _demo_ha(rnd),
                        "sw_version": "10.2." + str(rnd.randint(3, 9)),
                        "uptime": "41 days, 3:12:09",
                        "checked_at": datetime.datetime.now(tz=datetime.UTC).isoformat(
                            timespec="seconds"
                        ),
                    },
                },
            )

        return run_with_progress(worker, devices, "Connectivity check (demo)")

    def find_baselines(self, devices, snapshot_store_path):
        # every second device already has a baseline snapshot, so both outcomes can be seen
        return {
            d.hostname: (
                pathlib.Path(
                    filenames.build(
                        "snapshot", d.hostname, name=d.name, when=1700000000
                    )
                )
                if i % 2 == 0
                else None
            )
            for i, d in enumerate(devices)
        }

    def compare_with_baselines(
        self, results, baselines, comparison_config, result_store_path
    ):
        comparisons = []
        for result in results:
            baseline = baselines.get(result.hostname)
            if not result.success or baseline is None:
                continue
            rnd = random.Random(result.hostname)
            failed = rnd.choice([0, 0, 0, 2, 4])
            comparisons.append(
                Comparison(
                    hostname=result.hostname,
                    name=result.name,
                    baseline=baseline,
                    baseline_taken=datetime.datetime.now()
                    - datetime.timedelta(hours=rnd.randint(2, 30)),
                    output=pathlib.Path("demo"),
                    passed=7 - failed // 2,
                    failed=failed // 2,
                    verdict="pass" if failed == 0 else "check",
                )
            )
        return comparisons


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


def create_demo_service() -> Service:
    """A service backed by a temporary demo inventory and simulated work."""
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
