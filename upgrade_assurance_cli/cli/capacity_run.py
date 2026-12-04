"""A capacity run: analyze tech support files, judge each firewall, keep the result, write the report.

The files can be ones exported earlier, or exported from the firewalls named for the run. Each is handled in its own
worker, with progress and with a stop honored at every step, then everything is judged together and one report is
written.
"""

import datetime
import json
import pathlib
from dataclasses import dataclass, field
from typing import Callable

from upgrade_assurance_cli.cli import capacity_analyze as analyze_module
from upgrade_assurance_cli.cli.capacity_analyze import (
    DEFAULT_CRITICAL,
    DEFAULT_WARNING,
    Analysis,
)
from upgrade_assurance_cli.cli.capacity_collect import (
    CollectError,
    DeviceSnapshot,
    collect_tsf,
)
from upgrade_assurance_cli.cli.capacity_report import render_report
from upgrade_assurance_cli.cli.limits import Limits
from upgrade_assurance_cli.cli.progress import reporter_for, run_with_progress
from upgrade_assurance_cli.cli.results import DeviceResult, friendly_error
from upgrade_assurance_cli.cli.exporter import ExporterArguments, export_config
from upgrade_assurance_cli.cli.utils import ENCODING, log


@dataclass
class FileArg:
    """A tech support file, shaped like a device so that it can be run the same way."""

    path: pathlib.Path
    name: str | None = None
    label: str | None = None  # set when another file of the run has the same name

    @property
    def hostname(self) -> str:
        return self.label or self.path.name


def distinct(files: list[FileArg]) -> list[FileArg]:
    """Each file once, and files with the same name in different folders told apart by their folder."""
    unique = []
    for f in files:
        if f.path.resolve() not in {u.path.resolve() for u in unique}:
            unique.append(f)
    names = [f.path.name for f in unique]
    for f in unique:
        if names.count(f.path.name) > 1:
            f.label = f"{f.path.parent.name}/{f.path.name}"
    return unique


@dataclass
class ExportArg:
    """A firewall to export a tech support file from, which is then analyzed: one task, shown as one device."""

    export: ExporterArguments

    @property
    def hostname(self) -> str:
        return self.export.hostname

    @property
    def name(self) -> str | None:
        return self.export.name


@dataclass
class Options:
    warning: float = DEFAULT_WARNING
    critical: float = DEFAULT_CRITICAL
    window: str | None = None  # None, "hour", "day", "week", "month" or "all"
    stat: str = "average"
    limits: Limits | None = None
    store_path: pathlib.Path = pathlib.Path("store")
    report_path: pathlib.Path | None = pathlib.Path("reports")  # None: no report
    on_report: Callable[[pathlib.Path], None] | None = None
    notes: list[str] = field(default_factory=list)


def stored_name(snapshot: DeviceSnapshot) -> str:
    """capacity_<address>_<serial>_<time>.json, like the other results (the time is when the reading was made)."""
    when = int((snapshot.taken_at or datetime.datetime.now()).timestamp())
    parts = [
        "capacity",
        (snapshot.host or snapshot.hostname or "device").replace(":", "-"),
        snapshot.serial,
        str(when),
    ]
    return "_".join(p for p in parts if p) + ".json"


def summary(analysis: Analysis) -> str:
    counts = analysis.counts
    problems = counts["over"] + counts["critical"]
    bits = []
    if problems:
        bits.append(f"{problems} critical")
    if counts["warning"]:
        bits.append(f"{counts['warning']} warning")
    if analysis.verdict == "unknown":
        return "no limits are known for this model"
    return ", ".join(bits) if bits else "within capacity"


def read_all(
    devices: list, files: list[FileArg]
) -> tuple[list[DeviceResult], dict[str, DeviceSnapshot]]:
    """Analyses every tech support file at the same time: the ones given, and for each firewall given, one exported
    from it first. Returns the results and the snapshots, by host or file name."""
    snapshots: dict[str, DeviceSnapshot] = {}

    def worker(item) -> DeviceResult:
        progress = reporter_for(item.hostname)
        name = getattr(item, "name", None)
        try:
            path = getattr(item, "path", None)
            if isinstance(item, ExportArg):
                exported = export_config(item.export)  # reports its own progress
                if not exported.success:
                    return DeviceResult(
                        item.hostname, False, exported.message, name=name
                    )
                path = pathlib.Path(exported.output_file)
            progress("Analyzing the tech support file")
            snapshot = collect_tsf(path)
            if name and not snapshot.hostname:
                snapshot.hostname = name
            snapshots[item.hostname] = snapshot
            return DeviceResult(item.hostname, True, name=name)
        except CollectError as e:
            return DeviceResult(item.hostname, False, str(e), name=name)
        except Exception as e:
            log.error(f"{item.hostname}: capacity read failed: {e}")
            log.debug(
                f"{item.hostname}: capacity read failed", exc_info=True
            )  # the trace is for troubleshooting
            return DeviceResult(item.hostname, False, friendly_error(e), name=name)

    items = [*devices, *distinct(files)]
    results = run_with_progress(worker, items, "Capacity analysis")
    return results, snapshots


def finish(
    results: list[DeviceResult], snapshots: dict[str, DeviceSnapshot], options: Options
) -> list[Analysis]:
    """Judges what was read, keeps each result, and writes the report. Each firewall is judged on what was read from
    it in this run alone, never on earlier runs. The results are
    updated in place: each successful one now says how its firewall is doing and where its result was saved.
    """
    limits = options.limits or Limits()
    analyses: list[Analysis] = []
    stored: list[pathlib.Path] = []
    for result in results:
        snapshot = snapshots.get(result.hostname)
        if not result.success or snapshot is None:
            continue
        analysis = analyze_module.analyze(
            snapshot, limits, warning=options.warning, critical=options.critical, window=options.window,
            stat=options.stat,
        )  # fmt: skip
        analyses.append(analysis)
        options.store_path.mkdir(parents=True, exist_ok=True)
        target = options.store_path / stored_name(snapshot)
        target.write_text(
            json.dumps(analyze_module.stored_form(analysis), indent=2, default=str),
            encoding=ENCODING,
        )
        stored.append(target)
        result.output_file = str(target)
        result.message = summary(analysis)
        result.name = result.name or snapshot.hostname
        result.details = {"verdict": analysis.verdict, "counts": analysis.counts}
    if analyses and options.report_path is not None:
        options.report_path.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
        report = options.report_path / f"capacity-report_{stamp}.html"
        report.write_text(render_report(analyses), encoding="utf-8")
        log.info(f"Capacity report written to {report}")
        for (
            target
        ) in (
            stored
        ):  # each result says which report it is in, so it can be found from the device
            data = json.loads(target.read_text(encoding=ENCODING))
            data["report"] = report.name
            target.write_text(
                json.dumps(data, indent=2, default=str), encoding=ENCODING
            )
        if options.on_report:
            options.on_report(report)
    return analyses


def run(devices: list, files: list[FileArg], options: Options) -> list[DeviceResult]:
    results, snapshots = read_all(devices, files)
    finish(results, snapshots, options)
    return results
