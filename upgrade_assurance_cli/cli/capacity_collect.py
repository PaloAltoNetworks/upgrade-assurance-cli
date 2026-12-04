"""What a firewall is using, read from its tech support file (TSF), as a `DeviceSnapshot`:

* from the firewall's own command output: its model, serial and version, and its sessions, connections per second and
  throughput;
* from its configuration: how many rules, objects, zones and so on it holds;
* from its monitor logs: the CPU and memory of the data plane and the management plane over the last few days.

A firewall that Panorama manages gets most of its policy pushed to it. That policy is not in `running-config.xml`: the
firewall merges what was pushed into `.merged-running-config.xml`, and that merged file is what is counted when there
is one. Counting the plain running config would report a firewall with 25 rules as having none.
"""

import datetime
import pathlib
import re
import tarfile
from dataclasses import dataclass, field, replace
from typing import Any
from xml.etree import ElementTree as ET

RUNNING_CONFIG = "./opt/pancfg/mgmt/saved-configs/running-config.xml"
MERGED_CONFIG = "./opt/pancfg/mgmt/saved-configs/.merged-running-config.xml"
MAX_MEMBER = 200_000_000  # a config file larger than this is not read: a damaged or unexpected file


class CollectError(Exception):
    """A device that could not be read, with a reason that can be shown as it is."""


@dataclass
class Evidence:
    """Where one number of the report came from, how it was counted and what was found: enough to check it by hand."""

    source: str  # the file and path, or the command
    how: str  # the rule that was applied
    detail: str = (
        ""  # what was found: a breakdown, the names, the line quoted from the output
    )


@dataclass(frozen=True)
class Reading:
    """What the firewall was doing at one moment: from the data plane's own monitor log in a TSF (every 10 minutes)."""

    t: datetime.datetime
    sessions: int  # allocated sessions
    kbps: int  # throughput
    cps: int  # new connections per second


@dataclass(frozen=True)
class MgmtReading:
    """The management plane at one moment: the CPU busy % (average, and the highest, over the last 180 seconds) and the
    memory used %, as its monitor log records them."""

    t: datetime.datetime | None
    cpu: float | None
    memory: float | None
    cpu_max: float | None = None


@dataclass(frozen=True)
class DpReading:
    """The data plane at one minute, as its monitor log records it: the CPU (the average of all its cores, and the
    busiest core) and its memory resources in use, in %: the packet buffer, the packet descriptors and, on models that
    have them, the on-chip packet descriptors (each the average and the highest of the minute).
    """

    t: datetime.datetime
    cpu: float | None
    cpu_max: float | None
    buffer: float | None
    buffer_max: float | None
    descriptor: float | None = None
    descriptor_max: float | None = None
    onchip: float | None = None
    onchip_max: float | None = None


@dataclass
class DeviceSnapshot:
    source: str  # "tsf": everything is read from a tech support file
    host: str = ""
    taken_at: datetime.datetime | None = None
    file: str | None = None  # the TSF it was read from
    hostname: str | None = None
    serial: str | None = None
    model: str | None = None
    family: str | None = None
    sw_version: str | None = None
    uptime: str | None = None
    vm_tier: str | None = None  # a VM's size class, like T1-5.5GB
    session_maximum: int | None = None  # what the firewall itself says it supports
    # the limits the firewall enforces, from platform.xml in the file: max-policy-rule, max-address, ... -> number
    platform_limits: dict[str, int] = field(default_factory=dict)
    # limits the firewall states itself in command output, by report row: row -> (limit, where it says so)
    reported_limits: dict[str, tuple[int, str]] = field(default_factory=dict)
    vm_mode: str | None = None  # a VM's hypervisor or cloud (vm-mode)
    vm_vcpus: int | None = None  # a VM's vCPUs (vm-cpu-count)
    counts: dict[str, float | int | None] = field(default_factory=dict)  # by report row
    peaks: dict[str, float] = field(
        default_factory=dict
    )  # busiest moments, in % of capacity
    # the session table's utilization in %, as the firewall recorded it: window -> {"average": [...], "maximum": [...]},
    # newest first. Windows: minute (60 values), hour (24), day (7), week (13).
    session_history: dict[str, dict[str, list[int]]] = field(default_factory=dict)
    notes: list[str] = field(
        default_factory=list
    )  # what the reader should know about these numbers
    evidence: dict[str, Evidence] = field(default_factory=dict)  # by report row
    # the firewall's activity over time, oldest first, all data planes added together (from a TSF's dp-monitor.log)
    timeline: list[Reading] = field(default_factory=list)
    timeline_source: str = ""  # where the timeline was read from, in words
    sessions_since_boot: int | None = (
        None  # sessions created since the firewall last started
    )
    uptime_s: int | None = None  # how long it has been running, in seconds
    # the data plane CPU in %, as the firewall's own resource monitor recorded it, all cores and data planes together:
    # window -> {"average": [...], "maximum": [...]}, newest first. Windows: minute (60), hour (24), day (7), week (13).
    cpu_history: dict[str, dict[str, list[int]]] = field(default_factory=dict)
    dp_cpu_now: float | None = None  # the data plane CPU over the last minute
    # the management plane: what the tech support file's monitor recorded over its days, oldest first, and the latest
    mp_timeline: list[MgmtReading] = field(default_factory=list)
    mp_now: MgmtReading | None = None
    # the data plane's load every minute for the days its monitor log covers, oldest first (all data planes together)
    dp_timeline: list[DpReading] = field(default_factory=list)
    # the data plane's packet buffer in %, as the firewall's resource monitor recorded it (same shape as session_history)
    buffer_history: dict[str, dict[str, list[int]]] = field(default_factory=dict)
    # the same history for every memory resource the firewall reports, by its name (DP_MEMORY)
    memory_history: dict[str, dict[str, dict[str, list[int]]]] = field(
        default_factory=dict
    )

    panorama: bool = False  # a Panorama (M-Series or virtual), not a firewall

    @property
    def is_vm(self) -> bool:
        return (self.family or "").lower() == "vm"


# ----------------------------------------------------------------------------------------------------------------
# Command output, as text (a TSF holds the output of many commands in one file)
# ----------------------------------------------------------------------------------------------------------------


def section(text: str, command: str) -> str:
    """The output of one command from a TSF's command-output file, up to the next command."""
    match = re.search(r"^> %s *$" % re.escape(command), text, re.M)
    if not match:
        return ""
    rest = text[match.end() :]
    following = re.search(r"^> \S", rest, re.M)
    return rest[: following.start()] if following else rest


def key_values(block: str) -> dict[str, str]:
    """'key: value' lines as a dict."""
    found = {}
    for line in block.splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip() and " " not in key.strip():
            found[key.strip()] = value.strip()
    return found


def number(text: Any) -> int | None:
    match = re.search(r"-?\d[\d,]*", str(text or ""))
    return int(match.group(0).replace(",", "")) if match else None


def parse_session_info(block: str) -> dict[str, int | None]:
    """From `show session info` as text."""

    def find(label: str) -> int | None:
        m = re.search(r"^\s*%s:\s*([\d,]+)" % re.escape(label), block, re.M)
        return int(m.group(1).replace(",", "")) if m else None

    return {
        "maximum": find("Number of sessions supported"),
        "active": find("Number of allocated sessions"),
        "cps": find("New connection establish rate"),
        "kbps": find("Throughput"),
        "pps": find("Packet rate"),
        "created": find("Number of sessions created since bootup"),
    }


def uptime_seconds(text: str | None) -> int | None:
    """'14 days, 4:49:41', '1 day, 0:00:05' or '4:49:41' -> seconds."""
    match = re.fullmatch(r"\s*(?:(\d+)\s+days?,\s*)?(\d+):(\d\d):(\d\d)\s*", text or "")
    if not match:
        return None
    days, hours, minutes, seconds = (int(g or 0) for g in match.groups())
    return ((days * 24 + hours) * 60 + minutes) * 60 + seconds


def parse_system_time(value: str | None) -> datetime.datetime | None:
    try:
        return datetime.datetime.strptime(value or "", "%a %b %d %H:%M:%S %Y")
    except ValueError:
        return None


WINDOW_OF_HEADING = {
    "minute": "per minute",
    "hour": "per hour",
    "day": "per day",
    "week": "per week",
}


def session_history_from_text(
    block: str, name: str = "session"
) -> dict[str, dict[str, list[int]]]:
    """A utilization history (the sessions by default; "packet buffer" for the data plane's buffers) from
    `show running resource-monitor` as text (a TSF holds it that way)."""
    history: dict[str, dict[str, list[int]]] = {}
    for window, heading in WINDOW_OF_HEADING.items():
        start = block.find(f"sampling data ({heading})")
        if start < 0:
            continue
        end = block.find("Resource monitoring sampling data", start + 10)
        part = block[start : end if end > 0 else len(block)]
        for stat in ("average", "maximum"):
            match = re.search(
                r"%s \(%s\):\s*\n((?:[ \t]*\d[\d \t]*\n?)+)" % (re.escape(name), stat),
                part,
            )
            if match:
                history.setdefault(window, {})[stat] = [
                    int(v) for v in match.group(1).split()
                ]
    return history


# ----------------------------------------------------------------------------------------------------------------
# CPU and memory
# ----------------------------------------------------------------------------------------------------------------

_CPU_WINDOWS = ("minute", "hour", "day", "week")


def _cell(token: str) -> int | None:
    return None if token == "*" else int(token)


def _tables(part: str, paired: bool) -> list[list[int | None]]:
    """The per-core tables of one resource monitor section: one list of values per time step (newest first), the cores
    of all the tables side by side. With `paired`, each core has an average and a maximum column.
    """
    lines = part.splitlines()
    steps: list[list[int | None]] = []
    i = 0
    while i < len(lines):
        head = re.match(r"^\s*core\s+((?:\d+\s*)+)$", lines[i])
        if not head:
            i += 1
            continue
        cores = len(head.group(1).split())
        i += 1
        if paired and i < len(lines) and re.match(r"^\s*(avg|max)\b", lines[i]):
            i += 1
        row = 0
        while i < len(lines) and re.match(r"^\s*(?:[\d*]+\s*)+$", lines[i]):
            cells = [_cell(c) for c in lines[i].split()]
            if len(cells) == cores * (2 if paired else 1):
                if row >= len(steps):
                    steps.append([])
                steps[row].extend(cells)
            row += 1
            i += 1
    return steps


def _cpu_window(part: str, paired: bool) -> tuple[list[float], list[float], int] | None:
    """(average per time step, busiest core per time step, cores used), newest first, from one section's tables."""
    steps = _tables(part, paired)
    if not steps:
        return None
    averages, maxima, cores = [], [], 0
    for row in steps:
        a = row[0::2] if paired else row
        m = row[1::2] if paired else row
        used = [v for v in a if v is not None]
        top = [v for v in m if v is not None]
        cores = max(cores, len(used))
        averages.append(sum(used) / len(used) if used else None)
        maxima.append(max(top) if top else None)
    if all(v is None for v in averages):
        return None
    return averages, maxima, cores


def _merge_planes(planes: list[dict[str, tuple]]) -> dict[str, dict[str, list[int]]]:
    """Several data planes into one: the average weighted by each plane's cores, the maximum of the busiest."""
    history: dict[str, dict[str, list[int]]] = {}
    for window in _CPU_WINDOWS:
        found = [p[window] for p in planes if p.get(window)]
        if not found:
            continue
        length = max(len(f[0]) for f in found)
        avg, mx = [], []
        for n in range(length):
            weighted = [
                (f[0][n], f[2]) for f in found if n < len(f[0]) and f[0][n] is not None
            ]
            tops = [f[1][n] for f in found if n < len(f[1]) and f[1][n] is not None]
            if not weighted:
                break
            weight = sum(w for _, w in weighted) or 1
            avg.append(round(sum(v * w for v, w in weighted) / weight))
            mx.append(int(max(tops)) if tops else avg[-1])
        if avg:
            history[window] = {"average": avg, "maximum": mx}
    return history


def cpu_from_text(block: str) -> tuple[dict[str, dict[str, list[int]]], float | None]:
    """The data plane CPU history, and the CPU over the last minute, from `show running resource-monitor` as text."""
    marker = "Resource monitoring sampling data (per second)"
    starts = [m.start() for m in re.finditer(re.escape(marker), block)]
    planes, now = [], []
    for n, start in enumerate(starts):
        segment = block[start : starts[n + 1] if n + 1 < len(starts) else len(block)]
        plane: dict[str, tuple] = {}
        for window, heading in WINDOW_OF_HEADING.items():
            if window == "second":
                continue
            at = segment.find(f"sampling data ({heading})")
            if at < 0:
                continue
            end = segment.find("Resource monitoring sampling data", at + 10)
            got = _cpu_window(segment[at : end if end > 0 else len(segment)], True)
            if got:
                plane[window] = got
        end = segment.find("Resource monitoring sampling data", 10)
        seconds = _cpu_window(segment[: end if end > 0 else len(segment)], False)
        if seconds:
            used = [v for v in seconds[0] if v is not None]
            now.append((sum(used) / len(used), seconds[2]))
        if plane:
            planes.append(plane)
    weight = sum(w for _, w in now)
    return _merge_planes(planes), (
        round(sum(v * w for v, w in now) / weight, 1) if weight else None
    )


_MP_HEAD = re.compile(
    r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\.\d+ [-+]\d{4}\s+--- (cpu|memory)\n", re.M
)
MP_MONITOR = re.compile(r"(^|/)(log/pan|pancfg/mgmt/log)/mp-monitor\.log(\.\d+)?$")
_MP_CPU = re.compile(r"Last 180 seconds\s*\nAvg \(%\)\s+Max \(%\)\s*\n\s*(\d+)\s+(\d+)")
_MP_MEMORY = re.compile(
    r"Last 180 seconds\s*\nType[^\n]*\n\s*Mem\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)"
)
PAIR_SECONDS = (
    30  # a cpu block and the memory block after it are one reading when this close
)


def mp_samples(text: str) -> list[MgmtReading]:
    """The management plane readings of a monitor log. Every few minutes the log holds a `cpu` block (the average and the
    highest CPU % over the last 180 seconds) and a `memory` block, whose memory in use is (total - available) / total.
    The same blocks are in a tech support file's log and in what the CLI prints for it, so one reader serves both.
    """
    found: list[tuple[datetime.datetime, str, tuple]] = []
    for head in _MP_HEAD.finditer(text):
        body = text[head.end() : head.end() + 400]
        when = datetime.datetime.fromisoformat(head.group(1))
        if head.group(2) == "cpu":
            match = _MP_CPU.match(body)
            if match:
                found.append(
                    (when, "cpu", (float(match.group(1)), float(match.group(2))))
                )
        else:
            match = _MP_MEMORY.match(body)
            if match and int(match.group(3)):
                total, available = int(match.group(3)), int(match.group(4))
                used = max(0.0, min(100.0, (total - available) * 100 / total))
                found.append((when, "memory", (round(used, 1),)))
    readings: list[MgmtReading] = []
    for when, kind, values in sorted(found, key=lambda f: f[0]):
        last = readings[-1] if readings else None
        close = last is not None and (when - last.t).total_seconds() <= PAIR_SECONDS
        if kind == "cpu":
            if close and last.cpu is None:
                readings[-1] = replace(last, cpu=values[0], cpu_max=values[1])
            else:
                readings.append(MgmtReading(when, values[0], None, values[1]))
        elif close and last.memory is None:
            readings[-1] = replace(last, memory=values[0])
        else:
            readings.append(MgmtReading(when, None, values[0]))
    return readings


def mp_monitor_timeline(tar: tarfile.TarFile) -> list[MgmtReading]:
    """Every management plane reading of a TSF (the current monitor log and its rotated copies), oldest first."""
    found = []
    for member in tar.getmembers():
        if (
            not (MP_MONITOR.search(member.name) and member.isfile())
            or member.size > MAX_MEMBER
        ):
            continue
        handle = tar.extractfile(member)
        if handle is not None:
            found += mp_samples(handle.read().decode("utf-8", errors="replace"))
    unique = {r.t: r for r in found}
    return [unique[t] for t in sorted(unique)]


def session_peak(block: str) -> float | None:
    """The busiest the session table was in the last hour, in %, from `show running resource-monitor`."""
    match = re.search(r"session \(maximum\):\s*\n(.*?)(?:\n\S|\Z)", block, re.S)
    values = [int(v) for v in re.findall(r"\d+", match.group(1))] if match else []
    return float(max(values)) if values else None


DP_MONITOR = re.compile(r"(^|/)(log/pan|pancfg/mgmt/log)/dp-monitor\.log(\.\d+)?$")
_MONITOR_HEAD = re.compile(
    r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\.\d+ [-+]\d{4}\s+--- (\S+)"
)
_MONITOR_FIELDS = {
    "dp": re.compile(r"target-dp:\s+(\S+)"),
    "sessions": re.compile(r"Number of allocated sessions:\s+(\d+)"),
    "kbps": re.compile(r"Throughput:\s+(\d+) kbps"),
    "cps": re.compile(r"New connection establish rate:\s+(\d+) cps"),
}
TIMELINE_SLOT = (
    10  # minutes: the data plane writes its session figures every 10 minutes
)


def monitor_samples(text: str, dataplane: str = "") -> list[dict]:
    """The session figures a data plane's monitor log holds: each `--- panio` block carries the output of
    `show session info` at that moment. Blocks without those figures are skipped."""
    samples, current = [], None
    for line in text.splitlines():
        head = _MONITOR_HEAD.match(line)
        if head:
            current = (
                {"t": datetime.datetime.fromisoformat(head.group(1)), "dp": dataplane}
                if head.group(2) == "panio"
                else None
            )
            if current is not None:
                samples.append(current)
            continue
        if current is not None:
            for key, pattern in _MONITOR_FIELDS.items():
                if key not in current or (key == "dp" and not current["dp"]):
                    match = pattern.search(line)
                    if match:
                        current[key] = match.group(1)
    last = dataplane
    for (
        sample
    ) in (
        samples
    ):  # a block that does not name its data plane is the one named before it
        sample["dp"] = sample.get("dp") or last
        last = sample["dp"]
    return [s for s in samples if {"sessions", "kbps", "cps"} <= s.keys()]


def build_timeline(samples: list[dict]) -> list[Reading]:
    """One reading per 10-minute slot, the data planes added together. A slot is kept only when every data plane
    reported in it, so a firewall with several data planes is never under-counted."""
    dataplanes = {s["dp"] for s in samples}
    slots: dict[datetime.datetime, dict] = {}
    for s in samples:
        t = s["t"]
        slot = t.replace(
            minute=t.minute - t.minute % TIMELINE_SLOT, second=0, microsecond=0
        )
        entry = slots.setdefault(
            slot, {"t": t, "dps": set(), "sessions": 0, "kbps": 0, "cps": 0}
        )
        if s["dp"] in entry["dps"]:
            continue  # the same data plane twice in one slot: the first is kept
        entry["dps"].add(s["dp"])
        entry["t"] = max(entry["t"], t)
        for key in ("sessions", "kbps", "cps"):
            entry[key] += int(s[key])
    return [
        Reading(e["t"], e["sessions"], e["kbps"], e["cps"])
        for _, e in sorted(slots.items())
        if e["dps"] == dataplanes
    ]


def dataplane_label(path: str) -> str:
    """Which data plane a monitor log is from, by where it is kept. On a modular chassis the same `dp1` exists in every
    slot, so the slot is part of the name (`s3dp1`): two slots' data planes are never taken for one, which would count
    the firewall's throughput and sessions short. A log that does not say (one data plane) takes the name its blocks
    give."""
    name = path.replace("\\", "/")
    slot = re.search(r"/var/(s\d+)/(dp\d+)/", name)
    if slot:
        return slot.group(1) + slot.group(2)
    folder = re.search(r"var\.(dp\d+)/", name)
    return folder.group(1) if folder else ""


_BLOCK_HEAD = re.compile(
    r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\.\d+ [-+]\d{4}\s+--- (\S+)\n", re.M
)  # every block of a monitor log starts like this
_DP_LOAD = "CPU load (%) during last 15 minutes"
# the data plane's memory resources, as the firewall names them -> the reading's fields for the average and the highest
DP_MEMORY = {
    "packet buffer": ("buffer", "buffer_max"),
    "packet descriptor": ("descriptor", "descriptor_max"),
    "packet descriptor (on-chip)": ("onchip", "onchip_max"),
}
_MEMORY_LINE = re.compile(
    r"^(packet buffer|packet descriptor|packet descriptor \(on-chip\)) \((average|maximum)\):$"
)
_LOAD_ROW = re.compile(r"^\s*[\d*]+(\s+[\d*]+)+\s*$")


def _cell_or_none(token: str) -> int | None:
    return None if token == "*" else int(token)


def dp_load_sections(
    body: str,
) -> list[tuple[list[list[int | None]], dict[str, dict[str, list]]]]:
    """The per-minute part of one `panio` block: for each data plane it covers, the CPU rows (one per minute, newest
    first, each core's average then its highest) and the packet buffer's averages and highest values.
    """
    lines = [line[1:] if line.startswith(":") else line for line in body.splitlines()]
    sections, i = [], 0
    while i < len(lines):
        if not lines[i].startswith(_DP_LOAD):
            i += 1
            continue
        i += 1
        # the cores come in tables of up to 8 (cores 0-7, 8-15, ...): each minute's row is the same row of every table
        rows: list[list[int | None]] = []
        while i < len(lines) and lines[i].lstrip().startswith("core"):
            i += 2  # the core numbers, and "avg max" for each core
            n = 0
            while i < len(lines) and _LOAD_ROW.match(lines[i]):
                values = [_cell_or_none(t) for t in lines[i].split()]
                if n < len(rows):
                    rows[n].extend(values)
                else:
                    rows.append(values)
                n += 1
                i += 1
        memory: dict[str, dict[str, list]] = {}
        while i < len(lines) and not lines[i].startswith(("target-dp", _DP_LOAD)):
            match = _MEMORY_LINE.match(lines[i].strip())
            i += 1
            if not match:
                continue
            values: list = []
            while (
                i < len(lines)
                and re.fullmatch(r"[\d*\s]+", lines[i])
                and lines[i].strip()
            ):
                values += [
                    _cell_or_none(t) for t in lines[i].split()
                ]  # a series can go on over two lines
                i += 1
            memory.setdefault(match.group(1), {})[match.group(2)] = values
        if rows:
            sections.append((rows, memory))
    return sections


def dp_load_timeline(
    blocks: list[tuple[str, datetime.datetime, str]],
) -> list[DpReading]:
    """One reading a minute from every `panio` block of every data plane: (data plane, time of the block, its text).
    Each block holds the 15 minutes before it, newest first, and blocks come about every 10 minutes, so a minute is
    usually in two blocks; the newer one is kept. The data planes are then added together: the CPU is the average of
    all their cores and the busiest core of any; the packet buffer is that of the fullest data plane.
    """
    minutes: dict[datetime.datetime, dict[str, tuple]] = {}
    for plane, when, body in sorted(blocks, key=lambda b: b[1]):
        start = when.replace(second=0, microsecond=0)
        for index, (rows, memory) in enumerate(dp_load_sections(body)):
            key = f"{plane}#{index}"
            for n, row in enumerate(rows):
                loads = [v for v in row[0::2] if v is not None]
                tops = [v for v in row[1::2] if v is not None]
                used = {
                    name: tuple(
                        (
                            (series.get(kind) or [])[n]
                            if n < len(series.get(kind) or [])
                            else None
                        )
                        for kind in ("average", "maximum")
                    )
                    for name, series in memory.items()
                }
                minutes.setdefault(start - datetime.timedelta(minutes=n), {})[key] = (
                    sum(loads),
                    len(loads),
                    max(tops) if tops else None,
                    used,
                )
    readings = []
    for t in sorted(minutes):
        planes = minutes[t].values()
        cores = sum(p[1] for p in planes)
        tops = [p[2] for p in planes if p[2] is not None]
        fields: dict[str, float | None] = {}
        for name, (average, highest) in DP_MEMORY.items():  # the fullest data plane
            values = [
                p[3][name][0]
                for p in planes
                if name in p[3] and p[3][name][0] is not None
            ]
            maxima = [
                p[3][name][1]
                for p in planes
                if name in p[3] and p[3][name][1] is not None
            ]
            fields[average] = float(max(values)) if values else None
            fields[highest] = float(max(maxima)) if maxima else None
        readings.append(
            DpReading(
                t,
                round(sum(p[0] for p in planes) / cores, 2) if cores else None,
                float(max(tops)) if tops else None,
                **fields,
            )
        )
    return readings


def dp_monitor_timeline(
    tar: tarfile.TarFile,
) -> tuple[list[Reading], str, list[DpReading]]:
    """From every data plane monitor log of a TSF (the current one and its rotated copies): the timeline of sessions,
    throughput and connections per second, where it came from, and the data plane's load every minute. Firewalls with
    one data plane keep the log in var/log/pan; firewalls with several, one per data plane.
    """
    samples = []
    blocks: list[tuple[str, datetime.datetime, str]] = []
    members = sorted(
        (m for m in tar.getmembers() if DP_MONITOR.search(m.name) and m.isfile()),
        key=lambda m: m.name,
    )
    for member in members:
        if member.size > MAX_MEMBER:
            continue
        handle = tar.extractfile(member)
        if handle is None:
            continue
        text = handle.read().decode("utf-8", errors="replace")
        plane = dataplane_label(member.name)
        samples += monitor_samples(text, plane)
        heads = list(_BLOCK_HEAD.finditer(text))
        for n, head in enumerate(heads):
            if head.group(2) == "panio":
                end = heads[n + 1].start() if n + 1 < len(heads) else len(text)
                blocks.append(
                    (
                        plane,
                        datetime.datetime.fromisoformat(head.group(1)),
                        text[head.end() : end],
                    )
                )
    loads = dp_load_timeline(blocks)
    timeline = build_timeline(samples)
    if not timeline:
        return [], "", loads
    planes = sorted({s["dp"] for s in samples})
    where = (
        f"dp-monitor.log ({len(members)} files) in the tech support file: "
        f"{len(timeline)} readings, one every {TIMELINE_SLOT} minutes, "
        f"from {timeline[0].t:%Y-%m-%d %H:%M} to {timeline[-1].t:%Y-%m-%d %H:%M}"
        + (f", {len(planes)} data planes added together" if len(planes) > 1 else "")
    )
    return timeline, where, loads


# ----------------------------------------------------------------------------------------------------------------
# The configuration
# ----------------------------------------------------------------------------------------------------------------

RULEBASES = {
    "security_rules": "security",
    "nat_rules": "nat",
    "decryption_rules": "decryption",
    "app_override_rules": "application-override",
    "qos_rules": "qos",
    "sdwan_rules": "sdwan",
    "pbf_rules": "pbf",
}


def rule_names(root: ET.Element) -> dict[str, set[str]]:
    """The names of the rules each rulebase of a configuration holds, disabled ones included: a disabled rule
    still counts against the firewall's limit."""
    vsys = root.findall("./devices/entry/vsys/entry")
    return {
        key: {
            e.get("name", "") for e in _entries(vsys, f"./rulebase/{name}/rules/entry")
        }
        for key, name in RULEBASES.items()
    }


DEFAULT_RULE = re.compile(
    r"(^|\+)(intrazone|interzone)-default$"
)  # 'intrazone-default', or 'vsys1+intrazone-default'


def rules_in_force(text: str) -> set[str]:
    """The rules in the output of `show running <x>-policy`: each starts a block '"name; index: N" {'. The two default
    rules every firewall has are left out."""
    names = re.findall(r'^\s*"(.+?); index: \d+" \{', text, re.M)
    return {n for n in names if not DEFAULT_RULE.search(n)}


def effective_rules(
    local: dict[str, set[str]], enforced: dict[str, set[str] | None]
) -> dict[str, int]:
    """Rules by rulebase: the firewall's own (disabled ones too) and the ones Panorama pushed that are in force."""
    return {
        key: len(names | (enforced.get(key) or set())) for key, names in local.items()
    }


def _entries(elements: list[ET.Element], path: str) -> list[ET.Element]:
    found: list[ET.Element] = []
    for element in elements:
        found.extend(element.findall(path))
    return found


def _names(items, limit: int = 8) -> str:
    names = sorted(i for i in items if i)
    shown = ", ".join(names[:limit])
    return shown + (f" and {len(names) - limit} more" if len(names) > limit else "")


def quote(block: str, pattern: str) -> str:
    """The line of a command's output that matches, as it reads there."""
    match = re.search(pattern + r".*", block)
    return match.group(0).strip() if match else ""


def survey_configuration(
    root: ET.Element, where: str
) -> tuple[dict[str, int], dict[str, Evidence]]:
    """How many of each thing the configuration holds, by report row, and the evidence for each count.

    Virtual systems are added together, as the limits are for the firewall as a whole. Rules are every rule of every
    rulebase, disabled ones too; the default security rules every virtual system lists are not rules anyone wrote and
    are not counted. Objects are those of the virtual systems plus the ones in `shared`, which the firewall holds just
    the same. `where` names what was read, for the evidence."""
    vsys = root.findall("./devices/entry/vsys/entry")
    shared = root.findall("./shared")
    counts: dict[str, int] = {}
    evidence: dict[str, Evidence] = {}

    def per_vsys(path: str, with_shared: bool = False) -> str:
        parts = [f"{v.get('name', 'vsys')}: {len(v.findall(path)):,}" for v in vsys]
        if with_shared:
            parts.append(f"shared: {len(_entries(shared, path)):,}")
        return ", ".join(parts)

    for key, name in RULEBASES.items():
        path = f"./rulebase/{name}/rules/entry"
        entries = _entries(vsys, path)
        counts[key] = len(entries)
        disabled = sum(1 for e in entries if (e.findtext("disabled") or "") == "yes")
        detail = f"{per_vsys(path)}; of these {disabled} disabled"
        defaults = len(_entries(vsys, "./rulebase/default-security-rules/rules/entry"))
        if key == "security_rules" and defaults:
            detail += f"; the {defaults} default rules (intrazone-default and interzone-default of each virtual system) are not counted"
        evidence[key] = Evidence(
            f"{where}: devices/entry/vsys/entry/rulebase/{name}/rules/entry",
            "Every rule of every virtual system, disabled ones included.",
            detail,
        )

    def counted(key: str, tag: str, how: str) -> list[ET.Element]:
        path = f"./{tag}/entry"
        items = _entries(vsys + shared, path)
        counts[key] = len(items)
        evidence[key] = Evidence(
            f"{where}: devices/entry/vsys/entry/{tag}/entry and shared/{tag}/entry",
            how,
            per_vsys(path, with_shared=True),
        )
        return items

    addresses = counted(
        "address_objects",
        "address",
        "Every address object of every virtual system and of shared.",
    )
    fqdn = sum(1 for a in addresses if a.find("fqdn") is not None)
    counts["fqdn_objects"] = fqdn
    evidence["fqdn_objects"] = Evidence(
        f"{where}: the address objects above",
        "The address objects that have an <fqdn> in them.",
        f"{fqdn:,} of {len(addresses):,} address objects",
    )
    address_groups = counted(
        "address_groups",
        "address-group",
        "Every address group of every virtual system and of shared.",
    )
    biggest = max(
        address_groups, key=lambda g: len(g.findall("./static/member")), default=None
    )
    members = len(biggest.findall("./static/member")) if biggest is not None else 0
    counts["address_group_members"] = members
    evidence["address_group_members"] = Evidence(
        f"{where}: address-group/entry/static/member",
        "The static members of the largest address group (the limit is per group).",
        (
            f"largest: {biggest.get('name')} with {members:,} members"
            if members
            else "no static address group has members"
        ),
    )
    counted(
        "service_objects",
        "service",
        "Every service object of every virtual system and of shared.",
    )
    service_groups = counted(
        "service_groups",
        "service-group",
        "Every service group of every virtual system and of shared.",
    )
    biggest = max(
        service_groups, key=lambda g: len(g.findall("./members/member")), default=None
    )
    members = len(biggest.findall("./members/member")) if biggest is not None else 0
    counts["service_group_members"] = members
    evidence["service_group_members"] = Evidence(
        f"{where}: service-group/entry/members/member",
        "The members of the largest service group (the limit is per group).",
        (
            f"largest: {biggest.get('name')} with {members:,} members"
            if members
            else "no service group has members"
        ),
    )
    routers = [
        e.get("name", "")
        for e in root.findall("./devices/entry/network/virtual-router/entry")
    ]
    counts["virtual_routers"] = len(routers)
    evidence["virtual_routers"] = Evidence(
        f"{where}: devices/entry/network/virtual-router/entry",
        "Every virtual router, the one named default included.",
        _names(routers) or "none",
    )
    wires = [
        e.get("name", "")
        for e in root.findall("./devices/entry/network/virtual-wire/entry")
    ]
    counts["virtual_wires"] = len(wires)
    evidence["virtual_wires"] = Evidence(
        f"{where}: devices/entry/network/virtual-wire/entry",
        "Every virtual wire.",
        _names(wires) or "none",
    )
    counted_zones = _entries(vsys, "./zone/entry")
    counts["security_zones"] = len(counted_zones)
    evidence["security_zones"] = Evidence(
        f"{where}: devices/entry/vsys/entry/zone/entry",
        "Every security zone of every virtual system.",
        f"{per_vsys('./zone/entry')}"
        + (
            f"; {_names(z.get('name', '') for z in counted_zones)}"
            if counted_zones
            else ""
        ),
    )
    apps = _entries(vsys + shared, "./application/entry")
    counts["custom_app_ids"] = len(apps)
    evidence["custom_app_ids"] = Evidence(
        f"{where}: devices/entry/vsys/entry/application/entry and shared/application/entry",
        "Every custom application defined in a virtual system or in shared.",
        f"{per_vsys('./application/entry', with_shared=True)}"
        + (f"; {_names(a.get('name', '') for a in apps)}" if apps else ""),
    )
    return counts, evidence


# ----------------------------------------------------------------------------------------------------------------
# GlobalProtect and VPN tunnels
# ----------------------------------------------------------------------------------------------------------------


def gp_gateway_settings(root: ET.Element) -> dict[str, tuple[bool, bool]]:
    """Each GlobalProtect gateway of a configuration: does it use tunnels, and does it use IPSec for them.

    A gateway with `tunnel-mode no` only identifies users (an internal gateway): its users have no tunnel.
    """
    settings: dict[str, tuple[bool, bool]] = {}
    for holder in root.iter("global-protect-gateway"):
        for gateway in holder.findall("entry"):
            tunnel = (gateway.findtext("tunnel-mode") or "yes").strip().lower() != "no"
            ipsec = (
                gateway.findtext("./ipsec/enable") or "no"
            ).strip().lower() == "yes"
            settings[gateway.get("name", "")] = (tunnel, ipsec)
    return settings


def gp_users_from_text(text: str) -> dict[str, int] | None:
    """The users now connected to each gateway, from `show global-protect-gateway statistics` as text."""
    if "Total Current Users" not in text:
        return None
    return {
        name: int(users)
        for name, users in re.findall(
            r"GlobalProtect Gateway:\s*(\S+?):?\s*\n\s*Current Users:\s*(\d+)", text
        )
    }


def ipsec_from_text(text: str) -> int | None:
    """The IPSec tunnels configured, from `show vpn flow` as text."""
    match = re.search(r"total IPSec tunnel configured:\s*(\d+)", text)
    return int(match.group(1)) if match else None


def tunnel_usage(
    users: dict[str, int] | None,
    gateways: dict[str, tuple[bool, bool]],
    ipsec: int | None,
    where: str,
) -> tuple[dict[str, int], dict[str, Evidence]]:
    """The tunnel rows: every IPSec tunnel configured plus the GlobalProtect users that have a tunnel (one each),
    and, of those, the ones on SSL tunnels. Users of a gateway without tunnel mode have none.
    """
    if users is None and ipsec is None:
        return {}, {}
    ssl = encrypted = 0
    parts = []
    for name, count in (users or {}).items():
        tunnel, ipsec_encap = gateways.get(name, (True, False))
        if not tunnel:
            parts.append(
                f"{name}: {count:,} users, tunnel mode is off so they have no tunnel"
            )
        elif ipsec_encap:
            encrypted += count
            parts.append(f"{name}: {count:,} users on IPSec tunnels")
        else:
            ssl += count
            parts.append(
                f"{name}: {count:,} users on SSL tunnels"
                + (
                    ""
                    if name in gateways
                    else " (gateway settings not found in the configuration: counted as using tunnels)"
                )
            )
    shown = f"{ipsec:,}" if ipsec is not None else "an unknown number of"
    detail = f"{shown} IPSec tunnels configured; " + (
        "; ".join(parts) or "no GlobalProtect users connected"
    )
    counts, evidence = {}, {}
    if users is not None:
        counts["gp_ssl_tunnels"] = ssl
        evidence["gp_ssl_tunnels"] = Evidence(
            f"{where}: show global-protect-gateway statistics, and tunnel-mode of the gateways in the configuration",
            "GlobalProtect users connected to gateways that use tunnels over SSL, one tunnel per user.",
            "; ".join(parts) or "no GlobalProtect users connected",
        )
    counts["gp_tunnels"] = (ipsec or 0) + ssl + encrypted
    evidence["gp_tunnels"] = Evidence(
        f"{where}: show vpn flow, show global-protect-gateway statistics and the gateways in the configuration",
        "Every IPSec tunnel configured plus the GlobalProtect users that have a tunnel (SSL or IPSec), one each.",
        detail,
    )
    return counts, evidence


def _read_config(data: bytes) -> ET.Element:
    try:
        return ET.fromstring(data)
    except ET.ParseError as e:
        raise CollectError(f"The configuration could not be read: {e}") from e


# ----------------------------------------------------------------------------------------------------------------
# From a tech support file
# ----------------------------------------------------------------------------------------------------------------


def _member(tar: tarfile.TarFile, name: str) -> bytes | None:
    try:
        info = tar.getmember(name)
    except KeyError:
        return None
    if not info.isfile() or info.size > MAX_MEMBER:
        return None
    handle = tar.extractfile(info)
    return handle.read() if handle else None


def _commands_file(tar: tarfile.TarFile) -> bytes | None:
    for info in tar.getmembers():
        if (
            re.fullmatch(r"\./tmp/cli/techsupport_[^/]+\.txt", info.name)
            and info.isfile()
            and info.size < MAX_MEMBER
        ):
            return tar.extractfile(info).read()
    return None


def network_tables(
    text: str,
) -> tuple[dict[str, int], dict[str, tuple[int, str]], dict[str, Evidence]]:
    """The ARP and MAC tables and the routing table: how many entries each holds and the limit the firewall itself
    prints with them (show arp all, show mac all, show routing summary). Rows the file lacks are left out.
    """
    counts: dict[str, int] = {}
    limits: dict[str, tuple[int, str]] = {}
    evidence: dict[str, Evidence] = {}

    def add(key, command, block, count_pattern, limit_pattern, how):
        found = re.search(count_pattern, block)
        if not found:
            return
        counts[key] = int(found.group(1))
        evidence[key] = Evidence(
            f"{command} (tech support file)",
            how,
            quote(block, count_pattern.split("(")[0]),
        )
        said = re.search(limit_pattern, block)
        if said:
            limits[key] = (int(said.group(1)), f"{command}: {said.group(0).strip()}")

    arp = section(text, "show arp all")
    add("arp_entries", "show arp all", arp, r"total ARP entries in table\s*:\s*(\d+)",
        r"maximum of entries supported\s*:\s*(\d+)", "The entries of the ARP table of the whole firewall.")  # fmt: skip
    mac = section(text, "show mac all")
    add("mac_entries", "show mac all", mac, r"total MAC entries in table\s*:\s*(\d+)",
        r"maximum of entries supported\s*:\s*(\d+)", "The entries of the MAC table of the whole firewall.")  # fmt: skip
    routing = section(text, "show routing summary")
    for key, family in (("ipv4_routes", "IPv4"), ("ipv6_routes", "IPv6")):
        found = re.search(
            rf"All {family} Routes \(total\):\s*(\d+)\s*\(limit\s*(\d+)\)", routing
        )
        if found:
            counts[key] = int(found.group(1))
            limits[key] = (
                int(found.group(2)),
                f"show routing summary: {found.group(0).strip()}",
            )
            evidence[key] = Evidence(
                "show routing summary (tech support file)",
                f"Every {family} route of every virtual router, as the firewall counts them against its limit.",
                found.group(0).strip(),
            )
    return counts, limits, evidence


def _platform_limits(tar: tarfile.TarFile) -> dict[str, int]:
    """The limits the firewall itself enforces: the <limits> of platform.xml. Empty when the file has none."""
    for info in tar.getmembers():
        if (
            re.fullmatch(r"\./opt/pancfg/mgmt/devices/[^/]+/platform\.xml", info.name)
            and info.isfile()
            and info.size < MAX_MEMBER
        ):
            try:
                root = ET.fromstring(tar.extractfile(info).read())
            except ET.ParseError:
                return {}
            return {
                item.tag: int(item.text.strip())
                for item in root.findall("./limits/*")
                if item.text and item.text.strip().isdigit()
            }
    return {}


def file_time(path: pathlib.Path) -> datetime.datetime | None:
    """When a TSF was made, from its name (…_<unix time>.tgz) when it carries that."""
    match = re.search(r"_(\d{9,11})\.tgz$", path.name)
    return datetime.datetime.fromtimestamp(int(match.group(1))) if match else None


def collect_tsf(path: pathlib.Path | str) -> DeviceSnapshot:
    """A snapshot from a tech support file. Reads only the two files it needs out of the archive, nothing is unpacked."""
    path = pathlib.Path(path)
    try:
        with tarfile.open(path, "r:gz") as tar:
            commands = _commands_file(tar)
            merged = _member(tar, MERGED_CONFIG)
            running = _member(tar, RUNNING_CONFIG)
            timeline, timeline_source, dp_loads = dp_monitor_timeline(tar)
            mp_timeline = mp_monitor_timeline(tar)
            platform = _platform_limits(tar)
    except (OSError, tarfile.TarError, EOFError) as e:
        raise CollectError(
            f"{path.name} is not a readable tech support file: {e}"
        ) from e
    if commands is None and running is None and merged is None:
        raise CollectError(
            f"{path.name} does not look like a tech support file: it holds neither command output nor a configuration."
        )

    snapshot = DeviceSnapshot(source="tsf", file=path.name, taken_at=file_time(path))
    snapshot.platform_limits = platform
    snapshot.timeline, snapshot.timeline_source = timeline, timeline_source
    snapshot.dp_timeline = dp_loads
    snapshot.mp_timeline = mp_timeline
    snapshot.mp_now = mp_timeline[-1] if mp_timeline else None
    configuration = merged if merged is not None else running
    root = _read_config(configuration) if configuration is not None else None
    if commands:  # an empty file is as good as none
        text = commands.decode("utf-8", errors="replace")
        info = key_values(section(text, "show system info"))
        snapshot.host = info.get("ip-address", "")
        snapshot.hostname, snapshot.serial = info.get("hostname"), info.get("serial")
        snapshot.model, snapshot.family = info.get("model"), info.get("family")
        snapshot.sw_version, snapshot.uptime = info.get("sw-version"), info.get(
            "uptime"
        )
        snapshot.panorama = is_panorama_device(
            info.get("model"), info.get("family"), info.get("system-mode")
        )
        snapshot.vm_tier = info.get("vm-cap-tier")
        table_counts, table_limits, table_evidence = network_tables(text)
        snapshot.counts.update(table_counts)
        snapshot.reported_limits.update(table_limits)
        snapshot.evidence.update(table_evidence)
        snapshot.vm_mode = info.get("vm-mode")
        snapshot.vm_vcpus = number(info.get("vm-cpu-count"))
        # when the file was made is the time the tool exported it, from its name: a firewall whose clock is wrong (no
        # NTP) would date it wrongly. A file with no such time in its name is dated by the firewall's clock.
        snapshot.taken_at = snapshot.taken_at or parse_system_time(info.get("time"))
        session_block = section(text, "show session info")
        session = parse_session_info(session_block)
        snapshot.session_maximum = session["maximum"]
        snapshot.counts["connections_per_second"] = session["cps"]
        snapshot.counts["max_sessions"] = session["active"]
        snapshot.sessions_since_boot = session["created"]
        snapshot.uptime_s = uptime_seconds(snapshot.uptime)
        snapshot.evidence["connections_per_second"] = Evidence(
            "show session info (tech support file)",
            "The connection establish rate at the moment the file was made.",
            quote(session_block, r"New connection establish rate:"),
        )
        snapshot.evidence["max_sessions"] = Evidence(
            "show session info (tech support file)",
            "The sessions allocated at the moment the file was made; the maximum is what the firewall says it supports.",
            quote(session_block, r"Number of allocated sessions:")
            + "; "
            + quote(session_block, r"Number of sessions supported:"),
        )
        if (
            session["kbps"] is not None
        ):  # compared with the throughput limits, which are in Mbps
            snapshot.counts["app_id_throughput"] = snapshot.counts[
                "threat_prevention_throughput"
            ] = (session["kbps"] / 1000)
            snapshot.evidence["threat_prevention_throughput"] = Evidence(
                "show session info (tech support file)",
                "The throughput at the moment the file was made, in kbps, divided by 1,000 for Mbps.",
                quote(session_block, r"Throughput:"),
            )
        usage, usage_evidence = tunnel_usage(
            gp_users_from_text(section(text, "show global-protect-gateway statistics")),
            gp_gateway_settings(root) if root is not None else {},
            ipsec_from_text(section(text, "show vpn flow")),
            "tech support file",
        )
        snapshot.counts.update(usage)
        snapshot.evidence.update(usage_evidence)
        mapping_block = section(text, "show user ip-user-mapping all option count")
        mappings = re.search(r"Total[^:\n]*:\s*(\d+)", mapping_block)
        snapshot.counts["ip_user_mappings"] = int(mappings.group(1)) if mappings else 0
        mp_line = quote(
            section(text, "show user ip-user-mapping-mp all option count"),
            r"Total[^:\n]*:",
        )
        snapshot.evidence["ip_user_mappings"] = Evidence(
            "show user ip-user-mapping all option count (tech support file)",
            "The number of IP-to-user mappings the firewall holds.",
            quote(mapping_block, r"Total[^:\n]*:")
            or "the command printed nothing, which it does when there are no mappings"
            + (
                f"; its management-plane form (ip-user-mapping-mp) says: {mp_line}"
                if mp_line
                else ""
            ),
        )
        monitor = section(text, "show running resource-monitor")
        snapshot.session_history = session_history_from_text(monitor)
        snapshot.memory_history = {
            name: found
            for name in DP_MEMORY
            if (found := session_history_from_text(monitor, name))
        }
        snapshot.buffer_history = snapshot.memory_history.get("packet buffer", {})
        snapshot.cpu_history, snapshot.dp_cpu_now = cpu_from_text(monitor)
        peak = session_peak(monitor)
        if peak is not None:
            snapshot.peaks["max_sessions"] = peak
    else:
        snapshot.notes.append(
            "The file has no command output, so sessions and throughput are not known."
        )

    if root is not None and not snapshot.panorama and commands is None:
        snapshot.panorama = is_panorama_config(
            root
        )  # no command output to say so: a Panorama's configuration does
    if root is not None:
        where = (
            "merged-running-config.xml (tech support file)"
            if merged is not None
            else "running-config.xml (tech support file)"
        )
        counts, evidence = survey_configuration(root, where)
        snapshot.counts.update(counts)
        snapshot.evidence.update(evidence)
        own = _read_config(running) if running is not None else root
        if is_panorama_managed(own):
            snapshot.notes.append(
                "This firewall is managed by Panorama: rules and objects are counted from the merged configuration, "
                "which includes what Panorama pushed."
            )
    else:
        snapshot.notes.append(
            "The file has no configuration, so rules and objects are not counted."
        )
    return snapshot


def is_panorama_device(model, family, system_mode) -> bool:
    """Whether `show system info` describes a Panorama: an M-Series appliance, a virtual Panorama, or one in a mode of its own."""
    model = str(model or "")
    return (
        model.startswith("M-")
        or model.lower().startswith("panorama")
        or str(family or "").lower() == "m"
        or str(system_mode or "").lower()
        in ("panorama", "management-only", "log-collector")
    )


def is_panorama_config(config: ET.Element) -> bool:
    """Whether a configuration is a Panorama's: it holds a `panorama` section next to the devices, which a firewall's does not."""
    return (
        config.find("panorama") is not None
        or config.find("devices/entry/device-group") is not None
    )


def is_panorama_managed(config: ET.Element) -> bool:
    """Whether the firewall has a Panorama server set (its address is under deviceconfig/system/panorama/...)."""
    return any((e.text or "").strip() for e in config.iter("panorama-server"))
