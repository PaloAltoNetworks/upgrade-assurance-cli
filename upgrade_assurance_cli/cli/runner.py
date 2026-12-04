import os
import pathlib
import json
import socket
from xml.etree.ElementTree import tostring

from pydantic import BaseModel, Field

from upgrade_assurance_cli.cli import panorama_snapshot, readiness
from upgrade_assurance_cli.cli import snapshots as snapshots_module
from upgrade_assurance_cli.cli.capacity_collect import is_panorama_device
from upgrade_assurance_cli.cli.progress import reporter_for, run_with_progress
import re

from upgrade_assurance_cli.cli.results import DeviceError, DeviceResult, friendly_error
from upgrade_assurance_cli.cli.utils import log, ENCODING
from panos_upgrade_assurance.firewall_proxy import FirewallProxy
from panos_upgrade_assurance.check_firewall import CheckFirewall
import logging

REACH_SECONDS = 10  # how long to wait for a device to answer at all
API_TIMEOUT = 600  # seconds a single request may take once the device has answered (the library's own is 20 minutes)


def ensure_reachable(host: str, port: int = 443, seconds: float = REACH_SECONDS):
    """Fails fast, with a clear reason, when nothing answers at the device's address. Without it a device that is
    switched off or unreachable holds its place for as long as the library waits (20 minutes).
    """
    try:
        socket.create_connection((host, port), timeout=seconds).close()
    except OSError as e:
        reason = (
            f"no answer within {seconds:.0f} seconds"
            if isinstance(e, socket.timeout)
            else str(e)
        )
        raise ConnectionError(
            f"Could not connect to {host} on port {port}: {reason}"
        ) from None


# <panorama>:<serial>, the form used to reach a firewall through Panorama, which the tool does not support. Other
# addresses with a colon (IPv6) never have a long run of digits alone after a single colon.
_THROUGH_PANORAMA = re.compile(r"^[^:]+:\d{8,}$")
PANORAMA_ADDRESS_MESSAGE = (
    "Devices are reached at their own management address; <panorama>:<serial> is not supported. "
    "Use the firewall's management address instead"
)


def through_panorama(device: str) -> bool:
    return bool(_THROUGH_PANORAMA.match(device.strip()))


def get_firewall_proxy_from_args(
    username: str, password: str, device: str
) -> FirewallProxy:
    """Connects to the device at its own management address."""
    if through_panorama(device):
        raise DeviceError(PANORAMA_ADDRESS_MESSAGE)
    ensure_reachable(device)
    return FirewallProxy(
        hostname=device,
        api_username=username,
        api_password=password,
        timeout=API_TIMEOUT,
    )


def read_serial(firewall) -> str | None:
    """The device's serial number, or None if it can't be read. Never raises."""
    try:
        info = firewall.op_parser("show system info").get("system") or {}
        return str(info["serial"]) if info.get("serial") else None
    except Exception:
        return None


def add_serial_to_path(path, serial: str | None) -> pathlib.Path:
    """Puts the serial number in a file name just before the timestamp: name_<device>_<serial>_<timestamp>.<ext>."""
    path = pathlib.Path(path)
    head, sep, tail = path.name.rpartition("_")
    if not serial or not sep or f"_{serial}_" in path.name:
        return path
    return path.with_name(f"{head}_{serial}_{tail}")


class CheckExecutionArgs:
    def __init__(
        self,
        username,
        password,
        hostname,
        check_configuration,
        output_file,
        name=None,
        serial=None,
        target_version=None,
        backup_path=None,
    ):
        self.target_version = (
            target_version  # readiness: the version being prepared for
        )
        self.backup_path = (
            backup_path  # readiness: where earlier exports are looked for
        )
        self.serial = serial
        self.name = name
        self.check_configuration = check_configuration
        self.output_file = output_file
        self.username = username
        self.password = password
        self.hostname = hostname

    @property
    def device_str(self):
        return f"{self.hostname}".replace(":", "-")


LOG_FOLDER = "logs"  # next to the backups folder: a log for each device, useful when contacting support


def setup_logger_for_runners(device_str):
    file_log = logging.getLogger(device_str)
    if not file_log.handlers:
        os.makedirs(LOG_FOLDER, exist_ok=True)
        file_handler = logging.FileHandler(
            os.path.join(LOG_FOLDER, f"{device_str}.log")
        )
        file_handler.setFormatter(
            logging.Formatter(
                fmt="%(asctime)s - %(levelname)s - %(name)s - %(message)s"
            )
        )
        file_log.addHandler(file_handler)
    file_log.propagate = False
    return file_log


def setup_for_checks(exec_arguments: CheckExecutionArgs):
    file_log = setup_logger_for_runners(exec_arguments.device_str)
    device = get_firewall_proxy_from_args(
        exec_arguments.username,
        exec_arguments.password,
        exec_arguments.hostname,
    )
    if (
        not exec_arguments.serial
    ):  # not in the inventory: ask the device, so the file name carries it
        exec_arguments.output_file = add_serial_to_path(
            exec_arguments.output_file, read_serial(device)
        )
    return CheckFirewall(device), file_log


def run_readiness_checks_on_device(exec_arguments: CheckExecutionArgs) -> DeviceResult:
    """Runs the planned readiness checks one by one. `check_configuration` is a plan from `readiness.build_plan`, or
    the library's own configuration list, which is turned into a plan here."""
    hostname = exec_arguments.hostname
    file_log = setup_logger_for_runners(exec_arguments.device_str)
    progress = reporter_for(hostname)
    try:
        plan = exec_arguments.check_configuration
        if plan and not isinstance(plan[0], tuple):
            plan = readiness.build_plan(
                readiness.selection_from_dialect(plan), exec_arguments.target_version
            )
        progress("Connecting")
        checks, _ = setup_for_checks(exec_arguments)
        progress("Reading what the device is")
        context = readiness.device_context(
            checks._node, exec_arguments.backup_path, exec_arguments.hostname
        )
        context["target_version"] = exec_arguments.target_version
        result: dict = {}
        for number, (name, params) in enumerate(plan, 1):
            progress(
                f"Check {number} of {len(plan)}: {name}", int(number * 100 / len(plan))
            )
            result[name] = readiness.run_one(checks, name, params, context)
        output_file = exec_arguments.output_file
        with open(output_file, "w", encoding=ENCODING) as fh:
            json.dump(result, fh, indent=4)

        file_log.info(f"{exec_arguments.device_str} - Writing to file {output_file}")
        summary = readiness.summarize(result)
        note = (
            f"{summary['problems']} of {len(result)} checks need attention"
            if summary["problems"]
            else ""
        )
        return DeviceResult(hostname, True, note, output_file=str(output_file))
    except Exception as e:
        file_log.critical("Readiness checks failed!", exc_info=True)
        result = {
            "device_connectivity": {
                "state": False,
                "status": "ERROR",
                "reason": f"Critical error running readiness checks: {e}",
            }
        }
        with open(exec_arguments.output_file, "w", encoding=ENCODING) as fh:
            json.dump(result, fh, indent=4)
        return DeviceResult(hostname, False, friendly_error(e))


def _is_panorama(proxy) -> bool:
    """Whether the device is a Panorama, from `show system info`."""
    if proxy is None or not hasattr(proxy, "op_parser"):
        return False
    info = (proxy.op_parser("show system info") or {}).get("system") or {}
    return is_panorama_device(
        info.get("model"), info.get("family"), info.get("system-mode")
    )


def get_snapshots_on_device(exec_arguments: CheckExecutionArgs) -> DeviceResult:
    hostname = exec_arguments.hostname
    file_log = setup_logger_for_runners(exec_arguments.device_str)
    progress = reporter_for(hostname)
    try:
        progress("Connecting")
        checks, _ = setup_for_checks(exec_arguments)
        progress("Taking snapshots")
        file_log.info(f"{exec_arguments.device_str} - Taking device snapshot")
        wanted = [
            next(iter(c)) if isinstance(c, dict) else str(c)
            for c in exec_arguments.check_configuration or []
        ]
        firewall_items, panorama_items = snapshots_module.split_items(wanted)
        if _is_panorama(
            getattr(checks, "_node", None)
        ):  # the library does not know Panorama: its own items are taken here
            # named items only when the choice names some of a Panorama's own: a firewall's choice does not apply to it
            named = any(n in panorama_snapshot.PANORAMA_ONLY for n in panorama_items)
            result = panorama_snapshot.capture(
                checks._node, panorama_items if named else None
            )
        else:
            configuration = [
                c
                for c in exec_arguments.check_configuration or []
                if (next(iter(c)) if isinstance(c, dict) else str(c)) in firewall_items
            ]
            result = checks.run_snapshots(configuration or None)

        # The library doesn't raise when the device is unreachable: it records an ERROR for each snapshot instead
        errors = {
            name: item.get("reason", "")
            for name, item in result.items()
            if isinstance(item, dict) and item.get("status") == "ERROR"
        }
        if result and len(errors) == len(result):
            reason = friendly_error(Exception(next(iter(errors.values()))))
            file_log.critical(f"No snapshot data could be collected: {errors}")
            return DeviceResult(hostname, False, reason)

        output_file = exec_arguments.output_file
        with open(output_file, "w", encoding=ENCODING) as fh:
            json.dump(result, fh, indent=4)

        file_log.info(f"{exec_arguments.device_str} - Writing to file {output_file}")
        note = (
            f"{len(errors)} of {len(result)} snapshot items could not be collected"
            if errors
            else ""
        )
        return DeviceResult(hostname, True, note, output_file=str(output_file))
    except Exception as e:
        file_log.critical("Snapshot failed!", exc_info=True)
        return DeviceResult(hostname, False, friendly_error(e))


class FetchError(Exception):
    pass


def pooled_run_readiness_checks_on_devices(
    exec_args: list[CheckExecutionArgs],
) -> list[DeviceResult]:
    log.info("Running readiness checks")
    results = run_with_progress(
        run_readiness_checks_on_device, exec_args, "Readiness checks"
    )
    log.info("Readiness checks complete")
    return results


def pooled_run_snapshot_checks_on_devices(
    exec_args: list[CheckExecutionArgs],
) -> list[DeviceResult]:
    log.info("Running Snapshot checks")
    results = run_with_progress(get_snapshots_on_device, exec_args, "Snapshots")
    log.info("Snapshots complete")
    return results
