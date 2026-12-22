"""The work behind each command, shared by the one-line commands and the interactive menu.

Each `run_*` function takes already-resolved devices (address, login, hostname), builds the per-device work, runs it
with live progress and returns one `DeviceResult` per device.
"""

import datetime
import json
import os
import pathlib
from dataclasses import dataclass

from panos_upgrade_assurance.exceptions import SnapshotNoneComparisonException
from panos_upgrade_assurance.snapshot_compare import SnapshotCompare

from upgrade_assurance_cli.cli.connectivity import (
    pooled_check_devices,
)
from upgrade_assurance_cli.cli.exporter import (
    BACKUP_SUBFOLDERS,
    TECH_SUPPORT_TIMEOUT,
    BackupTypeEnum,
    ExporterArguments,
    pooled_take_config_backup,
)
from upgrade_assurance_cli.cli.inventory import ResolvedDevice
from upgrade_assurance_cli.cli import (
    capacity_run,
    commands_run,
    filenames,
    panorama_snapshot,
    snapshots,
)
from upgrade_assurance_cli.cli import limits as limits_module
from upgrade_assurance_cli.cli.report import (
    details_from_filename,
    read_snapshot_report,
)
from upgrade_assurance_cli.cli.results import DeviceResult
from upgrade_assurance_cli.cli.runner import (
    CheckExecutionArgs,
    pooled_run_readiness_checks_on_devices,
    pooled_run_snapshot_checks_on_devices,
)
from upgrade_assurance_cli.cli.utils import ENCODING, log


def _timestamp() -> int:
    return int(datetime.datetime.now(tz=datetime.UTC).timestamp())


def _file_name(
    kind: str, device: ResolvedDevice, timestamp: int, suffix: str = ".json"
) -> str:
    """The standard name (see `filenames`): what is not known yet is filled in once the device has been reached."""
    return filenames.build(
        kind,
        device.hostname,
        name=device.name,
        serial=device.serial,
        when=timestamp,
        extension=suffix,
    )


def _check_args(devices, check_config, directory, prefix) -> list[CheckExecutionArgs]:
    timestamp = _timestamp()
    return [
        CheckExecutionArgs(
            username=d.username,
            password=d.password,
            hostname=d.hostname,
            check_configuration=check_config,
            output_file=directory.joinpath(_file_name(prefix, d, timestamp)),
            name=d.name,
            serial=d.serial,
        )
        for d in devices
    ]


def run_readiness(
    devices: list[ResolvedDevice],
    check_config,
    store_path: pathlib.Path,
    target_version: str | None = None,
    backup_path: pathlib.Path | None = None,
) -> list[DeviceResult]:
    """Runs the readiness checks. `check_config` is a plan (see `readiness.build_plan`) or the library's own list."""
    store_path = pathlib.Path(store_path)
    os.makedirs(store_path, exist_ok=True)
    log.info(f"Starting readiness check process on {len(devices)} devices")
    exec_args = _check_args(devices, check_config, store_path, "readiness")
    for args in exec_args:
        args.target_version = target_version
        args.backup_path = backup_path
    return pooled_run_readiness_checks_on_devices(exec_args)


def run_snapshot(
    devices: list[ResolvedDevice],
    check_config,
    snapshot_store_path: pathlib.Path,
) -> list[DeviceResult]:
    snapshot_store_path = pathlib.Path(snapshot_store_path)
    os.makedirs(snapshot_store_path, exist_ok=True)
    exec_args = _check_args(devices, check_config, snapshot_store_path, "snapshot")
    results = pooled_run_snapshot_checks_on_devices(exec_args)
    saved = sum(r.success for r in results)
    log.info(
        f"snapshot process has finished. {saved} of {len(exec_args)} snapshots saved to {snapshot_store_path}."
    )
    return results


def run_capacity(
    devices: list[ResolvedDevice],
    store_path: pathlib.Path,
    files: list[pathlib.Path] | None = None,
    report_path: pathlib.Path | None = pathlib.Path("reports"),
    window: str | None = None,
    stat: str = "average",
    warning: float = capacity_run.DEFAULT_WARNING,
    critical: float = capacity_run.DEFAULT_CRITICAL,
    overrides_path: pathlib.Path | None = None,
    on_report=None,
    backup_path: pathlib.Path = pathlib.Path("backups"),
    tech_support_timeout: int = TECH_SUPPORT_TIMEOUT,
) -> list[DeviceResult]:
    """Analyses tech support files against their models' limits, keeps the results and writes one report. For each
    firewall in `devices` a tech support file is exported first (into `backup_path`, like any export), then analyzed
    with the `files` given. `window` and `stat` judge throughput, sessions and connections per second over a time frame
    instead of the moment the file was taken."""
    options = capacity_run.Options(
        warning=warning,
        critical=critical,
        window=window,
        stat=stat,
        limits=limits_module.Limits(overrides=overrides_path),
        store_path=pathlib.Path(store_path),
        report_path=pathlib.Path(report_path) if report_path else None,
        on_report=on_report,
    )
    export_dir = (
        pathlib.Path(backup_path) / BACKUP_SUBFOLDERS[BackupTypeEnum.tech_support_file]
    )
    if devices:
        os.makedirs(export_dir, exist_ok=True)
    timestamp = _timestamp()
    exports = [
        capacity_run.ExportArg(
            ExporterArguments(
                username=d.username,
                password=d.password,
                hostname=d.hostname,
                output_file=export_dir.joinpath(
                    _file_name("tech-support", d, timestamp, "")
                ),
                export_type=BackupTypeEnum.tech_support_file,
                tech_support_generation_timeout=tech_support_timeout,
                name=d.name,
                serial=d.serial,
            )
        )
        for d in devices
    ]
    return capacity_run.run(
        exports,
        [capacity_run.FileArg(pathlib.Path(f)) for f in files or []],
        options,
    )


def run_backup(
    devices: list[ResolvedDevice],
    export_type: BackupTypeEnum,
    backup_path: pathlib.Path,
    tech_support_generation_timeout: int = TECH_SUPPORT_TIMEOUT,
    tech_support_generation_check_interval: int = 10,
) -> list[DeviceResult]:
    """Exports configurations, device states or tech support files into a folder per type under `backup_path`."""
    export_dir = pathlib.Path(backup_path) / BACKUP_SUBFOLDERS[export_type]
    os.makedirs(export_dir, exist_ok=True)
    timestamp = _timestamp()

    exec_args = [
        ExporterArguments(
            username=d.username,
            password=d.password,
            hostname=d.hostname,
            output_file=export_dir.joinpath(
                _file_name(export_type.value, d, timestamp, "")
            ),
            export_type=export_type,
            tech_support_generation_timeout=tech_support_generation_timeout,
            tech_support_generation_check_interval=tech_support_generation_check_interval,
            name=d.name,
            serial=d.serial,
        )
        for d in devices
    ]
    log.info(f"Taking {export_type.value} backups of {len(exec_args)} devices")
    return pooled_take_config_backup(exec_args)


def run_commands(
    devices: list[ResolvedDevice],
    commands: list[str],
    store_path: pathlib.Path,
    report_path: pathlib.Path | None = pathlib.Path("reports"),
    on_report=None,
) -> list[DeviceResult]:
    """Runs operational commands on every device at the same time, keeps each device's output and writes one report."""
    return commands_run.run(devices, commands, store_path, report_path, on_report)


def run_connectivity_check(devices: list[ResolvedDevice]) -> list[DeviceResult]:
    """Logs in to each device and reads its identity (hostname, model, version): a quick check of address and login."""
    return pooled_check_devices(devices)


# ----------------------------------------------------------------------------------------------------------------
# Snapshots
# ----------------------------------------------------------------------------------------------------------------


def _items_of_kind(report_config, on_panorama: bool):
    """The comparison list narrowed to the items that exist for this kind of device: a run that holds firewalls and
    Panoramas asks for the items of both."""
    if not isinstance(report_config, list):
        return report_config
    wanted = set(
        snapshots.PANORAMA_ITEM_NAMES
        if on_panorama
        else snapshots.split_items(list(snapshots.BY_NAME))[0]
    )

    def name_of(item):
        return next(iter(item)) if isinstance(item, dict) else str(item)

    return [item for item in report_config if name_of(item) in wanted]


def compare_snapshot_files(
    left: pathlib.Path,
    right: pathlib.Path,
    report_config,
    result_store_path: pathlib.Path,
) -> tuple[pathlib.Path | None, str]:
    """Compares two snapshot files and saves the result.

    Returns the saved result's path (None if the comparison isn't possible, e.g. a snapshot holds null data from a
    failed collection) and the device the left snapshot belongs to.
    """
    result_store_path = pathlib.Path(result_store_path)
    os.makedirs(result_store_path, exist_ok=True)
    with open(left) as fh:
        left_data = json.load(fh)
    with open(right) as fh:
        right_data = json.load(fh)
    on_panorama = panorama_snapshot.is_panorama_snapshot(
        left_data
    ) or panorama_snapshot.is_panorama_snapshot(right_data)
    comparison = (
        panorama_snapshot.PanoramaSnapshotCompare if on_panorama else SnapshotCompare
    )(left_data, right_data)
    report_config = _items_of_kind(report_config, on_panorama)

    _, left_device, _ = details_from_filename(str(pathlib.Path(left).name))
    _, right_device, right_timestamp = details_from_filename(
        str(pathlib.Path(right).name)
    )
    if left_device != right_device:
        log.error(
            f"{left_device} is not the same as {right_device} - are you comparing the right reports?"
        )

    output_file = result_store_path.joinpath(
        filenames.retype(pathlib.Path(right).name, "post-upgrade", ".json")
    )
    try:
        result = comparison.compare_snapshots(report_config)
    except SnapshotNoneComparisonException as e:
        log.critical(e)
        return None, left_device

    log.info(f"Saving snapshot comparison result to {output_file}.")
    with open(output_file, "w", encoding=ENCODING) as fh:
        json.dump(result, fh)
    return output_file, left_device


def snapshot_files_for_device(
    snapshot_store_path: pathlib.Path, hostname: str
) -> list[pathlib.Path]:
    """All saved snapshots of a device, oldest first."""
    address = hostname.replace(":", "-")
    found = []
    for path in pathlib.Path(snapshot_store_path).glob("snapshot_*.json"):
        parsed = filenames.parse(path.name)
        if parsed and parsed.type == "snapshot" and parsed.address == address:
            found.append((parsed.epoch, path))
    return [path for _, path in sorted(found)]


def _snapshot_timestamp(path: pathlib.Path) -> int | None:
    """When a snapshot was taken, from its file name."""
    parsed = filenames.parse(path.name)
    return parsed.epoch if parsed else None


def latest_snapshot_before(
    snapshot_store_path: pathlib.Path, hostname: str, newer_than_timestamp: int
) -> pathlib.Path | None:
    """The most recent snapshot of a device taken before the given time: the 'pre-upgrade' baseline."""
    older = [
        p
        for p in snapshot_files_for_device(snapshot_store_path, hostname)
        if _snapshot_timestamp(p) < newer_than_timestamp
    ]
    return older[-1] if older else None


@dataclass
class Comparison:
    """One device's post-upgrade comparison against its baseline snapshot."""

    hostname: str
    name: str | None
    baseline: pathlib.Path
    baseline_taken: datetime.datetime
    output: (
        pathlib.Path | None
    )  # None when the comparison was impossible (a snapshot held no data)
    passed: int | None = None
    failed: int | None = None
    verdict: str = "no_data"  # "pass", "check" or "no_data"
    reports: object | None = None  # the parsed report, for detail tables

    @property
    def label(self) -> str:
        return f"{self.hostname} ({self.name})" if self.name else self.hostname


def find_baselines(
    devices: list[ResolvedDevice],
    snapshot_store_path: pathlib.Path,
    result_store_path: pathlib.Path | None = None,
) -> dict[str, pathlib.Path | None]:
    """The latest snapshot of each device taken before its upgrade (its 'pre-upgrade' baseline), or None if it has
    none. A snapshot that a post-upgrade check already took and compared (it has a result in `result_store_path`) is
    what the device looked like after, so it is never a baseline: checking again compares with the same snapshot.
    """
    baselines: dict[str, pathlib.Path | None] = {}
    for device in devices:
        files = snapshot_files_for_device(snapshot_store_path, device.hostname)
        if result_store_path is not None:
            files = [
                f
                for f in files
                if not (
                    pathlib.Path(result_store_path)
                    / filenames.retype(f.name, "post-upgrade", ".json")
                ).exists()
            ]
        baselines[device.hostname] = files[-1] if files else None
    return baselines


def compare_with_baselines(
    results: list[DeviceResult],
    baselines: dict[str, pathlib.Path | None],
    comparison_config,
    result_store_path: pathlib.Path,
) -> list[Comparison]:
    """Compares each freshly taken snapshot with its device's baseline. Devices with no baseline are left out."""
    comparisons = []
    for result in results:
        baseline = baselines.get(result.hostname)
        if not result.success or baseline is None:
            continue
        output, _device = compare_snapshot_files(
            baseline,
            pathlib.Path(result.output_file),
            comparison_config,
            result_store_path,
        )
        taken = datetime.datetime.fromtimestamp(_snapshot_timestamp(baseline) or 0)
        comparison = Comparison(result.hostname, result.name, baseline, taken, output)
        if output is not None:
            reports = read_snapshot_report(output)
            report = reports.reports[0]
            comparison.reports = reports
            comparison.passed = report.count_passed_checks
            comparison.failed = report.count_failed_checks
            comparison.verdict = "pass" if report.count_failed_checks == 0 else "check"
        comparisons.append(comparison)
    return comparisons
