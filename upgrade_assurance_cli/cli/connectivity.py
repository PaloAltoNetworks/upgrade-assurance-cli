"""A quick "can I log in, and what is this device?" check."""

from upgrade_assurance_cli.cli.facts import ha_summary, now, read_ha
from upgrade_assurance_cli.cli.progress import reporter_for, run_with_progress
from upgrade_assurance_cli.cli.results import DeviceResult, friendly_error
from upgrade_assurance_cli.cli.runner import (
    get_firewall_proxy_from_args,
    setup_logger_for_runners,
)


class ConnectivityArgs:
    def __init__(self, hostname, username, password, name=None):
        self.hostname = hostname
        self.username = username
        self.password = password
        self.name = name

    @property
    def device_str(self):
        return self.hostname.replace(":", "-")


def check_device(args: ConnectivityArgs) -> DeviceResult:
    """Logs in and reads `show system info`. Never raises: a failure comes back as a failed result."""
    file_log = setup_logger_for_runners(args.device_str)
    progress = reporter_for(args.hostname)
    try:
        progress("Connecting")
        proxy = get_firewall_proxy_from_args(
            args.username, args.password, args.hostname
        )
        progress("Reading system information")
        info = proxy.op_parser("show system info").get("system")
        if not info:
            raise RuntimeError("The device returned no system information")

        hostname = info.get("hostname") or None
        parts = [
            hostname,
            info.get("model"),
            f"PAN-OS {info['sw-version']}" if info.get("sw-version") else None,
            f"up {info['uptime']}" if info.get("uptime") else None,
        ]
        progress("Reading HA state")
        ha = read_ha(proxy)  # from the device itself, never from a Panorama
        parts.append(ha_summary(ha) or None)
        file_log.info(f"Connectivity check OK: {parts}")
        return DeviceResult(
            args.hostname,
            True,
            " · ".join(p for p in parts if p),
            name=args.name or hostname,
            details={
                "name": hostname,
                "serial": info.get("serial") or None,
                "model": info.get("model") or None,
                "facts": {
                    "ha": ha,
                    "sw_version": info.get("sw-version") or None,
                    "uptime": info.get("uptime") or None,
                    "checked_at": now(),
                },
            },
        )
    except Exception as e:
        file_log.critical("Connectivity check failed!", exc_info=True)
        return DeviceResult(args.hostname, False, friendly_error(e))


def pooled_check_devices(devices) -> list[DeviceResult]:
    args = [
        ConnectivityArgs(d.hostname, d.username, d.password, d.name) for d in devices
    ]
    return run_with_progress(check_device, args, "Checking connectivity")
