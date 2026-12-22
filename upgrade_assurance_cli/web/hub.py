"""Everything known about a device in one place, and the same view for many devices at once.

Each action of this tool leaves a file behind: tech support files, device states and configurations in the backup
folder, snapshots in the snapshot folder, readiness, post-upgrade and capacity results in the results folder, capacity
reports in the reports folder. This module finds those files again, by device, and turns them into

* a **device page**: what was done on the device, how recently, what it found, and a link to every file;
* a **fleet view**: one row per device with the same stages, so a whole set of firewalls can be read at a glance;
* **maintenance windows**: named, saved subsets of devices, so a change window that covers only some firewalls
  has its own view.

A device goes through the same stages every time it is upgraded:

1. **Backup**: a device state, configuration or tech support file exists and is recent;
2. **Readiness**: the readiness checks ran recently and nothing blocks the upgrade;
3. **Snapshot**: a snapshot of the running state was taken, to compare with after the upgrade;
4. **Post-upgrade check**: after the upgrade, the device was compared with the snapshot and nothing was lost.

How recent "recent" is can be chosen (24 hours by default), because the upgrade can be days after the checks.
"""

import datetime
import json
import os
import pathlib
import re
import tempfile
import time
from typing import Any

from upgrade_assurance_cli.cli import filenames, readiness, snapshots

# What the stages are called, in order.
STAGES = [
    ("backup", "Backup"),
    ("readiness", "Readiness"),
    ("snapshot", "Snapshot"),
    ("post_upgrade", "Post-upgrade check"),
]
WINDOWS_FILE = "maintenance-windows.json"
NAME = re.compile(r"^[A-Za-z0-9._-]+$")


class Kind:
    def __init__(self, key: str, label: str, prefix: str, extensions: tuple[str, ...]):
        self.key, self.label, self.prefix, self.extensions = (
            key,
            label,
            prefix,
            extensions,
        )


# Every kind of file the tool leaves behind, and what its name starts with.
KINDS = {
    k.key: k
    for k in (
        Kind("tech_support", "Tech support file", "tech-support", (".tgz",)),
        Kind("device_state", "Device state", "device-state", (".tgz",)),
        Kind("configuration", "Configuration", "configuration", (".xml",)),
        Kind("snapshot", "Snapshot", "snapshot", (".json",)),
        Kind("readiness", "Readiness result", "readiness", (".json",)),
        Kind("post_upgrade", "Post-upgrade result", "post-upgrade", (".json",)),
        Kind("capacity", "Capacity result", "capacity", (".json",)),
    )
}
BACKUP_KINDS = ("tech_support", "device_state", "configuration")


class Library:
    """The files the tool has left behind, found by device."""

    def __init__(
        self,
        backup_path: pathlib.Path,
        snapshot_path: pathlib.Path,
        store_path: pathlib.Path,
        report_path: pathlib.Path,
    ):
        self.backup_path = pathlib.Path(backup_path)
        self.snapshot_path = pathlib.Path(snapshot_path)
        self.store_path = pathlib.Path(store_path)
        self.report_path = pathlib.Path(report_path)

    def folder(self, kind: str) -> pathlib.Path:
        if kind in ("tech_support",):
            return self.backup_path / "tech-support-files"
        if kind == "device_state":
            return self.backup_path / "device-states"
        if kind == "configuration":
            return self.backup_path / "configurations"
        if kind == "snapshot":
            return self.snapshot_path
        return self.store_path

    def scan(self, kind: str) -> list[dict]:
        """Every file of one kind, newest first. A file whose name does not follow the tool's naming is ignored."""
        spec = KINDS[kind]
        folder = self.folder(kind)
        found = []
        if not folder.is_dir():
            return found
        for path in folder.iterdir():
            parsed = parse_name(path.name, spec)
            if parsed is None or not path.is_file():
                continue
            host, serial, stamp = parsed
            found.append(
                {
                    "kind": kind,
                    "label": spec.label,
                    "name": path.name,
                    "host": host,
                    "serial": serial,
                    "timestamp": stamp,
                    "size": path.stat().st_size,
                    "url": f"/api/file/{kind}/{path.name}",
                }
            )
        return sorted(found, key=lambda f: f["timestamp"], reverse=True)

    def everything(self) -> dict[str, list[dict]]:
        return {kind: self.scan(kind) for kind in KINDS}

    def path_of(self, kind: str, name: str) -> pathlib.Path | None:
        """The file of that kind and name, only when it really is one of the tool's own files."""
        if kind not in KINDS or not NAME.match(name or ""):
            return None
        folder = self.folder(kind)
        path = folder / name
        if parse_name(name, KINDS[kind]) is None or not path.is_file():
            return None
        return path if path.resolve().parent == folder.resolve() else None


def parse_name(name: str, spec: Kind) -> tuple[str, str | None, int] | None:
    """A file name into (device address, serial, time), when it is the name of a file of that kind: standard or old form."""
    parsed = filenames.parse(name)
    if (
        parsed is None
        or parsed.type != spec.prefix
        or parsed.extension not in spec.extensions
    ):
        return None
    return parsed.address, parsed.serial, parsed.epoch


def _matches(item: dict, host: str, serial: str | None) -> bool:
    return item["host"] == host.replace(":", "-") or bool(
        serial and item["serial"] == serial
    )


def _iso(stamp: int | None) -> str | None:
    return (
        datetime.datetime.fromtimestamp(stamp).isoformat(timespec="minutes")
        if stamp
        else None
    )


def _read_json(path: pathlib.Path | None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path else None
    except (OSError, ValueError):
        return None


def _count(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def _ago(hours: float) -> str:
    if hours < 1:
        return "less than an hour ago"
    if hours < 48:
        return f"{hours:.0f} hours ago"
    return f"{hours / 24:.0f} days ago"


# ----------------------------------------------------------------------------------------------------------------
# One device
# ----------------------------------------------------------------------------------------------------------------


def readiness_detail(library: Library, latest: dict | None) -> dict | None:
    """The latest readiness result of a device, check by check, with the priority of each."""
    data = _read_json(library.path_of("readiness", latest["name"])) if latest else None
    if not isinstance(data, dict):
        return None
    summary = readiness.summarize(data)
    checks = []
    for name, result in data.items():
        spec = readiness.BY_NAME.get(name, {})
        checks.append(
            {
                "name": name,
                "label": spec.get("label", name.replace("_", " ")),
                "category": spec.get("category", "Other"),
                "priority": readiness.priority_of(name),
                "status": readiness.presented(name, result),
                "reason": result.get("reason", ""),
                "remediation": readiness.remediation_for(
                    name, readiness.presented(name, result)
                ),
            }
        )
    order = {c["name"]: i for i, c in enumerate(readiness.CATALOG)}
    problem = (readiness.FAIL, readiness.ERROR, readiness.WARNING)
    # problems first, the most important first; then everything else in the catalog's order
    checks.sort(
        key=lambda c: (
            0 if c["status"] in problem else 1,
            c["priority"] if c["status"] in problem else 0,
            order.get(c["name"], 999),
        )
    )
    return {"summary": summary, "checks": checks}


def post_upgrade_detail(
    library: Library, latest: dict | None, files: dict | None = None, cap: int = 200
) -> dict | None:
    """The comparison of a post-upgrade check, item by item, with the numbers before and after. `files` are the
    device's saved files: the snapshot taken for the check and the baseline before it hold the numbers.
    """
    data = (
        _read_json(library.path_of("post_upgrade", latest["name"])) if latest else None
    )
    if not isinstance(data, dict):
        return None
    before = after = {}
    if files and latest:
        taken = files.get("snapshot", [])  # newest first
        right = next((f for f in taken if f["timestamp"] == latest["timestamp"]), None)
        left = next((f for f in taken if f["timestamp"] < latest["timestamp"]), None)
        before = _read_json(library.path_of("snapshot", left["name"])) if left else {}
        after = _read_json(library.path_of("snapshot", right["name"])) if right else {}
        before, after = (before or {}), (after or {})

    def yes(value) -> bool:
        return value is True or str(value).lower() == "true"

    def held(snapshot: dict, name: str):
        value = snapshot.get(name)
        return value.get("snapshot") if isinstance(value, dict) else None

    failed, items = [], []
    for check, value in data.items():
        spec = snapshots.BY_NAME.get(check, {})
        item = {"name": check, "label": spec.get("label", check.replace("_", " "))}
        if not isinstance(value, dict):  # nothing could be compared for it
            item.update(passed=False, no_data=True)
            failed.append(check)
            items.append(item)
            continue
        missing = (value.get("missing") or {}).get("missing_keys") or []
        added = (value.get("added") or {}).get("added_keys") or []
        changed = (value.get("changed") or {}).get("changed_raw") or {}
        count = value.get("count_change_percentage") or {}
        passed = yes(value.get("passed"))
        if not passed:
            failed.append(check)
        changes = snapshots.flatten_changes(changed, limit=cap)
        item.update(
            passed=passed,
            missing_count=len(missing), added_count=len(added),
            changed_count=len({r["entry"] for r in changes}) if changes else len(changed),
            missing=[str(k) for k in missing][:cap], added=[str(k) for k in added][:cap],
            changes=changes,
            count_change=count.get("change_percentage"), threshold=count.get("change_threshold"),
        )  # fmt: skip
        item.update(
            snapshots.describe(check, held(before, check), held(after, check), cap)
        )
        items.append(item)
    return {"passed": len(data) - len(failed), "failed": failed, "items": items}


def slim_post(post: dict | None) -> dict | None:
    """A post-upgrade comparison without the long lists: the counts per item, for a view of many devices. The values
    are fetched from the device's own page when they are wanted."""
    if not post:
        return None
    keep = ("name", "label", "passed", "no_data", "before_count", "after_count", "missing_count", "added_count",
            "changed_count", "count_change", "threshold", "states")  # fmt: skip
    items = []
    for item in post["items"]:
        slim = {k: item[k] for k in keep if k in item}
        slim["has_values"] = bool(
            item.get("changes")
            or item.get("missing")
            or item.get("added")
            or item.get("stats")
            or item.get("states")
        )
        items.append(slim)
    return {"passed": post["passed"], "failed": post["failed"], "items": items}


def stage_states(
    files: dict[str, list[dict]],
    readiness_info: dict | None,
    post_info: dict | None,
    max_age_hours: float,
    now: float | None = None,
) -> list[dict]:
    """Where a device stands in each stage: ok, warning (done, with findings to weigh), stale (done, but too long ago),
    attention, pending or missing."""
    now = now or time.time()

    def age(item: dict | None) -> float | None:
        return (now - item["timestamp"]) / 3600 if item else None

    def fresh(item: dict | None) -> bool:
        return item is not None and age(item) <= max_age_hours

    stages = []

    backups = [f for kind in BACKUP_KINDS for f in files.get(kind, [])[:1]]
    newest = max(backups, key=lambda f: f["timestamp"], default=None)
    kinds_fresh = [f["label"].lower() for f in backups if fresh(f)]
    stages.append(
        _stage(
            "backup",
            "ok" if kinds_fresh else "stale" if newest else "missing",
            newest,
            (
                ", ".join(kinds_fresh)
                if kinds_fresh
                else (
                    f"Newest is a {newest['label'].lower()}, {_ago(age(newest))}"
                    if newest
                    else "Nothing saved yet"
                )
            ),
            age(newest),
        )
    )

    latest = (files.get("readiness") or [None])[0]
    if latest is None:
        state, detail = "missing", "Never run"
    else:
        summary = (readiness_info or {}).get("summary") or {}
        verdict = summary.get("verdict")
        blockers, warnings = summary.get("blockers") or 0, summary.get("warnings") or 0
        if verdict == "not_ready":
            state = "attention"
            detail = (
                "Blocked: "
                + _count(blockers, "blocker")
                + (", " + _count(warnings, "warning") if warnings else "")
            )
        elif verdict == "review":
            state, detail = "warning", _count(warnings, "warning")
        elif fresh(latest):
            notes = summary.get("advisories") or 0
            state, detail = "ok", "Ready" + (
                f", {notes} advisory note" + ("s" if notes != 1 else "")
                if notes
                else ""
            )
        else:
            state, detail = "stale", f"Ready, but {_ago(age(latest))}"
    stages.append(_stage("readiness", state, latest, detail, age(latest)))

    baseline = (files.get("snapshot") or [None])[0]
    stages.append(
        _stage(
            "snapshot",
            "ok" if fresh(baseline) else "stale" if baseline else "missing",
            baseline,
            "Taken " + _ago(age(baseline)) if baseline else "Not taken yet",
            age(baseline),
        )
    )

    after = (files.get("post_upgrade") or [None])[0]
    if (
        after is not None
        and baseline is not None
        and after["timestamp"] >= baseline["timestamp"]
    ):
        failed = (post_info or {}).get("failed") or []
        stages.append(
            _stage(
                "post_upgrade",
                "attention" if failed else "ok",
                after,
                (
                    f"{_count(len(failed), 'difference')} from the snapshot"
                    if failed
                    else "Matches the snapshot"
                ),
                age(after),
            )
        )
    else:
        stages.append(
            _stage(
                "post_upgrade",
                "pending" if baseline is not None else "missing",
                None,
                (
                    "Run it after the upgrade"
                    if baseline is not None
                    else "Needs a snapshot first"
                ),
                None,
            )
        )
    return stages


def _stage(
    key: str, state: str, item: dict | None, detail: str, age_hours: float | None
) -> dict:
    return {
        "id": key,
        "label": dict(STAGES)[key],
        "state": state,
        "detail": detail,
        "when": _iso(item["timestamp"]) if item else None,
        "age_hours": round(age_hours, 1) if age_hours is not None else None,
    }


NEXT_STEP = {
    "backup": ("export", "Save a backup (a device state or a configuration)"),
    "readiness": ("readiness", "Run the readiness checks"),
    "snapshot": ("snapshot", "Take a snapshot"),
}


def next_step(stages: list[dict]) -> dict:
    """The first thing still to do before the upgrade, or what comes after it."""
    for stage in stages[:3]:
        if stage["state"] != "ok":
            action, text = NEXT_STEP[stage["id"]]
            if stage["state"] == "warning":
                continue  # warnings are for the team to weigh: they do not hold the upgrade back
            if stage["id"] == "readiness" and stage["state"] == "attention":
                text = "Fix what the readiness checks found, then run them again"
            return {"action": action, "text": text, "stage": stage["id"]}
    post = stages[3]
    if post["state"] == "attention":
        return {
            "action": "post_upgrade",
            "text": "Look at what differs from the snapshot",
            "stage": "post_upgrade",
        }
    if post["state"] == "ok":
        return {
            "action": None,
            "text": "Upgrade checked: the device matches its snapshot",
            "stage": "post_upgrade",
        }
    return {
        "action": None,
        "text": "Ready to upgrade. Run the post-upgrade check afterwards",
        "stage": "post_upgrade",
    }


def ready_to_upgrade(stages: list[dict]) -> bool:
    return all(s["state"] in ("ok", "warning") for s in stages[:3])


def device_files(
    everything: dict[str, list[dict]], host: str, serial: str | None
) -> dict[str, list[dict]]:
    return {
        kind: [f for f in items if _matches(f, host, serial)]
        for kind, items in everything.items()
    }


def capacity_detail(library: Library, latest: dict | None) -> dict | None:
    data = _read_json(library.path_of("capacity", latest["name"])) if latest else None
    if not isinstance(data, dict):
        return None
    report = data.get("report")
    device = data.get("device") or {}
    findings = [
        {
            key: f.get(key)
            for key in (
                "key",
                "label",
                "category",
                "current",
                "limit",
                "percent",
                "basis_percent",
                "status",
                "notes",
            )
        }
        for f in data.get("findings") or []
    ]
    return {
        "verdict": data.get("verdict"),
        "counts": data.get("counts"),
        "basis": data.get("basis"),
        "thresholds": data.get("thresholds"),
        "notes": data.get("notes") or [],
        "taken_at": device.get("taken_at"),
        "source": device.get("source"),
        "model": device.get("model"),
        "sw_version": device.get("sw_version"),
        "findings": findings,
        "utilization": data.get("utilization") or [],
        "report": (
            f"/api/reports/{report}"
            if isinstance(report, str) and NAME.match(report)
            else None
        ),
    }


CAP_RANK = {"over": 4, "critical": 3, "warning": 2, "ok": 1, "unknown": 0}


def capacity_brief(library: Library, item: dict | None) -> dict | None:
    """What a capacity result says in a line: the verdict, the worst state of each category, and where its report is."""
    detail = capacity_detail(library, item)
    if detail is None:
        return None
    worst: dict[str, str] = {}
    for f in detail["findings"]:
        status = f.get("status") or "unknown"
        if CAP_RANK.get(status, 0) >= CAP_RANK.get(
            worst.get(f["category"], "unknown"), 0
        ):
            worst[f["category"]] = status
    return {
        "verdict": detail["verdict"],
        "counts": detail["counts"],
        "categories": worst,
        "report": detail["report"],
        "when": _iso(item["timestamp"]) if item else None,
        "basis": detail["basis"],
    }


# ----------------------------------------------------------------------------------------------------------------
# Maintenance windows: saved subsets of devices
# ----------------------------------------------------------------------------------------------------------------


def windows_path(inventory_path) -> pathlib.Path | None:
    return (
        pathlib.Path(inventory_path).with_name(WINDOWS_FILE) if inventory_path else None
    )


def load_windows(path: pathlib.Path | None) -> dict[str, dict]:
    if not path or not pathlib.Path(path).exists():
        return {}
    try:
        data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_windows(path: pathlib.Path, windows: dict):
    descriptor, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as fh:
            json.dump(windows, fh, indent=2, sort_keys=True)
        os.replace(temp, path)
    except Exception:
        if os.path.exists(temp):
            os.unlink(temp)
        raise


WINDOW_STATUSES = ("active", "complete", "disabled")


def window_status(window: dict | None) -> str:
    """A window is active until it is marked complete or disabled."""
    status = (window or {}).get("status")
    return status if status in WINDOW_STATUSES else "active"


def set_window_status(path: pathlib.Path, name: str, status: str) -> bool:
    windows = load_windows(path)
    if name not in windows or status not in WINDOW_STATUSES:
        return False
    windows[name]["status"] = status
    windows[name]["status_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    _write_windows(path, windows)
    return True


def save_window(
    path: pathlib.Path,
    name: str,
    devices: list[str],
    note: str = "",
    when: str = "",
    target_version: str = "",
    snapshot: dict | None = None,
):
    windows = load_windows(path)
    previous = windows.get(name) or {}
    now = datetime.datetime.now().isoformat(timespec="seconds")
    windows[name] = {
        "devices": list(dict.fromkeys(devices)),
        "note": note,
        "when": when,
        "target_version": target_version,
        "created": previous.get("created") or now,
        "started": previous.get("started") or previous.get("created") or now,
        "marks": previous.get("marks") or {},
    }
    for key in ("status", "status_at"):  # editing a window does not reopen it
        if previous.get(key):
            windows[name][key] = previous[key]
    kept = snapshot if snapshot is not None else previous.get("snapshot")
    if (
        kept
    ):  # how this window's snapshots are compared, so every firewall of it is judged the same way
        windows[name]["snapshot"] = kept
    _write_windows(path, windows)


def delete_window(path: pathlib.Path, name: str) -> bool:
    windows = load_windows(path)
    if windows.pop(name, None) is None:
        return False
    _write_windows(path, windows)
    return True


def rename_window(path: pathlib.Path, name: str, new_name: str) -> bool:
    """Gives a window another name. Everything it holds (devices, marks, status, snapshot settings) moves with it."""
    windows = load_windows(path)
    if name not in windows or new_name in windows:
        return False
    windows[new_name] = windows.pop(name)
    _write_windows(path, windows)
    return True


def restart_window(path: pathlib.Path, name: str) -> bool:
    """Starts the upgrade path of a window again from now: earlier work no longer counts, and the marks are cleared."""
    windows = load_windows(path)
    if name not in windows:
        return False
    windows[name]["started"] = datetime.datetime.now().isoformat(timespec="seconds")
    windows[name]["marks"] = {}
    _write_windows(path, windows)
    return True


def mark_steps(
    path: pathlib.Path,
    name: str,
    step: str,
    devices: list[str],
    mark: str | None,
    note: str = "",
) -> bool:
    """Marks a step of the path as skipped or done by hand for some devices of a window, or clears the mark."""
    windows = load_windows(path)
    window = windows.get(name)
    if window is None:
        return False
    marks = window.setdefault("marks", {})
    entry = marks.setdefault(step, {})
    for host in devices:
        if mark:
            entry[host] = {
                "mark": mark,
                "at": datetime.datetime.now().isoformat(timespec="seconds"),
            }
            if note:
                entry[host]["note"] = note
        else:
            entry.pop(host, None)
    if not entry:
        marks.pop(step, None)
    _write_windows(path, windows)
    return True


RESTARTS_FILE = "device-restarts.json"


def restarts_path(inventory_path) -> pathlib.Path | None:
    return (
        pathlib.Path(inventory_path).with_name(RESTARTS_FILE)
        if inventory_path
        else None
    )


def load_restarts(path: pathlib.Path | None) -> dict[str, float]:
    """When each device outside a window was last started over: earlier work does not count for it."""
    if not path or not pathlib.Path(path).exists():
        return {}
    try:
        data = json.loads(pathlib.Path(path).read_text())
    except (OSError, ValueError):
        return {}
    return {k: float(v) for k, v in data.items()} if isinstance(data, dict) else {}


def restart_device(path: pathlib.Path, host: str) -> None:
    """Starts the workflow of a device that is in no window again from now."""
    restarts = load_restarts(path)
    restarts[host] = time.time()
    pathlib.Path(path).write_text(json.dumps(restarts, indent=2))


def restart_devices(path: pathlib.Path, hosts: list[str]) -> None:
    """Starts the workflow of several devices again from now (when the window they were in is closed)."""
    restarts = load_restarts(path)
    stamp = time.time()
    for host in hosts:
        restarts[host] = stamp
    pathlib.Path(path).write_text(json.dumps(restarts, indent=2))


def clear_marks(path: pathlib.Path | None, hosts: list[str]) -> int:
    """Forgets what was skipped, accepted or confirmed by hand for these devices in every ACTIVE window: their
    workflow starts again there too. Windows that are complete or disabled are left as they are.
    """
    if not path:
        return 0
    windows = load_windows(path)
    cleared = 0
    for window in windows.values():
        if window_status(window) != "active":
            continue
        marks = window.get("marks") or {}
        for step in list(marks):
            for host in hosts:
                if marks[step].pop(host, None) is not None:
                    cleared += 1
            if not marks[step]:
                marks.pop(step)
    if cleared:
        _write_windows(path, windows)
    return cleared


def since_for(
    window: dict | None, host: str, restarts: dict[str, float], max_age_hours: float
) -> float:
    """From when the work counts for a device. In an active window it counts from when the window started, or from
    the device's own restart if that is later, so the device page and the window always agree. A window that is
    complete or disabled is untouched by restarts. Outside a window it is the freshness limit, or the restart.
    """
    started = window_since(window)
    if window is not None and window_status(window) != "active":
        return started or 0.0
    restarted = restarts.get(host) or 0.0
    if started is not None:
        return max(started, restarted)
    return max(time.time() - max_age_hours * 3600, restarted)


def governing_window(
    windows: dict[str, dict], host: str, prefer: str | None = None
) -> str | None:
    """The window whose workflow a device's pages follow: the one asked for, if the device is in it and it is active;
    otherwise the active window that started last. One rule for every page, so the device page, the list of devices
    and the window page always show the same steps."""
    active = {
        name: window
        for name, window in windows.items()
        if host in (window.get("devices") or []) and window_status(window) == "active"
    }
    if prefer in active:
        return prefer
    if not active:
        return None
    return max(active, key=lambda name: (window_since(active[name]) or 0.0, name))


def clear_restart(path: pathlib.Path | None, host: str) -> None:
    restarts = load_restarts(path)
    if path and restarts.pop(host, None) is not None:
        pathlib.Path(path).write_text(json.dumps(restarts, indent=2))


def window_since(window: dict | None) -> float | None:
    """When the upgrade path of a window started: work done before that does not count for it."""
    text = (window or {}).get("started") or (window or {}).get("created")
    try:
        return datetime.datetime.fromisoformat(text).timestamp() if text else None
    except ValueError:
        return None


# ----------------------------------------------------------------------------------------------------------------
# The upgrade path: the steps of an upgrade, in order, for one device
# ----------------------------------------------------------------------------------------------------------------

BOTH = ("firewall", "panorama")
# Each step: what it is called, one line on what it is for, the action that does it, the saved file that proves it,
# and what kind of device it applies to. `upgrade` is done by hand, outside this tool.
PATH = [
    {
        "id": "tsf",
        "label": "Tech support file",
        "short": "Save a full diagnostic file of the device.",
        "action": "tsf",
        "files": "tech_support",
        "kinds": BOTH,
    },
    {
        "id": "device_state",
        "label": "Device state",
        "short": "Save the complete backup you would restore from.",
        "action": "device_state",
        "files": "device_state",
        "kinds": ("firewall",),
    },
    {
        "id": "configuration",
        "label": "XML configuration",
        "short": "Save the running configuration as XML.",
        "action": "configuration",
        "files": "configuration",
        "kinds": BOTH,
    },
    {
        "id": "capacity",
        "label": "Capacity analysis",
        "short": "Compare what the device uses with what its model supports.",
        "action": "capacity",
        "files": "capacity",
        "kinds": BOTH,
    },
    {
        "id": "readiness",
        "label": "Readiness checks",
        "short": "Make sure nothing stands in the way of the upgrade.",
        "action": "readiness",
        "files": "readiness",
        "kinds": BOTH,
    },
    {
        "id": "snapshot",
        "label": "Snapshot",
        "short": "Record routes, ARP, sessions and licenses before the upgrade.",
        "action": "snapshot",
        "files": "snapshot",
        "kinds": BOTH,
    },
    {
        "id": "upgrade",
        "label": "Upgrade",
        "short": "Upgrade the device, then confirm it here.",
        "action": None,
        "files": None,
        "kinds": BOTH,
    },
    {
        "id": "compare",
        "label": "Post-upgrade comparison",
        "short": "Snapshot again and compare with the one before.",
        "action": "post_upgrade",
        "files": "post_upgrade",
        "kinds": BOTH,
    },
]
DONE_STATES = ("done", "warning", "skipped", "accepted", "na")
# what a step does for a Panorama, where it differs from a firewall
PANORAMA_SHORT = {
    "capacity": "Record the management plane's CPU and memory over the last 3 days.",
    "snapshot": "Record the managed firewalls, their sync, the log collectors, HA and licenses before the upgrade.",
}


def short_for(spec: dict, kind: str) -> str:
    return (
        PANORAMA_SHORT.get(spec["id"], spec["short"])
        if kind == "panorama"
        else spec["short"]
    )


ACCEPTABLE = (
    "readiness",
    "compare",
)  # the steps whose findings an administrator can accept


def _stamp_of(text: str | None) -> float:
    try:
        return datetime.datetime.fromisoformat(text).timestamp() if text else 0.0
    except ValueError:
        return 0.0


def _same_version(running: str | None, target: str | None) -> bool:
    return bool(
        running and target and running.strip().lower() == target.strip().lower()
    )


def path_states(
    files: dict[str, list[dict]],
    readiness_info: dict | None,
    post_info: dict | None,
    kind: str,
    since: float,
    marks: dict | None = None,
    sw_version: str | None = None,
    target_version: str | None = None,
    host: str = "",
) -> list[dict]:
    """The state of each step of the upgrade path for one device. A step counts as done only when its file was saved
    after `since` (when the window's path started), or the step was skipped or confirmed by hand.
    """
    marks = marks or {}

    def newest(file_kind: str | None, not_before: float) -> dict | None:
        for item in files.get(file_kind or "", []):  # newest first
            if item["timestamp"] >= not_before:
                return item
        return None

    steps = []
    snapshot = newest("snapshot", since)
    for spec in PATH:
        entry = (marks.get(spec["id"]) or {}).get(host) or {}
        mark = entry.get("mark")
        item = newest(spec["files"], since)
        state, detail, when = (
            "todo",
            "Not done yet",
            _iso(item["timestamp"]) if item else None,
        )
        if kind not in spec["kinds"]:
            state, detail, when = "na", "Not for a Panorama", None
        elif mark == "skipped":
            state, detail, when = "skipped", "Skipped", entry.get("at")
        elif (
            mark == "accepted"
            and spec["id"] in ACCEPTABLE
            and item is not None
            and _stamp_of(entry.get("at")) >= item["timestamp"]
        ):
            # accepted by an administrator for the result that was there; a newer run has to be looked at again
            note = entry.get("note")
            state, detail, when = (
                "accepted",
                "Accepted" + (f": {note}" if note else ""),
                entry.get("at"),
            )
        elif spec["id"] == "upgrade":
            if mark == "done":
                state, detail, when = "done", "Confirmed", entry.get("at")
            elif _same_version(sw_version, target_version):
                state, detail = "done", f"Running {sw_version}"
            else:
                detail = "Waiting for you to upgrade" + (
                    f" to {target_version}" if target_version else ""
                )
        elif spec["id"] == "readiness" and item is not None:
            summary = (readiness_info or {}).get("summary") or {}
            blockers, warnings = (
                summary.get("blockers") or 0,
                summary.get("warnings") or 0,
            )
            if summary.get("verdict") == "not_ready":
                state, detail = "attention", "Blocked: " + _count(
                    blockers, "blocker"
                ) + (", " + _count(warnings, "warning") if warnings else "")
            elif summary.get("verdict") == "review":
                state, detail = "warning", _count(warnings, "warning")
            else:
                state, detail = "done", "Ready"
        elif spec["id"] == "compare":
            after = newest(
                "post_upgrade", max(since, snapshot["timestamp"] if snapshot else since)
            )
            when = _iso(after["timestamp"]) if after else None
            if after is not None:
                failed = (post_info or {}).get("failed") or []
                state, detail = (
                    (
                        "attention",
                        f"{_count(len(failed), 'difference')} from the snapshot",
                    )
                    if failed
                    else ("done", "Matches the snapshot")
                )
        elif item is not None:
            state, detail = "done", "Done"
        steps.append(
            {
                "id": spec["id"],
                "label": spec["label"],
                "short": short_for(spec, kind),
                "action": spec["action"],
                "manual": spec["action"] is None,
                "state": state,
                "detail": detail,
                "when": when,
                "note": entry.get("note") if state == "accepted" else None,
                "current": False,
            }
        )
    for step in steps:
        if step["state"] in ("todo", "attention"):
            step["current"] = True
            break
    return steps


def path_ready(steps: list[dict]) -> bool:
    """Everything before the upgrade is done, skipped or not applicable."""
    return all(
        s["state"] in DONE_STATES
        for s in steps
        if s["id"] not in ("upgrade", "compare")
    )
