"""Per-device outcomes for commands that run against many devices.

Every worker returns a `DeviceResult` instead of raising, so one unreachable device or bad password can never stop
the rest of a batch. After the run, `report_results` prints a summary and the command exits non-zero if anything failed.
"""

import dataclasses

from rich.console import Console
from rich.table import Table


@dataclasses.dataclass
class DeviceResult:
    hostname: str
    success: bool
    message: str = ""
    output_file: str | None = None
    name: str | None = None  # the firewall's hostname, when the inventory knows it
    details: dict | None = (
        None  # what a check read from the device: name, serial, model
    )
    cancelled: bool = (
        False  # stopped on request: neither a success nor a failure of the device
    )

    @property
    def label(self) -> str:
        return device_label(self.hostname, self.name)


def device_label(hostname: str, name: str | None) -> str:
    """How a device is shown to people: its address, with its hostname when known."""
    return f"{hostname} ({name})" if name and name != hostname else hostname


_LOGIN_HINTS = (
    "invalid credential",
    "authentication failed",
    "invalid username or password",
)
_CONNECT_HINTS = (
    "connection refused",
    "name or service not known",
    "nodename nor servname",
    "failed to resolve",
    "no route to host",
    "network is unreachable",
    "max retries exceeded",
    "connection aborted",
    "connection reset",
)


class DeviceError(Exception):
    """A failure whose message is already written for the user."""


def friendly_error(error: BaseException) -> str:
    """A short, human-readable reason for a failure, without the stack trace."""
    text = str(error)
    lowered = text.lower()
    if isinstance(error, DeviceError):
        return text

    if any(hint in lowered for hint in _LOGIN_HINTS):
        return "Login rejected - check the username and password used for this device"
    if (
        "timed out" in lowered
        or "timeout" in lowered
        or "Timeout" in type(error).__name__
    ):
        return (
            "Timed out talking to the device - check it is reachable and not overloaded"
        )
    if any(hint in lowered for hint in _CONNECT_HINTS):
        return "Could not connect - check the address and that the management interface is reachable"

    first_line = text.strip().splitlines()[0] if text.strip() else ""
    return f"{type(error).__name__}: {first_line}"[:200]


def report_results(results: list[DeviceResult], console: Console | None = None) -> int:
    """Prints a per-device summary and returns the number of failed devices.

    A single successful device is not summarized, as the command's own output already covers that.
    """
    console = console or Console()
    failed = [r for r in results if not r.success]
    if len(results) <= 1 and not failed:
        return 0

    table = Table(title="Results")
    table.add_column("Device", overflow="fold")
    table.add_column("Result", no_wrap=True)
    table.add_column("Details", overflow="fold")
    for r in results:
        if r.success:
            details = " - ".join(filter(None, [r.output_file, r.message]))
            table.add_row(r.label, "[green]OK[/green]", details)
        elif r.cancelled:
            table.add_row(r.label, "[yellow]CANCELLED[/yellow]", r.message)
        else:
            table.add_row(r.label, "[bold red]FAILED[/bold red]", r.message)
    console.print(table)

    cancelled = [r for r in failed if r.cancelled]
    console.print(
        f"{len(results) - len(failed)} succeeded, {len(failed) - len(cancelled)} failed"
        + (f", {len(cancelled)} cancelled" if cancelled else "")
        + "."
        + (
            " Details for each device are in <device>.log in the current directory."
            if failed
            else ""
        )
    )
    return len(failed)
