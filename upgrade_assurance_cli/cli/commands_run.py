"""A run of operational commands on firewalls and Panoramas, and the report of what each returned.

Every device runs at the same time. For each one the tool connects, notes what the device is (hostname, model, serial,
PAN-OS version), runs every command in order, and keeps the output, or the error, of each. A command that fails on a
device does not stop the others. The results of each device are saved as JSON in the results folder, and one HTML
report covers the whole run: open it in a browser, search it, print it to PDF.
"""

import datetime
import html
import json
import pathlib
from typing import Callable

from upgrade_assurance_cli.cli import commands as commands_module
from upgrade_assurance_cli.cli import filenames
from upgrade_assurance_cli.cli.progress import reporter_for, run_with_progress
from upgrade_assurance_cli.cli.results import DeviceResult, friendly_error
from upgrade_assurance_cli.cli.runner import get_firewall_proxy_from_args
from upgrade_assurance_cli.cli.utils import ENCODING, log


def _identity(proxy) -> dict:
    try:
        info = (proxy.op_parser("show system info") or {}).get("system") or {}
    except Exception:
        info = {}
    return {key: info.get(key) for key in ("hostname", "model", "serial", "sw-version")}


def run(
    devices: list,
    commands: list[str],
    store_path: pathlib.Path,
    report_path: pathlib.Path | None,
    on_report: Callable[[pathlib.Path], None] | None = None,
) -> list[DeviceResult]:
    """Runs the checked `commands` on every device and writes the report. Returns one result per device."""
    commands = commands_module.check_all(commands)
    store_path = pathlib.Path(store_path)
    store_path.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now()
    outputs: dict[str, dict] = {}

    def worker(device) -> DeviceResult:
        progress = reporter_for(device.hostname)
        try:
            progress("Connecting")
            proxy = get_firewall_proxy_from_args(
                device.username, device.password, device.hostname
            )
            identity = _identity(proxy)
            done = []
            for n, command in enumerate(commands, 1):
                progress(
                    f"Running command {n} of {len(commands)}",
                    round(100 * (n - 1) / len(commands)),
                )
                try:
                    done.append(
                        {
                            "command": command,
                            "ok": True,
                            "output": commands_module.run(proxy._fw, command),
                        }
                    )
                except Exception as e:  # this command only: the next one still runs
                    reason = commands_module.describe_error(e) or friendly_error(e)
                    done.append({"command": command, "ok": False, "output": reason})
            record = {"device": {"host": device.hostname, "name": getattr(device, "name", None), **identity},
                      "taken_at": datetime.datetime.now().isoformat(timespec="seconds"), "commands": done}  # fmt: skip
            outputs[device.hostname] = record
            serial = identity.get("serial") or getattr(device, "serial", None)
            target = store_path / filenames.build(
                "command-output", device.hostname, name=identity.get("hostname") or getattr(device, "name", None),
                model=identity.get("model"), serial=serial, when=stamp,
            )  # fmt: skip
            target.write_text(json.dumps(record, indent=2), encoding=ENCODING)
            failed = sum(1 for c in done if not c["ok"])
            message = f"{len(done) - failed} of {len(done)} commands returned output"
            return DeviceResult(device.hostname, failed < len(done), message, output_file=str(target),
                                name=getattr(device, "name", None))  # fmt: skip
        except Exception as e:
            log.error(f"{device.hostname}: commands could not run: {e}")
            log.debug(
                f"{device.hostname}: commands could not run", exc_info=True
            )  # the trace is for troubleshooting
            return DeviceResult(
                device.hostname,
                False,
                friendly_error(e),
                name=getattr(device, "name", None),
            )

    results = run_with_progress(worker, devices, "Running commands")
    if report_path is not None and outputs:
        report_path = pathlib.Path(report_path)
        report_path.mkdir(parents=True, exist_ok=True)
        ordered = [outputs[r.hostname] for r in results if r.hostname in outputs]
        report = report_path / _report_name(ordered, stamp)
        report.write_text(render(ordered, commands, stamp), encoding=ENCODING)
        if on_report:
            on_report(report)
    return results


def _report_name(records: list[dict], stamp: datetime.datetime) -> str:
    """One device: named after it. Several: named after how many (see `filenames`)."""
    if len(records) != 1:
        return filenames.build_group("command-output", f"{len(records)}-devices", stamp)
    device = records[0]["device"]
    return filenames.build(
        "command-output",
        device["host"],
        name=device.get("hostname") or device.get("name"),
        model=device.get("model"),
        serial=device.get("serial"),
        when=stamp,
        extension=".html",
    )


CSS = """
body { font-family: -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; color: #222; margin: 32px; }
h1 { color: #b5341b; margin-bottom: 4px; } h2 { margin-top: 36px; border-bottom: 2px solid #b5341b; padding-bottom: 4px; }
.muted { color: #666; } table { border-collapse: collapse; width: 100%; margin: 12px 0; font-size: 14px; }
th, td { border: 1px solid #ddd; padding: 6px 8px; text-align: left; vertical-align: top; } th { background: #f4f4f4; }
.command { font-family: Menlo, Consolas, monospace; font-weight: 600; margin: 18px 0 6px; }
pre { background: #f7f7f7; border: 1px solid #e3e3e3; padding: 10px 12px; white-space: pre-wrap; word-break: break-word;
      font-size: 12.5px; max-height: 600px; overflow: auto; }
.failed { color: #b5341b; } .ok { color: #2e7d32; }
@media print { pre { max-height: none; } h2 { page-break-before: always; } }
"""


def render(
    records: list[dict], commands: list[str], generated: datetime.datetime
) -> str:
    """The report: a summary of every device, then each device's commands and what they returned."""
    e = html.escape

    def label(device: dict) -> str:
        return device.get("hostname") or device.get("name") or device["host"]

    rows = "".join(
        f"<tr><td>{e(label(r['device']))}</td><td>{e(r['device']['host'])}</td><td>{e(r['device'].get('model') or '')}</td>"
        f"<td>{e(r['device'].get('serial') or '')}</td><td>{e(r['device'].get('sw-version') or '')}</td>"
        f"<td>{sum(c['ok'] for c in r['commands'])} of {len(r['commands'])}</td></tr>"
        for r in records
    )
    pages = []
    for r in records:
        blocks = "".join(
            f'<div class="command">&gt; {e(c["command"])}</div>'
            + (f"<pre>{e(c['output']) or '(no output)'}</pre>" if c["ok"]
               else f'<p class="failed">The command did not run: {e(c["output"])}</p>')  # fmt: skip
            for c in r["commands"]
        )
        pages.append(
            f"<h2>{e(label(r['device']))} <span class=\"muted\">({e(r['device']['host'])})</span></h2>"
            f'<p class="muted">Read {e(r["taken_at"].replace("T", " "))}</p>{blocks}'
        )
    listed = "".join(f"<li><code>{e(c)}</code></li>" for c in commands)
    return (
        f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Command output</title><style>{CSS}</style>'
        f'</head><body><h1>Command output</h1><p class="muted">Generated {generated:%Y-%m-%d %H:%M} for '
        f"{len(records)} device{'s' if len(records) != 1 else ''}.</p><h3>Commands</h3><ul>{listed}</ul>"
        f"<h3>Devices</h3><table><tr><th>Device</th><th>Address</th><th>Model</th><th>Serial</th><th>PAN-OS</th>"
        f"<th>Commands with output</th></tr>{rows}</table>{''.join(pages)}</body></html>"
    )
