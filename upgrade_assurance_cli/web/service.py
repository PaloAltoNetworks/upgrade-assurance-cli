"""What the web page can do: the same features as the command line and the menu, as plain functions.

Everything here takes and returns JSON-friendly data and knows nothing about HTTP. Inputs come from a browser, so every
value is validated, and no password is ever returned: logins are described as "set" or "asked", never shown.
"""

import datetime
import io
import json
import os
import pathlib
import re
import time
import zipfile
from typing import Any

from upgrade_assurance_cli import __version__
from upgrade_assurance_cli.web.updates import UpdateCheck
from upgrade_assurance_cli.cli import actions as real_actions
from upgrade_assurance_cli.cli.actions import snapshot_files_for_device
from upgrade_assurance_cli.cli.discovery import (
    DiscoveredFirewall,
    add_firewalls_to_inventory,
    fetch_firewalls,
    fill_details,
    find_existing,
    known_hosts,
)
from upgrade_assurance_cli.cli.exporter import (
    BACKUP_SUBFOLDERS,
    TECH_SUPPORT_TIMEOUT,
    BackupTypeEnum,
)
from upgrade_assurance_cli.cli.inventory import (
    CredentialPrompter,
    Inventory,
    InventoryError,
    KeyedPrompter,
    expand_targets,
    load_inventory,
    missing_logins,
    resolve_devices,
)
from upgrade_assurance_cli.cli.facts import (
    HA_ROLE_LABELS,
    HA_ROLES,
    find_pairs,
    ha_role,
    ha_summary,
    facts_path,
    load_facts,
    save_facts,
)
from upgrade_assurance_cli.cli import capacity_analyze, capacity_pdf
from upgrade_assurance_cli.cli import limits as limits_module
from upgrade_assurance_cli.cli import snapshots
from upgrade_assurance_cli.cli import readiness, readiness_report
from upgrade_assurance_cli.cli import inventory_import
from upgrade_assurance_cli.cli import commands as commands_module
from upgrade_assurance_cli.cli.inventory_edit import edit_inventory
from upgrade_assurance_cli.cli.inventory_report import inventory_problems
from upgrade_assurance_cli.cli import filenames
from upgrade_assurance_cli.cli.report import details_from_filename
from upgrade_assurance_cli.cli.report import generate_reports_from_store
from upgrade_assurance_cli.cli.results import friendly_error
from upgrade_assurance_cli.cli.utils import load_config
from upgrade_assurance_cli.web import hub
from upgrade_assurance_cli.web.jobs import Busy, Job, JobManager


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


# What can be run. The second value is the export type for the three export actions.
ACTIONS: dict[str, tuple[str, BackupTypeEnum | None]] = {
    "tsf": ("Export tech support files", BackupTypeEnum.tech_support_file),
    "device_state": ("Export device states", BackupTypeEnum.device_state),
    "configuration": ("Export running configurations", BackupTypeEnum.configuration),
    "readiness": ("Pre-upgrade readiness checks", None),
    "snapshot": ("Snapshot (pre-upgrade baseline)", None),
    "post_upgrade": ("Post-upgrade check", None),
    "capacity": ("Capacity report", None),
    "connectivity": ("Connectivity and login check", None),
    "commands": ("Run commands", None),
    "window_steps": ("Upgrade workflow, steps 1 to 6", None),
}
# The steps of the upgrade workflow that run on their own, in order (the upgrade itself and the comparison do not)
AUTOMATIC_STEPS = 6
# A step a device still needs: not run yet, or run with findings to look at again
STILL_NEEDED = ("todo", "attention")

HOST_PATTERN = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._:\-]{0,252}$"
)  # addresses and FQDNs (with ':' for IPv6); no paths
ENV_NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,100}$")
EXISTING_POLICIES = ("update", "also_add", "skip")


# ----------------------------------------------------------------------------------------------------------------
# Input validation
# ----------------------------------------------------------------------------------------------------------------


def _text(value: Any, field: str, max_len: int = 300, required: bool = True) -> str:
    if value is None or value == "":
        if required:
            raise ApiError(f"{field} is required")
        return ""
    if (
        not isinstance(value, str)
        or len(value) > max_len
        or any(ord(c) < 32 for c in value)
    ):
        raise ApiError(f"{field} is not valid")
    return value


def _host(value: Any, field: str = "address") -> str:
    host = _text(value, field, 253)
    if not HOST_PATTERN.match(host):
        raise ApiError(f"'{host}' is not a valid address or hostname")
    return host


def _changes_of(result) -> list[dict]:
    """What was replaced or filled in, device by device: [{host, changes: [{field, before, now}]}]."""
    return [
        {
            "host": host,
            "changes": [{"field": f, "before": b, "now": n} for f, b, n in changes],
        }
        for host, changes in result.changes.items()
        if changes
    ]


def _targets(value: Any, inventory: Inventory | None) -> list[str]:
    """Batch names from the inventory, or addresses. Never file paths, so a browser can't make the tool read files."""
    if not isinstance(value, list) or not value or len(value) > 5000:
        raise ApiError("Choose at least one device or batch")
    batches = {b.name for b in inventory.all_batches()} if inventory else set()
    targets = []
    for item in value:
        target = _text(item, "target", 300)
        if target not in batches and not HOST_PATTERN.match(target):
            raise ApiError(
                f"'{target}' is not a batch in the inventory or a valid address"
            )
        targets.append(target)
    return list(dict.fromkeys(targets))


def _int(value: Any, field: str, low: int, high: int, default: int) -> int:
    if value is None or value == "":
        return default
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, str))
        or not str(value).strip().isdigit()
    ):
        raise ApiError(f"{field} must be a whole number")
    number = int(value)
    if not low <= number <= high:
        raise ApiError(f"{field} must be between {low} and {high}")
    return number


def _only(value: Any) -> set[str] | None:
    """Optionally restricts a run to some of the addresses in the chosen batches."""
    if value is None:
        return None
    if not isinstance(value, list) or not value or len(value) > 5000:
        raise ApiError("Choose at least one device")
    return {_host(item) for item in value}


def _ha_filter(value: Any) -> set[str] | None:
    """The HA groups a run is limited to, if it is limited at all."""
    if value is None or value == []:
        return None
    if not isinstance(value, list) or any(v not in HA_ROLES for v in value):
        raise ApiError("Unknown HA group")
    return set(value)


def _facts_view(
    facts: dict, host: str, pairs: dict | None = None, names: dict | None = None
) -> dict:
    """What is known about a device from its last check, as the page shows it."""
    entry = facts.get(host) or {}
    peer = (pairs or {}).get(host)
    if peer:
        peer = {
            **peer,
            "name": (names or {}).get(peer["host"]) if peer["host"] else None,
        }
    return {
        "peer": peer,
        "role": ha_role(entry),
        "ha": entry.get("ha"),
        "checked_at": entry.get("checked_at"),
        "sw_version": entry.get("sw_version"),
        "uptime": entry.get("uptime"),
    }


def _login_detail(entry) -> dict:
    """What an entry's own login looks like, without the password: the username and where the password comes from."""
    if entry.password_env:
        password = f"environment variable {entry.password_env}"
    else:
        password = "stored in the file" if entry.password else None
    return {
        "user": entry.user,
        "password": password,
        "password_env": entry.password_env,
    }


def _login_state(user: str | None, password: str | None) -> str:
    if user and password:
        return "set"
    return "partial" if (user or password) else "asked"


# ----------------------------------------------------------------------------------------------------------------
# The service
# ----------------------------------------------------------------------------------------------------------------


class Service:
    def __init__(
        self,
        inventory_path: pathlib.Path | None = None,
        backup_path: pathlib.Path = pathlib.Path("backups"),
        store_path: pathlib.Path = pathlib.Path("store"),
        snapshot_path: pathlib.Path = pathlib.Path("snapshots"),
        actions: Any = real_actions,
        report_path: pathlib.Path = pathlib.Path("reports"),
        fetch=fetch_firewalls,
        demo: bool = False,
        check_updates: bool = False,
    ):
        self.inventory_path = pathlib.Path(inventory_path) if inventory_path else None
        self.backup_path = pathlib.Path(backup_path)
        self.store_path = pathlib.Path(store_path)
        self.snapshot_path = pathlib.Path(snapshot_path)
        self.report_path = pathlib.Path(report_path)
        self.actions = actions
        self.fetch = fetch
        self.demo = demo
        self.updates = UpdateCheck(__version__, enabled=check_updates and not demo)
        self.jobs = JobManager()

    @property
    def facts_path(self) -> pathlib.Path | None:
        return facts_path(self.inventory_path)

    def _limit(
        self,
        targets: list[str],
        inventory: Inventory | None,
        ha: set[str] | None,
        only: set[str] | None,
    ) -> tuple[set[str] | None, int]:
        """The devices a run is limited to once the HA filter is applied, and how many it left out."""
        if ha is None:
            return only, 0
        facts = load_facts(self.facts_path)
        hosts = {
            host
            for target in targets
            for host, _ in expand_targets([target], inventory, announce=False)
            if host and (only is None or host in only)
        }
        allowed = {h for h in hosts if ha_role(facts.get(h)) in ha}
        return allowed, len(hosts) - len(allowed)

    # ---- inventory ----------------------------------------------------------------------------------------

    def _load(self) -> tuple[Inventory | None, str | None]:
        if not self.inventory_path or not self.inventory_path.exists():
            return None, None
        try:
            return load_inventory(self.inventory_path), None
        except InventoryError as e:
            return None, str(e)

    def _require_inventory(self) -> Inventory:
        inventory, error = self._load()
        if error:
            raise ApiError(error)
        if inventory is None:
            raise ApiError(
                "There is no inventory yet. Open one, or discover firewalls from a Panorama to create it."
            )
        return inventory

    def state(self) -> dict:
        inventory, error = self._load()
        known = known_hosts(inventory)
        running = self.jobs.running
        return {
            "version": __version__,
            "update": self.updates.status(),
            "demo": self.demo,
            "inventory": {
                "path": str(self.inventory_path) if self.inventory_path else None,
                "exists": bool(self.inventory_path and self.inventory_path.exists()),
                "error": error,
                "batches": len(inventory.all_batches()) if inventory else 0,
                "panoramas": len(inventory.panorama_entries()) if inventory else 0,
                "devices": len(known),
                "named": sum(1 for name in known.values() if name),
                # Panoramas and firewalls, each with the batches that hold them
                "panorama_batches": len(inventory.panorama_batches) if inventory else 0,
                "firewall_batches": len(inventory.batches) if inventory else 0,
                "firewalls": (
                    len([h for h in known if not inventory.is_panorama(h)])
                    if inventory
                    else 0
                ),
            },
            "folders": {
                "backups": str(self.backup_path),
                "store": str(self.store_path),
                "snapshots": str(self.snapshot_path),
            },
            "env_login": bool(
                os.environ.get("UA_USERNAME") or os.environ.get("UA_PASSWORD")
            ),
            "job": (
                {
                    "id": running.id,
                    "title": running.title,
                    "action": running.action,
                    "window": (running.info or {}).get("window"),
                }
                if running
                else None
            ),
            "recent_jobs": [
                {"id": j.id, "title": j.title, "status": j.status, "started": j.started}
                for j in self.jobs.recent()[:8]
            ],
        }

    def open_inventory(self, payload: dict) -> dict:
        raw = _text(payload.get("path"), "path", 1000)
        path = pathlib.Path(raw).expanduser()
        if path.is_dir():
            raise ApiError(f"{path} is a folder, not a file")
        if not path.exists():
            if not payload.get("create"):
                raise ApiError(f"{path} does not exist", 404)
            if not path.parent.is_dir():
                raise ApiError(f"The folder {path.parent} does not exist")
        else:
            try:
                load_inventory(path)
            except InventoryError as e:
                raise ApiError(str(e))
        self.inventory_path = path
        return self.state()

    def inventory_view(self) -> dict:
        inventory, error = self._load()
        view: dict = {
            "path": str(self.inventory_path) if self.inventory_path else None,
            "exists": bool(self.inventory_path and self.inventory_path.exists()),
            "error": error,
            "panoramas": [],
            "firewalls": [],
            "batches": [],
            "devices": [],
            "problems": [],
            "panorama_sources": [],
            "ha_roles": [{"id": r, "label": HA_ROLE_LABELS[r]} for r in HA_ROLES],
        }
        if inventory is None:
            return view

        facts = load_facts(self.facts_path)
        host_names = inventory.host_names()
        pairs = find_pairs(facts, inventory.host_serials())

        def card(entry, section: str) -> dict:
            creds = entry.credentials()
            return {
                "facts": _facts_view(facts, entry.host, pairs, host_names),
                "section": section,
                "own": _login_detail(entry),
                "host": entry.host,
                "name": entry.name,
                "serial": entry.serial,
                "model": entry.model,
                "login": _login_state(creds.user, creds.password),
            }

        view["panoramas"] = [card(e, "panoramas") for e in inventory.panoramas]
        view["firewalls"] = [card(e, "firewalls") for e in inventory.firewalls]
        # every Panorama that can be read from: the flat list and the batches of Panoramas
        view["panorama_sources"] = [
            card(e, "panoramas") for e in inventory.panorama_entries()
        ]

        groups: dict[str, list[str]] = {}
        for batch in inventory.all_batches():
            batch_creds = batch.credentials()
            resolved = dict(expand_targets([batch.name], inventory, announce=False))
            devices = []
            for entry in batch.host_entries():
                own = entry.credentials()
                final = resolved.get(entry.host)
                if own.user or own.password:
                    source = "own"
                elif batch_creds.user or batch_creds.password:
                    source = "batch"
                elif final and (final.user and final.password):
                    source = "standalone"
                else:
                    source = "none"
                devices.append(
                    {
                        "facts": _facts_view(facts, entry.host, pairs, host_names),
                        "own": _login_detail(entry),
                        "host": entry.host,
                        "name": entry.name,
                        "serial": entry.serial,
                        "model": entry.model,
                        "login": _login_state(
                            final.user if final else None,
                            final.password if final else None,
                        ),
                        "source": source,
                    }
                )
                groups.setdefault(entry.host, []).append(batch.name)
            view["batches"].append(
                {
                    "name": batch.name,
                    "type": (
                        "panoramas"
                        if batch in inventory.panorama_batches
                        else "firewalls"
                    ),
                    "login": _login_state(batch_creds.user, batch_creds.password),
                    "own": _login_detail(batch),
                    "devices": devices,
                }
            )

        names = inventory.host_names()
        for entry in inventory.panoramas:
            groups.setdefault(entry.host, []).append("Panorama")
        for entry in inventory.firewalls:
            groups.setdefault(entry.host, []).append("firewalls")
        view["devices"] = [
            {
                "host": host,
                "name": names.get(host),
                "groups": list(dict.fromkeys(g)),
                "facts": _facts_view(facts, host, pairs, names),
            }
            for host, g in groups.items()
        ]
        view["ha_roles"] = [{"id": r, "label": HA_ROLE_LABELS[r]} for r in HA_ROLES]
        view["problems"] = inventory_problems(inventory, self.inventory_path)
        return view

    # ---- choosing devices and logins ----------------------------------------------------------------------

    def prepare(self, payload: dict) -> dict:
        """What would run, and which devices still need a login. Nothing is connected to."""
        inventory, error = self._load()
        if error:
            raise ApiError(error)
        targets = _targets(payload.get("targets"), inventory)
        env_user, env_password = os.environ.get("UA_USERNAME"), os.environ.get(
            "UA_PASSWORD"
        )
        only, excluded = self._limit(
            targets,
            inventory,
            _ha_filter(payload.get("ha")),
            _only(payload.get("only")),
        )
        needs = missing_logins(targets, inventory, env_user, env_password, only)
        names = inventory.host_names() if inventory else {}
        facts = load_facts(self.facts_path)

        devices, seen = [], set()
        for target in targets:
            group = (
                target
                if inventory and inventory.get_batch(target)
                else "typed addresses"
            )
            for host, creds in expand_targets([target], inventory, announce=False):
                if host in seen or (only is not None and host not in only):
                    continue
                seen.add(host)
                have_user = creds.user is not None or env_user is not None
                have_password = creds.password is not None or env_password is not None
                devices.append(
                    {
                        "host": host,
                        "name": names.get(host),
                        "group": group,
                        "ha": ha_role(facts.get(host)),
                        "login": _login_state(
                            "x" if have_user else None, "x" if have_password else None
                        ),
                        # which of the two the page must still ask for
                        "missing": [
                            f
                            for f, have in (
                                ("username", have_user),
                                ("password", have_password),
                            )
                            if not have
                        ],
                    }
                )

        result = {
            "devices": devices,
            "needs": needs,
            "total": len(devices),
            "excluded_by_ha": excluded,
            "env_login": env_user is not None or env_password is not None,
        }
        if payload.get("action") == "post_upgrade":
            resolved = [_Stub(d["host"], d["name"]) for d in devices]
            baselines = self.actions.find_baselines(
                resolved, self.snapshot_path, self.store_path
            )
            result["without_baseline"] = [
                h for h, path in baselines.items() if path is None
            ]
        return result

    def _fallback(
        self,
        logins: dict | None,
        targets: list[str],
        inventory: Inventory | None,
        only: set[str] | None = None,
    ):
        """Builds the object that supplies logins the inventory lacks, from what the page sent."""
        env_user, env_password = os.environ.get("UA_USERNAME"), os.environ.get(
            "UA_PASSWORD"
        )
        needs = missing_logins(targets, inventory, env_user, env_password, only)
        if not needs:
            return CredentialPrompter(env_user, env_password, lambda *a, **k: "")

        logins = logins if isinstance(logins, dict) else {}
        mode = logins.get("mode", "all")
        group_of = {host: group for group, hosts in needs.items() for host in hosts}

        def reader(source: Any, what: str):
            def read(text: str, hide_input: bool = False) -> str:
                value = source.get(text) if isinstance(source, dict) else None
                if not isinstance(value, str) or not value:
                    raise ApiError(f"Enter the {text} for {what}")
                if len(value) > 500 or "\n" in value:
                    raise ApiError(f"The {text} for {what} is not valid")
                return value

            return read

        if mode == "all":
            return CredentialPrompter(
                env_user, env_password, reader(logins, "the devices without a login")
            )
        if mode == "batch":
            per = logins.get("batches") or {}
            return KeyedPrompter(
                lambda host: group_of.get(host, host),
                lambda key: CredentialPrompter(
                    env_user, env_password, reader(per.get(key), f"'{key}'")
                ),
            )
        if mode == "each":
            per = logins.get("devices") or {}
            return KeyedPrompter(
                lambda host: host,
                lambda key: CredentialPrompter(
                    env_user, env_password, reader(per.get(key), key)
                ),
            )
        raise ApiError("Unknown way of providing logins")

    # ---- jobs ---------------------------------------------------------------------------------------------

    def start_job(self, payload: dict) -> Job:
        action = payload.get("action")
        if action not in ACTIONS:
            raise ApiError("Unknown action")
        title, export_type = ACTIONS[action]
        inventory, error = self._load()
        if error:
            raise ApiError(error)
        steps_window = None
        if action == "window_steps":
            steps_window = _text(payload.get("window"), "window", 60)
            members = self._window(steps_window).get("devices") or []
            wanted = payload.get("targets") or members
            if not isinstance(wanted, list) or not set(wanted) <= set(members):
                raise ApiError("Only devices of this maintenance window can be run")
            payload = {**payload, "targets": list(dict.fromkeys(wanted))}
        capacity = (
            self._capacity_run(payload)
            if action in ("capacity", "window_steps")
            else None
        )
        snapshot_run = (
            self._snapshot_run(payload)
            if action in ("snapshot", "post_upgrade", "window_steps")
            else None
        )
        has_files = bool(capacity and capacity["files"])
        targets = (
            []
            if has_files and not payload.get("targets")
            else _targets(payload.get("targets"), inventory)
        )
        options = (
            payload.get("options") if isinstance(payload.get("options"), dict) else {}
        )
        timeout_minutes = _int(
            options.get("timeout_minutes"),
            "Minutes per firewall",
            1,
            240,
            TECH_SUPPORT_TIMEOUT // 60,
        )
        folder = options.get("folder")
        folder_path = (
            pathlib.Path(_text(folder, "folder", 1000)).expanduser()
            if folder
            else self.backup_path
        )

        readiness_run = (
            self._readiness_run(payload)
            if action in ("readiness", "window_steps")
            else None
        )
        if action == "commands":
            try:
                readiness_run = commands_module.check_all(payload.get("commands"))
            except commands_module.CommandError as e:
                raise ApiError(str(e))

        if self.jobs.running:
            raise ApiError("Another job is still running. Wait for it to finish.", 409)

        only, _ = self._limit(
            targets,
            inventory,
            _ha_filter(payload.get("ha")),
            _only(payload.get("only")),
        )
        if only is not None and not only:
            raise ApiError(
                "No device matches the HA filter. Check connectivity first, so each device's HA state is known."
            )
        devices = (
            resolve_devices(
                targets,
                inventory,
                self._fallback(payload.get("logins"), targets, inventory, only),
                only,
            )
            if targets
            else []
        )
        if not devices and not has_files:
            raise ApiError("No devices selected")
        if action == "device_state" and inventory:
            panoramas = [
                d.hostname for d in devices if inventory.is_panorama(d.hostname)
            ]
            if panoramas:
                raise ApiError(
                    "Device states are for firewalls. Take Panorama ("
                    + ", ".join(panoramas)
                    + ") out of the selection."
                )

        def work(job: Job):
            if steps_window is not None:
                return self._run_window_steps(
                    job, steps_window, devices, timeout_minutes, inventory, readiness_run, capacity, snapshot_run,
                )  # fmt: skip
            self._run(
                job,
                action,
                export_type,
                devices,
                timeout_minutes,
                folder_path,
                inventory,
                readiness_run,
                capacity,
                snapshot_run,
            )

        try:
            count = len(devices) + (len(capacity["files"]) if capacity else 0)
            job = self.jobs.start(action, f"{title} ({count} devices)", work)
        except Busy as e:
            raise ApiError(str(e), 409)
        job._payload = payload  # so the devices that failed can be run again
        job.info = {
            "timeout_minutes": timeout_minutes,
            "window": steps_window,
            # what to put back in the form to change something and run it again: never the logins
            "request": {
                "action": action,
                **{
                    k: payload[k]
                    for k in (
                        "targets",
                        "options",
                        "ha",
                        "readiness",
                        "snapshot",
                        "commands",
                        "window",
                    )
                    if k in payload
                },
            },
        }
        return job

    def cancel_job(self, payload: dict) -> dict:
        """Asks a running job to stop: all of it, or only the devices named. Each stops at its next step."""
        job = self.get_job(_text(payload.get("job"), "job", 50))
        if job.status != "running":
            raise ApiError("It has already finished.", 409)
        hosts = payload.get("hosts")
        if hosts is None:
            job.cancel.cancel_all()
            return {"stopping": "all"}
        known = set(job.devices)
        if not isinstance(hosts, list) or not hosts or not set(hosts) <= known:
            raise ApiError("Those devices are not part of this job")
        job.cancel.cancel(*hosts)
        return {"stopping": hosts}

    def retry_job(self, payload: dict) -> dict:
        """Starts the same job again for the devices that failed (all of them, or the `hosts` asked for)."""
        job = self.get_job(_text(payload.get("job"), "job", 50))
        if job.status == "running":
            raise ApiError("Wait for it to finish first.", 409)
        failed = [
            d["host"]
            for d in job.snapshot()["devices"]
            if d["status"]
            in ("failed", "cancelled")  # one that was stopped did not finish either
        ]
        hosts = payload.get("hosts")
        if hosts is not None:
            if not isinstance(hosts, list) or not set(hosts) <= set(failed):
                raise ApiError(
                    "Only devices that failed or were stopped can be tried again"
                )
            failed = [h for h in failed if h in hosts]
        if not failed:
            raise ApiError(
                "Nothing failed or was stopped, so there is nothing to try again."
            )
        if job._payload is None:
            raise ApiError("This job cannot be repeated.")
        again = {**job._payload, "targets": failed}
        again.pop("only", None)
        again.pop("ha", None)  # the devices are named, so no HA filter applies
        options = (
            payload.get("options") if isinstance(payload.get("options"), dict) else {}
        )
        if (
            "timeout_minutes" in options
        ):  # e.g. more time for a tech support file that took too long
            again["options"] = {
                **(again.get("options") or {}),
                "timeout_minutes": options["timeout_minutes"],
            }
        again["logins"] = self._logins_by_device(job._payload, failed)
        return {"job": self.start_job(again).id}

    def _logins_by_device(self, original: dict, hosts: list[str]) -> Any:
        """The logins typed for the first run, in a form that still fits once the devices are named one by one."""
        logins = original.get("logins")
        if not isinstance(logins, dict) or logins.get("mode") != "batch":
            return logins  # nothing typed, one login for all, or one per device: all still fit
        inventory, _ = self._load()
        per = logins.get("batches") or {}
        needs = missing_logins(
            original.get("targets") or [],
            inventory,
            os.environ.get("UA_USERNAME"),
            os.environ.get("UA_PASSWORD"),
        )
        devices = {
            h: per.get(group)
            for group, members in needs.items()
            for h in members
            if h in hosts and per.get(group)
        }
        return {"mode": "each", "devices": devices}

    def _run(
        self,
        job,
        action,
        export_type,
        devices,
        timeout_minutes,
        folder,
        inventory,
        readiness_run=None,
        capacity=None,
        snapshot_run=None,
    ):
        a = self.actions
        snapshot_run = snapshot_run or {"items": None, "compare": None}
        if export_type is not None:
            a.run_backup(devices, export_type, folder, timeout_minutes * 60, 10)
        elif action == "readiness":
            plan, target_version = readiness_run
            a.run_readiness(
                devices,
                plan,
                self.store_path,
                target_version=target_version,
                backup_path=self.backup_path,
            )
        elif action == "snapshot":
            a.run_snapshot(
                devices,
                snapshots.snapshot_config(snapshot_run["items"]),
                self.snapshot_path,
            )
        elif action == "capacity":
            results = a.run_capacity(
                devices,
                self.store_path,
                files=capacity["files"],
                report_path=self.report_path,
                window=capacity["window"],
                stat=capacity["stat"],
                warning=capacity["warning"],
                critical=capacity["critical"],
                overrides_path=(
                    self.inventory_path.parent / limits_module.OVERRIDES_FILE
                    if self.inventory_path
                    else None
                ),
                on_report=lambda report: job.extra.update(report=report.name),
                backup_path=self.backup_path,
                tech_support_timeout=timeout_minutes * 60,
            )
            # a report for each device: the page lists them, one link each (a window runs this step in more than one go)
            job.extra.setdefault("reports", []).extend(
                {"host": r.hostname, "name": r.name, "report": r.details["report"]}
                for r in results or []
                if r.details and r.details.get("report")
            )
        elif action == "commands":
            a.run_commands(
                devices,
                readiness_run,  # the checked commands
                self.store_path,
                report_path=self.report_path,
                on_report=lambda report: job.extra.update(report=report.name),
            )
        elif action == "connectivity":
            results = a.run_connectivity_check(devices)
            known = known_hosts(inventory)
            # HA state and the like, as the devices themselves reported it: kept for filtering later runs
            save_facts(
                self.facts_path,
                {
                    r.hostname: r.details["facts"]
                    for r in results
                    if r.success
                    and r.details
                    and r.details.get("facts")
                    and r.hostname in known
                },
            )
            learned = {
                r.hostname: r.details
                for r in results
                if r.success and r.details and r.hostname in known
            }
            job.extra["learned_details"] = learned
            # what the devices say about themselves wins: a changed hostname, serial number or model is written to
            # the inventory, and the job shows what changed
            if learned and self.inventory_path:
                try:
                    job.extra["inventory_changes"] = _changes_of(
                        fill_details(self.inventory_path, learned)
                    )
                except InventoryError as e:
                    job.extra["inventory_changes_error"] = str(e)
        elif action == "post_upgrade":
            baselines = a.find_baselines(devices, self.snapshot_path, self.store_path)
            job.extra["without_baseline"] = [
                h for h, p in baselines.items() if p is None
            ]
            # Whatever the baselines hold is taken again and compared, the same items for every firewall of the run (and
            # for every Panorama): those that every baseline has. An item that was not recorded before cannot be
            # compared after.
            panoramas = {
                d.hostname
                for d in devices
                if inventory and inventory.is_panorama(d.hostname)
            }
            order = [i["name"] for i in snapshots.ALL_CATALOG]
            items: list[str] = []
            differ = False
            for is_panorama in (False, True):
                hosts = {
                    d.hostname
                    for d in devices
                    if (d.hostname in panoramas) == is_panorama
                }
                if not hosts:
                    continue
                held = [
                    h
                    for h in (
                        set(snapshots.items_in(p))
                        for host, p in baselines.items()
                        if p and host in hosts
                    )
                    if h
                ]
                if held:
                    shared = set.intersection(*held)
                    differ = differ or len({frozenset(h) for h in held}) > 1
                    group = [n for n in order if n in shared]
                else:  # nothing to compare with: the snapshot is still taken
                    group = list(
                        snapshots.PANORAMA_ITEM_NAMES
                        if is_panorama
                        else snapshots.DEFAULT_ITEMS
                    )
                items += [n for n in group if n not in items]
            if differ:
                job.extra["baselines_differ"] = True
            job.extra["items"] = items
            subinterfaces = any(
                snapshots.mtu_includes_subinterfaces(p) for p in baselines.values() if p
            )
            raw = [
                {
                    "name": n,
                    "params": (
                        {"include_subinterfaces": True}
                        if n == "mtu" and subinterfaces
                        else None
                    ),
                }
                for n in items
            ]
            results = a.run_snapshot(
                devices, snapshots.snapshot_config(raw), self.snapshot_path
            )
            comparisons = a.compare_with_baselines(
                results,
                baselines,
                snapshots.comparison_config(items, snapshot_run["compare"]),
                self.store_path,
            )
            job.extra["comparisons"] = [
                {
                    "host": c.hostname,
                    "label": c.label,
                    "baseline_taken": c.baseline_taken.isoformat(timespec="minutes"),
                    "passed": c.passed,
                    "failed": c.failed,
                    "verdict": c.verdict,
                }
                for c in comparisons
            ]

    def _step_states(self, name: str) -> dict[str, dict[str, str]]:
        """Where each device of a window stands: step id -> state, as the window page shows it."""
        return {
            row["host"]: {st["id"]: st["state"] for st in row["path"]}
            for row in self.window_view(name)["rows"]
        }

    def _run_window_steps(
        self, job, name, devices, timeout_minutes, inventory, readiness_run, capacity, snapshot_run
    ):  # fmt: skip
        """Steps 1 to 6 of a window's upgrade workflow, one after the other, each for the devices that still need it.
        A device whose step does not succeed goes no further: its later steps would build on it. Readiness findings
        do not hold a device back. The capacity step reads the tech support file the first step made, where there is
        one, instead of building another."""
        by_host = {d.hostname: d for d in devices}
        held: dict[str, dict] = {}  # host -> the step it stopped at, and why
        summary: list[dict] = []
        job.extra["workflow"] = {"steps": summary, "held": held}
        for number, step in enumerate(hub.PATH[:AUTOMATIC_STEPS], 1):
            if job.cancel.all_requested:
                break
            before = self._step_states(name)
            todo = [
                d
                for host, d in by_host.items()
                if host not in held
                and before.get(host, {}).get(step["id"]) in STILL_NEEDED
            ]
            entry = {
                "n": number,
                "id": step["id"],
                "label": step["label"],
                "ran": len(todo),
                "ok": 0,
                "failed": 0,
            }
            summary.append(entry)
            job.extra["step"] = {
                "n": number,
                "of": AUTOMATIC_STEPS,
                "label": step["label"],
            }
            job.emit(
                {"type": "step", "step": job.extra["step"]}
            )  # the page shows the step it is at
            if not todo:
                continue
            title, export_type = ACTIONS[step["action"]]
            step_capacity, step_devices = capacity, todo
            if step["action"] == "capacity":
                files, step_devices = self._fresh_tech_support(name, todo)
                step_capacity = {**capacity, "files": files}
            self._run(
                job, step["action"], export_type, step_devices, timeout_minutes, self.backup_path, inventory,
                readiness_run, step_capacity, snapshot_run,
            )  # fmt: skip
            after = self._step_states(name)
            for d in todo:
                seen = job.devices.get(
                    d.hostname
                )  # how it went in this step, when it ran under its own name
                failed = (
                    seen["status"] in ("failed", "cancelled")
                    if seen
                    else after.get(d.hostname, {}).get(step["id"]) in ("todo", None)
                )
                if failed:
                    held[d.hostname] = {
                        "step": step["label"],
                        "n": number,
                        "reason": (seen or {}).get("message")
                        or ("Stopped" if job.cancel.is_cancelled(d.hostname) else "The step did not finish"),
                    }  # fmt: skip
                    entry["failed"] += 1
                else:
                    entry["ok"] += 1
        job.extra.pop("step", None)
        job.emit({"type": "step", "step": None})

    def _fresh_tech_support(self, name: str, devices: list) -> tuple[list, list]:
        """For the capacity step: the newest tech support file of each device made since the workflow started, and
        the devices that have none and need one exported."""
        started = hub.window_since(self._window(name)) or 0.0
        newest: dict[str, pathlib.Path] = {}
        for f in self.capacity_info()["files"]:  # newest first
            taken = datetime.datetime.fromisoformat(f["taken"]).timestamp()
            if f["host"] and f["latest"] and taken >= started - 60:
                newest[f["host"]] = self.backup_path / f["name"]
        files = [newest[d.hostname] for d in devices if d.hostname in newest]
        return files, [d for d in devices if d.hostname not in newest]

    def get_job(self, job_id: str) -> Job:
        job = self.jobs.get(job_id)
        if job is None:
            raise ApiError("No such job", 404)
        return job

    # ---- discovering firewalls ----------------------------------------------------------------------------

    def discover_fetch(self, payload: dict) -> dict:
        inventory, error = self._load()
        if error:
            raise ApiError(error)
        hosts = payload.get("panoramas") or []
        if not isinstance(hosts, list) or len(hosts) > 50:
            raise ApiError("panoramas must be a list")
        logins = (
            payload.get("logins") if isinstance(payload.get("logins"), dict) else {}
        )
        env_user, env_password = os.environ.get("UA_USERNAME"), os.environ.get(
            "UA_PASSWORD"
        )

        sources: list[tuple[str, str | None, str | None]] = []
        in_inventory = (
            {p.host for p in inventory.panorama_entries()} if inventory else set()
        )
        for item in hosts:
            host = _host(item, "Panorama")
            if host not in in_inventory:
                raise ApiError(f"{host} is not a Panorama in the inventory")
            creds = inventory.lookup(host)
            typed = logins.get(host) if isinstance(logins.get(host), dict) else {}
            sources.append(
                (
                    host,
                    creds.user or typed.get("user") or env_user,
                    creds.password or typed.get("password") or env_password,
                )
            )
        other = payload.get("other")
        if isinstance(other, dict) and other.get("host"):
            host = _host(other.get("host"), "Panorama")
            sources.append(
                (
                    host,
                    other.get("user") or env_user,
                    other.get("password") or env_password,
                )
            )
        if not sources:
            raise ApiError("Choose at least one Panorama")

        panoramas = []
        for host, user, password in sources:
            entry: dict = {
                "host": host,
                "error": None,
                "needs_login": False,
                "firewalls": [],
            }
            if not user or not password:
                entry["needs_login"] = True
                panoramas.append(entry)
                continue
            try:
                found = self.fetch(host, user, password)
            except Exception as e:
                entry["error"] = friendly_error(e)
                panoramas.append(entry)
                continue
            for fw in found:
                matches = find_existing(inventory, fw)
                missing = sorted({m for e in matches for m in e.missing_for(fw)})
                entry["firewalls"].append(
                    {
                        "serial": fw.serial,
                        "ip": fw.ip,
                        "hostname": fw.hostname,
                        "model": fw.model,
                        "sw_version": fw.sw_version,
                        "connected": fw.connected,
                        "ha_state": fw.ha_state,
                        "existing": [
                            {
                                "where": e.where,
                                "host": e.host,
                                "matched_by": e.matched_by,
                                "batch": e.batch,
                            }
                            for e in matches
                        ],
                        "missing": missing,
                        "selectable": bool(fw.ip),
                        "preselect": bool(fw.ip)
                        and ((not matches and fw.connected) or bool(missing)),
                    }
                )
            panoramas.append(entry)
        return {"panoramas": panoramas}

    def discover_apply(self, payload: dict) -> dict:
        if not self.inventory_path:
            raise ApiError("Choose an inventory file first (Inventory page).")
        inventory, error = self._load()
        if error:
            raise ApiError(error)

        batch = _text(payload.get("batch"), "Batch name", 120).strip()
        if not batch:
            raise ApiError("Batch name is required")
        policy = payload.get("existing", "update")
        if policy not in EXISTING_POLICIES:
            raise ApiError("Unknown choice for the firewalls already in the inventory")
        panorama = _host(payload.get("panorama"), "Panorama")

        raw = payload.get("firewalls")
        if not isinstance(raw, list) or not raw or len(raw) > 5000:
            raise ApiError("Choose at least one firewall")
        firewalls = []
        for item in raw:
            if not isinstance(item, dict):
                raise ApiError("Invalid firewall")
            ip = _text(item.get("ip"), "address", 253, required=False)
            if ip and not HOST_PATTERN.match(ip):
                raise ApiError(f"'{ip}' is not a valid address")
            firewalls.append(
                DiscoveredFirewall(
                    serial=_text(item.get("serial"), "serial", 100, required=False),
                    ip=ip,
                    hostname=_text(
                        item.get("hostname"), "hostname", 253, required=False
                    ),
                    model=_text(item.get("model"), "model", 100, required=False),
                    sw_version=_text(
                        item.get("sw_version"), "version", 100, required=False
                    ),
                    connected=bool(item.get("connected", True)),
                    ha_state=_text(
                        item.get("ha_state"), "ha state", 50, required=False
                    ),
                    panorama=panorama,
                )
            )

        # Logins are always written on each firewall's own entry (never on the batch), so each can be changed or
        # removed on its own later.
        login = payload.get("login") if isinstance(payload.get("login"), dict) else {}
        mode = login.get("mode", "ask")
        addresses = [f.ip for f in firewalls if f.ip]
        device_logins: dict[str, tuple] = {}
        if mode == "same":
            entry = next(
                (
                    p
                    for p in (inventory.panorama_entries() if inventory else [])
                    if p.host == panorama
                ),
                None,
            )
            if not entry or not (entry.password or entry.password_env):
                raise ApiError(
                    "That Panorama's password is not stored in the inventory, so it can't be reused."
                )
            device_logins = {
                ip: (entry.user, entry.password, entry.password_env) for ip in addresses
            }
        elif mode == "enter":
            user = _text(login.get("user"), "Username", 200)
            password = _text(login.get("password"), "Password", 500)
            device_logins = {ip: (user, password, None) for ip in addresses}
        elif mode == "env":
            user = _text(login.get("user"), "Username", 200)
            env = _text(login.get("password_env"), "Environment variable", 100)
            if not ENV_NAME_PATTERN.match(env):
                raise ApiError("The environment variable name is not valid")
            device_logins = {ip: (user, None, env) for ip in addresses}
        elif mode == "each":
            given = login.get("devices")
            if not isinstance(given, dict):
                raise ApiError("Enter a login for each firewall")
            for ip, pair in given.items():
                if ip not in addresses or not isinstance(pair, dict):
                    raise ApiError(f"'{ip}' is not one of the selected firewalls")
                user_i = _text(pair.get("user"), "Username", 200, False)
                password_i = _text(pair.get("password"), "Password", 500, False)
                if bool(user_i) != bool(password_i):
                    raise ApiError(f"Enter both the username and the password for {ip}")
                if user_i:
                    device_logins[ip] = (user_i, password_i, None)
        elif mode != "ask":
            raise ApiError("Unknown way of setting the login")

        existed = bool(inventory and inventory.get_batch(batch))
        try:
            result = add_firewalls_to_inventory(
                self.inventory_path,
                firewalls,
                batch,
                existing=policy,
                device_logins=device_logins,
            )
        except InventoryError as e:
            raise ApiError(str(e))
        return {
            "batch": batch,
            "batch_existed": existed,
            "added": [f.label for f in result.added],
            "also_added": [f.label for f in result.also_added],
            "updated": [
                {"label": f.label, "where": result.where_updated.get(f.ip, [])}
                for f in result.updated
            ],
            "skipped": [
                {"label": f.label, "reason": reason} for f, reason in result.skipped
            ],
            "backup": str(result.backup) if result.backup else None,
        }

    def edit(self, payload: dict) -> dict:
        """One change to the inventory file: rename a batch, set or remove a login, edit or remove a device."""
        self._require_inventory()
        op = payload.get("op")
        if op not in (
            "rename_batch",
            "batch_login",
            "split_batch_login",
            "device_login",
            "device_details",
            "remove_device",
            "add_device",
            "remove_batch",
        ):
            raise ApiError("Unknown change")
        kwargs: dict = {}
        if payload.get("batch"):
            kwargs["batch"] = _text(payload["batch"], "batch", 200)
        if payload.get("section"):
            if payload["section"] not in ("panoramas", "firewalls"):
                raise ApiError("Unknown list")
            kwargs["section"] = payload["section"]
        if payload.get("host"):
            kwargs["host"] = _host(payload["host"])
        if op == "rename_batch":
            kwargs["new_name"] = _text(
                payload.get("new_name"), "batch name", 200
            ).strip()
        if op in ("batch_login", "device_login", "add_device"):
            kwargs["clear"] = payload.get("clear") is True
            kwargs["user"] = (
                _text(payload.get("user"), "username", 200, False).strip() or None
            )
            kwargs["password"] = (
                _text(payload.get("password"), "password", 500, False) or None
            )
            env = _text(
                payload.get("password_env"), "variable name", 101, False
            ).strip()
            if env and not ENV_NAME_PATTERN.match(env):
                raise ApiError(f"'{env}' is not a valid environment variable name")
            kwargs["password_env"] = env or None
        if op == "add_device":
            kwargs["create"] = payload.get("create") is True
            if payload.get("batch_type") not in (None, "firewalls", "panoramas"):
                raise ApiError("Unknown kind of batch")
            kwargs["batch_type"] = payload.get("batch_type") or "firewalls"
        if op in ("device_details", "add_device"):
            details = payload.get("details")
            if not isinstance(details, dict):
                details = {}
            kwargs["details"] = {
                key: _text(details.get(key), key, 200, False)
                for key in ("name", "serial", "model")
                if key in details
            }
            if details.get("host"):
                kwargs["details"]["host"] = _host(details["host"])
        try:
            message = edit_inventory(self.inventory_path, op, **kwargs)
        except InventoryError as e:
            raise ApiError(str(e))
        return {"message": message}

    # ---- importing devices from a CSV file ----------------------------------------------------------------------

    def import_template(self) -> bytes:
        return inventory_import.TEMPLATE.encode("utf-8")

    def _import_read(self, payload: dict):
        if not self.inventory_path:
            raise ApiError("Choose an inventory file first (Inventory page).")
        inventory, error = self._load()
        if error:
            raise ApiError(error)
        text = payload.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ApiError("The file is empty.")
        try:
            parsed = inventory_import.parse_csv(text)
        except InventoryError as e:
            raise ApiError(str(e))
        return inventory, parsed, inventory_import.analyze(parsed, inventory)

    def import_preview(self, payload: dict) -> dict:
        """What importing the file would do, row by row, without changing anything."""
        inventory, parsed, rows = self._import_read(payload)
        return {
            "rows": rows,
            **inventory_import.summarize(parsed, rows, inventory),
        }

    def import_apply(self, payload: dict) -> dict:
        inventory, parsed, rows = self._import_read(payload)
        raw = payload.get("choices")
        if not isinstance(raw, dict):
            raise ApiError("Choose where the devices go.")
        choices = {}
        for kind in (inventory_import.FIREWALL, inventory_import.PANORAMA):
            item = raw.get(kind) or {}
            if not isinstance(item, dict):
                raise ApiError("Invalid choice")
            choice = inventory_import.GroupChoice(
                destination=item.get("destination", "none"),
                batch=_text(item.get("batch"), "batch name", 120, False).strip(),
                logins=item.get("logins", "file"),
                user=_text(item.get("user"), "username", 200, False).strip(),
                password=_text(item.get("password"), "password", 500, False),
                password_env=_text(
                    item.get("password_env"), "variable name", 101, False
                ).strip(),
                existing=item.get("existing", "skip"),
            )
            if (
                choice.destination not in ("none", "new", "existing", "file")
                or choice.logins not in ("file", "none", "same")
                or choice.existing not in EXISTING_POLICIES
            ):
                raise ApiError("Invalid choice")
            choices[kind] = choice
        try:
            result = inventory_import.apply_import(
                self.inventory_path, parsed, rows, choices
            )
        except InventoryError as e:
            raise ApiError(str(e))

        def labels(items):
            return [r.host + (f" ({r.name})" if r.name else "") for r in items]

        return {
            "added": labels(result.added),
            "added_firewalls": sum(1 for r in result.added if r.kind == "firewall"),
            "added_panoramas": sum(1 for r in result.added if r.kind == "panorama"),
            "updated": labels(result.updated),
            "skipped": [
                {"label": labels([r])[0], "reason": reason}
                for r, reason in result.skipped
            ],
            "left_out": sum(1 for r in rows if r["status"] in ("invalid", "duplicate")),
            "batches_created": result.batches_created,
            "hosts": [r.host for r in result.added],
            "backup": str(result.backup) if result.backup else None,
        }

    def save_hostnames(self, payload: dict) -> dict:
        self._require_inventory()
        raw = payload.get("details")
        if raw is None:  # hostnames only
            names = payload.get("names")
            raw = (
                {h: {"name": n} for h, n in names.items()}
                if isinstance(names, dict)
                else None
            )
        if not isinstance(raw, dict) or not raw or len(raw) > 5000:
            raise ApiError("Nothing to save")
        clean = {}
        for h, d in raw.items():
            if not isinstance(d, dict):
                raise ApiError("Nothing to save")
            clean[_host(h, "address")] = {
                k: _text(d.get(k), k, 253, False) for k in ("name", "serial", "model")
            }
        try:
            result = fill_details(self.inventory_path, clean)
        except InventoryError as e:
            raise ApiError(str(e))
        return {"updated": len(result.updated), "changes": _changes_of(result)}

    # ---- results and files --------------------------------------------------------------------------------

    # ---- capacity: the files on offer, the request, and the report ---------------------------------------------

    @property
    def tsf_folder(self) -> pathlib.Path:
        return self.backup_path / BACKUP_SUBFOLDERS[BackupTypeEnum.tech_support_file]

    def capacity_roots(self) -> list[pathlib.Path]:
        """The folders tech support files are looked for in: the tech support folder, and any other folder of the
        backup folder (a place to keep examples, say), but not the folders of the other kinds of backup.
        """
        known = set(BACKUP_SUBFOLDERS.values())
        roots = [self.tsf_folder]
        if self.backup_path.is_dir():
            roots += [
                d
                for d in sorted(self.backup_path.iterdir())
                if d.is_dir() and d.name not in known and not d.name.startswith(".")
            ]
        return roots

    def capacity_info(self) -> dict:
        """The tech support files that can be read, newest first, with the newest of each firewall marked."""
        files, seen = [], set()
        folder = self.tsf_folder
        found = [
            p
            for root in self.capacity_roots()
            if root.is_dir()
            for p in root.rglob("*.tgz")
        ]
        items = sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)[:500]
        for item in items:
            parsed = filenames.parse(item.name)
            parsed = parsed if parsed and parsed.type == "tech-support" else None
            host = parsed.address if parsed else None
            taken = datetime.datetime.fromtimestamp(
                parsed.epoch if parsed else item.stat().st_mtime
            )
            files.append(
                {
                    "name": item.relative_to(self.backup_path).as_posix(),
                    "host": host,
                    "serial": parsed.serial if parsed else None,
                    "size": item.stat().st_size,
                    "taken": taken.isoformat(timespec="minutes"),
                    "latest": (host or item.name) not in seen,
                }
            )
            seen.add(host or item.name)
        return {
            "files": files,
            "folder": str(self.backup_path),
            "thresholds": {"warning": 70, "critical": 90},
        }

    def _capacity_run(self, payload: dict) -> dict:
        """What a capacity run was asked for: the tech support files, the time frame and the thresholds."""
        raw = (
            payload.get("capacity") if isinstance(payload.get("capacity"), dict) else {}
        )
        names = raw.get("files") or []
        if not isinstance(names, list) or len(names) > 500:
            raise ApiError("The tech support files chosen are not valid")
        files = []
        for name in names:
            # a path inside the backup folder's tech support folders, never one that leaves them
            if (
                not isinstance(name, str)
                or "\\" in name
                or name.startswith("/")
                or ".." in pathlib.PurePosixPath(name).parts
                or not name.endswith(".tgz")
            ):
                raise ApiError("A tech support file name is not valid")
            path = (self.backup_path / name).resolve()
            if not any(
                path.is_relative_to(root.resolve()) for root in self.capacity_roots()
            ):
                raise ApiError("A tech support file name is not valid")
            if not path.is_file():
                raise ApiError(f"{name} is not in the tech support folder", 404)
            files.append(path)
        window = raw.get("window") or None
        if window not in (None, *capacity_analyze.WINDOWS):
            raise ApiError("Unknown time frame")
        stat = raw.get("stat") or "average"
        if stat not in ("average", "peak"):
            raise ApiError("Unknown statistic")
        try:
            warning, critical = float(raw.get("warning", 70)), float(
                raw.get("critical", 90)
            )
        except (TypeError, ValueError):
            raise ApiError("The thresholds must be numbers")
        if not 0 < warning < critical <= 100:
            raise ApiError(
                "The warning threshold must be above 0 and below the critical one, which is 100 at most"
            )
        return {
            "files": files,
            "window": window,
            "stat": stat,
            "warning": warning,
            "critical": critical,
        }

    def report_file(self, name: str) -> pathlib.Path:
        """A report that this tool wrote, by name. Only names of reports in the reports folder are accepted."""
        if not re.fullmatch(
            r"(capacity-report|command-output)_[0-9A-Za-z._-]+\.html", name or ""
        ):
            raise ApiError("Not found", 404)
        path = self.report_path / name
        if not path.is_file():
            raise ApiError("That report no longer exists", 404)
        return path

    # ---- readiness: the checks to choose from, profiles, and the latest results -----------------------------

    @property
    def profiles_path(self) -> pathlib.Path | None:
        return readiness.profiles_path(self.inventory_path)

    def readiness_info(self) -> dict:
        """The checks that exist, the standard choice, and the saved profiles."""
        inventory, _ = self._load()
        facts = load_facts(self.facts_path)
        return {
            **readiness.catalog_view(),
            "standard": readiness.standard_selection(),
            "profiles": readiness.load_profiles(self.profiles_path),
            "has_pairs": bool(
                find_pairs(facts, inventory.host_serials() if inventory else {})
            ),
        }

    def _readiness_run(self, payload: dict) -> tuple[list, str | None]:
        """The plan for a readiness run from what the page chose, or the standard checks when it chose nothing."""
        raw = payload.get("readiness")
        if raw is None:
            raw = {}
        if not isinstance(raw, dict):
            raise ApiError("The readiness choices are not valid")
        target = (
            _text(
                raw.get("target_version"), "target version", 40, required=False
            ).strip()
            or None
        )
        selection = self._readiness_selection(raw.get("checks"))
        try:
            plan = readiness.build_plan(selection, target)
        except readiness.ReadinessError as e:
            raise ApiError(str(e))
        if not plan:
            raise ApiError("Choose at least one check")
        return plan, target

    @staticmethod
    def _readiness_selection(raw: Any) -> list[dict]:
        if raw is None:
            return readiness.standard_selection()
        if not isinstance(raw, list) or len(raw) > 100:
            raise ApiError("The checks are not valid")
        selection = []
        for item in raw:
            if isinstance(item, dict) and item.get("name") in readiness.RETIRED:
                continue  # a check that no longer exists, in a choice saved earlier
            if not isinstance(item, dict) or item.get("name") not in readiness.BY_NAME:
                raise ApiError("Unknown readiness check")
            params = item.get("params") if isinstance(item.get("params"), dict) else {}
            clean = {}
            for key, value in params.items():
                if (
                    not isinstance(key, str)
                    or len(key) > 60
                    or not isinstance(value, (str, int, bool, list, type(None)))
                ):
                    raise ApiError("A check setting is not valid")
                clean[key] = value
            selection.append({"name": item["name"], "params": clean})
        return selection

    def save_readiness_profile(self, payload: dict) -> dict:
        if not self.profiles_path:
            raise ApiError(
                "Choose an inventory file first, so profiles have a place to be saved."
            )
        name = _text(payload.get("name"), "profile name", 80).strip()
        if not name:
            raise ApiError("Give the profile a name")
        target = _text(
            payload.get("target_version"), "target version", 40, required=False
        ).strip()
        try:
            readiness.save_profile(
                self.profiles_path,
                name,
                self._readiness_selection(payload.get("checks")),
                target or None,
            )
        except readiness.ReadinessError as e:
            raise ApiError(str(e))
        return {"profiles": readiness.load_profiles(self.profiles_path)}

    def delete_readiness_profile(self, payload: dict) -> dict:
        try:
            readiness.delete_profile(
                self.profiles_path, _text(payload.get("name"), "profile name", 80)
            )
        except readiness.ReadinessError as e:
            raise ApiError(str(e), 404)
        return {"profiles": readiness.load_profiles(self.profiles_path)}

    def readiness_results(self) -> dict:
        """The latest readiness result of every device, as a grid: one row per device, one column per check."""
        if not self.store_path.exists() or not any(
            self.store_path.glob("readiness_*.json")
        ):
            return {"checks": [], "devices": []}
        inventory, _ = self._load()
        facts = load_facts(self.facts_path)
        names = inventory.host_names() if inventory else {}
        pairs = find_pairs(facts, inventory.host_serials() if inventory else {})
        latest: dict = {}
        for report in generate_reports_from_store(self.store_path).readiness_reports:
            if (
                report.device not in latest
                or report.timestamp > latest[report.device].timestamp
            ):
                latest[report.device] = report
        order = {c["name"]: i for i, c in enumerate(readiness.CATALOG)}
        seen: dict[str, dict] = {}
        devices = []
        for host, report in sorted(latest.items()):
            checks = {}
            for name, result in report.report.items():
                spec = readiness.BY_NAME.get(name, {})
                seen.setdefault(
                    name,
                    {
                        "name": name,
                        "label": spec.get("label", name.replace("_", " ")),
                        "category": spec.get("category", "Other"),
                        "priority": readiness.priority_of(name),
                    },
                )
                checks[name] = {
                    "status": readiness.presented(name, result),
                    "reason": result.get("reason", ""),
                    "remediation": readiness.remediation_for(
                        name, readiness.presented(name, result)
                    ),
                }
            summary = report.summary
            peer = pairs.get(host)
            devices.append(
                {
                    "device": host,
                    "name": names.get(host),
                    "timestamp": report.datetime.isoformat(timespec="minutes"),
                    "verdict": summary["verdict"],
                    "counts": summary["counts"],
                    "by_priority": summary["by_priority"],
                    "role": ha_role(facts.get(host)),
                    "peer": peer["host"] if peer else None,
                    "checks": checks,
                }
            )
        columns = sorted(seen.values(), key=lambda c: order.get(c["name"], 999))
        return {"checks": columns, "devices": devices}

    # ---- snapshots ----------------------------------------------------------------------------------------

    def _snapshot_choice(self, raw: Any, action: str = "snapshot") -> dict:
        """What the page chose for a snapshot or a post-upgrade check: the items, their settings, how to compare."""
        raw = raw if isinstance(raw, dict) else {}
        try:
            items = raw.get("items")
            if items is not None:
                snapshots._items(items)  # checks the names
            compare = raw.get("compare")
            if compare is not None and not isinstance(compare, dict):
                raise snapshots.SnapshotChoiceError(
                    "The comparison settings are not valid"
                )
            for name, options in (compare or {}).items():
                if name not in snapshots.BY_NAME:
                    raise snapshots.SnapshotChoiceError(
                        f"There is no snapshot item called '{name}'"
                    )
                snapshots.compare_options(name, options)
        except snapshots.SnapshotChoiceError as e:
            raise ApiError(str(e))
        return {
            "items": items,
            "compare": compare,
            "params": snapshots.params_of(items),
        }

    def _snapshot_run(self, payload: dict) -> dict:
        return self._snapshot_choice(payload.get("snapshot"))

    def snapshot_info(self, hosts: list[str] | None = None) -> dict:
        """The snapshot items, and for some devices what their latest snapshots hold (to compare like with like)."""
        data = snapshots.view()
        if hosts:
            inventory, _ = self._load()
            without: list[str] = []
            shared_items: set[str] = set()
            differ, count = False, 0
            for is_panorama in (
                False,
                True,
            ):  # firewalls and Panoramas hold different items
                held = []
                for host in hosts[:500]:
                    if (
                        bool(inventory and inventory.is_panorama(_host(host)))
                        != is_panorama
                    ):
                        continue
                    files = snapshot_files_for_device(self.snapshot_path, _host(host))
                    if files:
                        held.append(set(snapshots.items_in(files[-1])))
                    else:
                        without.append(host)
                if held:
                    shared_items |= set.intersection(*held)
                    differ = differ or len({frozenset(h) for h in held}) > 1
                    count += len(held)
            kinds = {
                bool(inventory and inventory.is_panorama(_host(h))) for h in hosts[:500]
            }
            data["kind"] = (
                "mixed"
                if len(kinds) > 1
                else "panorama" if kinds == {True} else "firewall"
            )
            order = [i["name"] for i in snapshots.ALL_CATALOG]
            data["baseline"] = {
                "shared": [n for n in order if n in shared_items],
                "without": without,
                "differ": differ,
                "count": count,
            }
        return data

    # ---- the device page, the fleet view and maintenance windows ------------------------------------------

    @property
    def library(self) -> hub.Library:
        return hub.Library(
            self.backup_path,
            self.snapshot_path,
            self.store_path,
            self.report_path,
        )

    @property
    def windows_path(self) -> pathlib.Path | None:
        return hub.windows_path(self.inventory_path)

    def _known_devices(self) -> dict[str, dict]:
        """Every device the inventory knows, once, with where it is listed."""
        inventory, _ = self._load()
        devices: dict[str, dict] = {}
        if inventory is None:
            return devices

        def add(entry, kind: str, group: str):
            device = devices.setdefault(
                entry.host,
                {
                    "host": entry.host,
                    "name": entry.name,
                    "serial": entry.serial,
                    "model": entry.model,
                    "kind": kind,
                    "groups": [],
                },
            )
            for field in ("name", "serial", "model"):
                device[field] = device[field] or getattr(entry, field)
            if group not in device["groups"]:
                device["groups"].append(group)

        for entry in inventory.panoramas:
            add(entry, "panorama", "Panorama")
        for entry in inventory.firewalls:
            add(entry, "firewall", "firewalls")
        for batch in inventory.all_batches():
            kind = "panorama" if batch in inventory.panorama_batches else "firewall"
            for entry in batch.host_entries():
                add(entry, kind, batch.name)
        return devices

    @staticmethod
    def _max_age(value: Any) -> float:
        try:
            hours = float(value) if value not in (None, "") else 24.0
        except (TypeError, ValueError):
            raise ApiError("The freshness limit must be a number of hours")
        if not 1 <= hours <= 24 * 365:
            raise ApiError("The freshness limit must be between 1 hour and a year")
        return hours

    def _device_row(
        self,
        device: dict,
        everything: dict,
        facts: dict,
        pairs: dict,
        names: dict,
        max_age: float,
        window: dict | None = None,
    ) -> dict:
        host = device["host"]
        files = hub.device_files(everything, host, device.get("serial"))
        # the readiness and post-upgrade details are read only for the newest file of each
        readiness_info = hub.readiness_detail(
            self.library, (files["readiness"] or [None])[0]
        )
        post_info = hub.post_upgrade_detail(
            self.library, (files["post_upgrade"] or [None])[0], files
        )
        stages = hub.stage_states(files, readiness_info, post_info, max_age)
        entry = facts.get(host) or {}
        peer = pairs.get(host)
        # the upgrade path counts work done since the window's path started, or within the freshness limit without one
        since = hub.since_for(window, host, self._restarts(), max_age)
        path = hub.path_states(
            files, readiness_info, post_info, device["kind"], since,
            (window or {}).get("marks"), entry.get("sw_version"), (window or {}).get("target_version"), host,
        )  # fmt: skip
        return {
            **device,
            "role": ha_role(entry),
            "ha": ha_summary(entry.get("ha")),
            "peer": peer["host"] if peer else None,
            "peer_name": names.get(peer["host"]) if peer and peer["host"] else None,
            "sw_version": entry.get("sw_version"),
            "checked_at": entry.get("checked_at"),
            "facts": _facts_view(facts, host, pairs, names),
            "stages": stages,
            "path": path,
            "path_ready": hub.path_ready(path),
            "path_next": next((st for st in path if st["current"]), None),
            "ready": hub.ready_to_upgrade(stages),
            "next": hub.next_step(stages),
            "readiness": (readiness_info or {}).get("summary"),
            "blockers": [
                c
                for c in (readiness_info or {}).get("checks", [])
                if c["status"] in ("FAIL", "ERROR")
            ],
            "files": files,
            "_readiness_checks": (readiness_info or {}).get("checks"),
            "_post": post_info,
        }

    def fleet(self, max_age_hours: Any = None) -> dict:
        """One row per device, with where it stands in each stage, and the saved maintenance windows."""
        max_age = self._max_age(max_age_hours)
        devices = self._known_devices()
        facts = load_facts(self.facts_path)
        everything = self.library.everything()
        # a device with results but not in the inventory (a file was kept, the inventory changed) still shows
        for kind in (
            "readiness",
            "snapshot",
            "device_state",
            "configuration",
            "tech_support",
            "capacity",
        ):
            for item in everything[kind]:
                if not any(
                    hub._matches(item, h, d.get("serial")) for h, d in devices.items()
                ):
                    host = item["host"]
                    devices.setdefault(
                        host,
                        {
                            "host": host,
                            "name": None,
                            "serial": item["serial"],
                            "model": None,
                            "kind": "firewall",
                            "groups": ["Not in the inventory"],
                        },
                    )
        names = {h: d["name"] for h, d in devices.items() if d["name"]}
        pairs = find_pairs(
            facts, {h: d["serial"] for h, d in devices.items() if d["serial"]}
        )
        rows = []
        windows = hub.load_windows(self.windows_path)
        for device in devices.values():
            governing = hub.governing_window(windows, device["host"])
            row = self._device_row(
                device, everything, facts, pairs, names, max_age, windows.get(governing)
            )  # the same window as the device page follows
            row["path_window"] = governing
            for key in ("files", "_readiness_checks", "_post"):
                row.pop(
                    key
                )  # the fleet view is the summary; a device page has the rest
            rows.append(row)
        rows.sort(key=lambda r: (r["kind"] != "panorama", r["name"] or "", r["host"]))
        groups = sorted({g for r in rows for g in r["groups"]})
        return {
            "max_age_hours": max_age,
            "stages": [{"id": k, "label": v} for k, v in hub.STAGES],
            "rows": rows,
            "groups": groups,
            "windows": [
                {
                    "name": n,
                    **w,
                    "summary": self._window_summary(
                        n, w, devices, everything, facts, pairs, names, max_age
                    ),
                }
                for n, w in sorted(windows.items())
            ],
        }

    def _window_summary(
        self, name, window, devices, everything, facts, pairs, names, max_age
    ) -> dict:
        """How far a window has got, counted from when its path started: for the list of windows."""
        ready = blocked = 0
        for host in window.get("devices") or []:
            device = devices.get(host)
            if device is None:
                continue
            row = self._device_row(
                device, everything, facts, pairs, names, max_age, window
            )
            ready += bool(row["path_ready"])
            readiness_step = next(st for st in row["path"] if st["id"] == "readiness")
            blocked += bool(readiness_step["state"] == "attention")
        return {"ready": ready, "blocked": blocked}

    def _restarts(self) -> dict[str, float]:
        """When each device's workflow was last started over, read again only when the file changes."""
        path = hub.restarts_path(self.inventory_path)
        try:
            stamp = path.stat().st_mtime_ns if path and path.exists() else None
        except OSError:
            stamp = None
        cached = getattr(self, "_restart_cache", None)
        if cached is None or cached[0] != (path, stamp):
            cached = ((path, stamp), hub.load_restarts(path))
            self._restart_cache = cached
        return cached[1]

    def _window(self, name: str) -> dict:
        window = hub.load_windows(self.windows_path).get(name)
        if window is None:
            raise ApiError("There is no maintenance window with that name", 404)
        return window

    def window_view(self, name: str, max_age_hours: Any = None) -> dict:
        """One maintenance window: its devices, each with the steps of the upgrade path counted from when it started."""
        window = self._window(name)
        max_age = self._max_age(max_age_hours)
        devices = self._known_devices()
        facts = load_facts(self.facts_path)
        everything = self.library.everything()
        names = {h: d["name"] for h, d in devices.items() if d["name"]}
        pairs = find_pairs(
            facts, {h: d["serial"] for h, d in devices.items() if d["serial"]}
        )
        rows = []
        for host in window.get("devices") or []:
            device = devices.get(host) or {
                "host": host, "name": None, "serial": None, "model": None, "kind": "firewall", "groups": [], "missing": True,
            }  # fmt: skip
            row = self._device_row(
                device, everything, facts, pairs, names, max_age, window
            )
            files = row.pop("files")
            row["readiness_checks"] = row.pop("_readiness_checks")
            post = row.pop("_post")
            compare_step = next(st for st in row["path"] if st["id"] == "compare")
            row["post_upgrade"] = (
                hub.slim_post(post) if compare_step["state"] != "todo" else None
            )  # only a comparison made since this path started
            if (
                next(st for st in row["path"] if st["id"] == "readiness")["state"]
                == "todo"
            ):
                row["readiness"], row["blockers"], row["readiness_checks"] = (
                    None,
                    [],
                    None,
                )  # the last run is from before this path started
            since = hub.since_for(window, host, self._restarts(), max_age)
            newest = next(
                (f for f in files["capacity"] if f["timestamp"] >= since), None
            )
            row["capacity_brief"] = hub.capacity_brief(self.library, newest)
            rows.append(row)
        reports: dict[str, dict] = {}
        for (
            row
        ) in (
            rows
        ):  # the capacity reports that cover this window's devices, newest first
            brief = row.get("capacity_brief")
            if brief and brief["report"]:
                entry = reports.setdefault(
                    brief["report"],
                    {
                        "url": brief["report"],
                        "name": brief["report"].rsplit("/", 1)[-1],
                        "when": brief["when"],
                        "devices": [],
                    },
                )
                entry["devices"].append(row["host"])
                entry["when"] = max(entry["when"], brief["when"])
        kind = (
            "panorama"
            if rows and all(r["kind"] == "panorama" for r in rows)
            else "firewall"
        )  # a window is for firewalls or for Panoramas
        steps = [
            {
                "id": p["id"],
                "label": p["label"],
                "short": hub.short_for(p, kind),
                "action": p["action"],
                "manual": p["action"] is None,
            }
            for p in hub.PATH
        ]
        return {
            "name": name,
            "kind": kind,
            "window": window,
            "started": window.get("started") or window.get("created"),
            "steps": steps,
            "rows": rows,
            "reports": sorted(reports.values(), key=lambda r: r["when"], reverse=True),
            "max_age_hours": max_age,
        }

    def mark_step(self, payload: dict) -> dict:
        path = self.windows_path
        name = _text(payload.get("name"), "name", 60)
        step = _text(payload.get("step"), "step", 30)
        if step not in {p["id"] for p in hub.PATH}:
            raise ApiError("That is not a step of the path")
        mark = payload.get("mark")
        if mark not in ("skipped", "done", "accepted", None):
            raise ApiError("A step can be marked skipped, done or accepted")
        if mark == "done" and step != "upgrade":
            raise ApiError("Only the upgrade is confirmed by hand")
        if mark == "accepted" and step not in hub.ACCEPTABLE:
            raise ApiError(
                "Only the findings of the readiness checks and of the comparison can be accepted"
            )
        note = _text(payload.get("note"), "note", 300, required=False).strip()
        devices = payload.get("devices")
        window = self._window(name)
        if not isinstance(devices, list) or not devices or len(devices) > 5000:
            raise ApiError("Choose at least one device")
        hosts = [_host(d) for d in devices]
        if not set(hosts) <= set(window.get("devices") or []):
            raise ApiError("Those devices are not in this window")
        if path is None or not hub.mark_steps(path, name, step, hosts, mark, note):
            raise ApiError("There is no maintenance window with that name", 404)
        return {"marked": len(set(hosts))}

    def set_window_status(self, payload: dict) -> dict:
        """Marks a window active, complete or disabled. When it is closed, the devices that are in no other active
        window start a fresh workflow on their own page."""
        path = self.windows_path
        name = _text(payload.get("name"), "name", 60)
        status = payload.get("status")
        if status not in hub.WINDOW_STATUSES:
            raise ApiError("A window is active, complete or disabled")
        window = self._window(name)
        if path is None or not hub.set_window_status(path, name, status):
            raise ApiError("There is no maintenance window with that name", 404)
        if status != "active":
            windows = hub.load_windows(path)
            still = {
                host
                for n, w in windows.items()
                if n != name and hub.window_status(w) == "active"
                for host in (w.get("devices") or [])
            }
            fresh = [h for h in (window.get("devices") or []) if h not in still]
            restarts = hub.restarts_path(self.inventory_path)
            if fresh and restarts:
                hub.restart_devices(restarts, fresh)
        return {"name": name, "status": status}

    def restart_window(self, payload: dict) -> dict:
        name = _text(payload.get("name"), "name", 60)
        path = self.windows_path
        if path is None or not hub.restart_window(path, name):
            raise ApiError("There is no maintenance window with that name", 404)
        return {"restarted": name}

    def restart_device(self, payload: dict) -> dict:
        """Starts one device's workflow again from now, on its own page and in every active window it is in, so the two
        agree. Windows that are complete or disabled are not touched."""
        host = _host(payload.get("host"))
        path = hub.restarts_path(self.inventory_path)
        if path is None:
            raise ApiError("No inventory is open", 400)
        hub.restart_device(path, host)
        hub.clear_marks(self.windows_path, [host])
        return {"restarted": host}

    def device_hub(
        self, host: str, max_age_hours: Any = None, window: str | None = None
    ) -> dict:
        """Everything about one device: where it stands, what each check found, and a link to every file."""
        host = _host(host)
        max_age = self._max_age(max_age_hours)
        devices = self._known_devices()
        device = devices.get(host)
        everything = self.library.everything()
        if device is None:
            device = {
                "host": host,
                "name": None,
                "serial": None,
                "model": None,
                "kind": "firewall",
                "groups": [],
            }
            if not any(
                hub._matches(f, host, None)
                for items in everything.values()
                for f in items
            ):
                raise ApiError("No device with that address", 404)
        facts = load_facts(self.facts_path)
        names = {h: d["name"] for h, d in devices.items() if d["name"]}
        pairs = find_pairs(
            facts, {h: d["serial"] for h, d in devices.items() if d["serial"]}
        )
        windows = hub.load_windows(self.windows_path)
        member_of = [
            n
            for n, w in sorted(windows.items())
            if host in (w.get("devices") or []) and hub.window_status(w) == "active"
        ]  # a window that is complete or disabled no longer sets this device's workflow
        closed = [
            {"name": n, "status": hub.window_status(w)}
            for n, w in sorted(windows.items())
            if host in (w.get("devices") or []) and hub.window_status(w) != "active"
        ]
        chosen = hub.governing_window(windows, host, window)
        row = self._device_row(
            device,
            everything,
            facts,
            pairs,
            names,
            max_age,
            windows.get(chosen) if chosen else None,
        )
        row["path_window"] = chosen
        win = windows.get(chosen) if chosen else None
        counted = hub.since_for(win, host, self._restarts(), max_age) if win else None
        row["path_started"] = (
            hub._iso(int(counted)) if counted else None
        )  # the window's start, or this device's own restart
        row["readiness_checks"] = row.pop("_readiness_checks")
        row["post_upgrade"] = row.pop("_post")
        capacity = hub.capacity_detail(
            self.library, (row["files"]["capacity"] or [None])[0]
        )
        row["capacity"] = capacity
        row["history"] = [
            {"timestamp": hub._iso(f["timestamp"]), "name": f["name"], "url": f["url"]}
            for f in row["files"]["readiness"][:10]
        ]
        row["file_groups"] = [
            {
                "kind": kind,
                "label": hub.KINDS[kind].label,
                "files": row["files"][kind][:20],
                "total": len(row["files"][kind]),
            }
            for kind in hub.KINDS
        ]
        for group in row["file_groups"]:
            if group["kind"] == "capacity":
                for f in group[
                    "files"
                ]:  # a capacity result is opened as its report, not as raw data
                    data = hub._read_json(self.library.path_of("capacity", f["name"]))
                    report = (data or {}).get("report")
                    f["view"] = (
                        f"/api/reports/{report}"
                        if isinstance(report, str) and hub.NAME.match(report)
                        else None
                    )
        row.pop("files")
        row["windows"] = member_of
        row["closed_windows"] = closed
        row["max_age_hours"] = max_age
        return row

    def readiness_export(
        self, window: str | None, device: str | None, fmt: str
    ) -> tuple[str, str, bytes]:
        """The latest readiness results of a window's devices, or of one device, as a CSV or a PDF."""
        if fmt not in ("csv", "pdf"):
            raise ApiError("The report can be a csv or a pdf")
        if not window and not device:
            raise ApiError("Say which window or device the report is for")
        win = self._window(window) if window else None
        hosts = [_host(device)] if device else list((win or {}).get("devices") or [])
        restarts = self._restarts()
        known = self._known_devices()
        facts = load_facts(self.facts_path)
        everything = self.library.everything()
        entries = []
        for host in hosts:
            files = hub.device_files(
                everything, host, (known.get(host) or {}).get("serial")
            )
            since = hub.since_for(win, host, restarts, 0) if win else 0
            newest = next(
                (f for f in files["readiness"] if f["timestamp"] >= since), None
            )
            data = (
                hub._read_json(self.library.path_of("readiness", newest["name"]))
                if newest
                else None
            )
            if not isinstance(data, dict):
                continue
            entries.append(
                {
                    "device": host,
                    "name": (known.get(host) or {}).get("name"),
                    "model": (known.get(host) or {}).get("model"),
                    "sw_version": (facts.get(host) or {}).get("sw_version"),
                    "timestamp": hub._iso(newest["timestamp"]).replace("T", " "),
                    "results": data,
                }
            )
        if not entries:
            raise ApiError(
                "There are no readiness results yet"
                + (" since this window's path started" if win else ""),
                404,
            )
        subtitle = " - ".join(
            x
            for x in (
                f"Window: {window}" if window else None,
                (
                    f"to {win['target_version']}"
                    if win and win.get("target_version")
                    else None
                ),
            )
            if x
        )
        if fmt == "csv":
            return (
                self._export_name(
                    "readiness-report", "readiness", window, device, ".csv"
                ),
                "text/csv; charset=utf-8",
                readiness_report.to_csv(entries),
            )
        return (
            self._export_name("readiness-report", "readiness", window, device, ".pdf"),
            "application/pdf",
            readiness_report.to_pdf(entries, "Readiness report", subtitle),
        )

    def _export_name(
        self, type: str, kind: str, window: str | None, device: str | None, ext: str
    ) -> str:
        """The standard name (see `filenames`) of a file made for download: of one device when it is for one, otherwise of
        the window or the set of devices."""
        if window or not device:
            return filenames.build_group(type, window or "devices", extension=ext)
        address = device.replace(":", "-")
        for found in self.library.scan(kind):
            parsed = filenames.parse(found["name"])
            if parsed and parsed.address == address:
                return filenames.build(
                    type,
                    device,
                    name=parsed.name,
                    model=parsed.model,
                    serial=parsed.serial or found.get("serial"),
                    extension=ext,
                )
        return filenames.build(type, device, extension=ext)

    def capacity_export(
        self, window: str | None, device: str | None, fmt: str
    ) -> tuple[str, str, bytes]:
        """The latest capacity results of a window's devices, or of one device. As HTML it is the report of each device
        (one file, or a zip with one file for each device); as a PDF it is one document with every device.
        """
        if fmt not in ("html", "pdf"):
            raise ApiError("The export can be html or pdf")
        if not window and not device:
            raise ApiError("Say which window or device the export is for")
        win = self._window(window) if window else None
        hosts = [_host(device)] if device else list((win or {}).get("devices") or [])
        restarts = self._restarts()
        known = self._known_devices()
        everything = self.library.everything()
        entries = []  # what each device's newest result holds
        for host in hosts:
            files = hub.device_files(
                everything, host, (known.get(host) or {}).get("serial")
            )
            since = hub.since_for(win, host, restarts, 0) if win else 0
            newest = next(
                (f for f in files["capacity"] if f["timestamp"] >= since), None
            )
            data = (
                hub._read_json(self.library.path_of("capacity", newest["name"]))
                if newest
                else None
            )
            if isinstance(data, dict):
                entries.append(data)
        if not entries:
            raise ApiError(
                "There are no capacity results yet"
                + (" since this window's path started" if win else ""),
                404,
            )
        if fmt == "pdf":
            return (
                self._export_name(
                    "capacity-report", "capacity", window, device, ".pdf"
                ),
                "application/pdf",
                capacity_pdf.to_pdf(
                    entries,
                    "Capacity analysis report",
                    f"Window: {window}" if window else "",
                ),
            )
        reports = []
        for data in entries:
            name = data.get("report")
            if isinstance(name, str) and hub.NAME.match(name):
                path = self.report_path / name
                if path.is_file():
                    reports.append(path)
        if not reports:
            raise ApiError(
                "The reports of these results are no longer in the reports folder", 404
            )
        if len(reports) == 1:
            return reports[0].name, "text/html; charset=utf-8", reports[0].read_bytes()
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in reports:
                archive.write(path, path.name)
        return (
            self._export_name("capacity-report", "capacity", window, device, ".zip"),
            "application/zip",
            buffer.getvalue(),
        )

    def _post_upgrade_file(self, host: str, when: str = ""):
        """The device's files, and its post-upgrade result: the one made at `when` (as the Results list shows it),
        or the latest."""
        known = self._known_devices().get(host) or {}
        files = hub.device_files(self.library.everything(), host, known.get("serial"))
        found = files["post_upgrade"] or []
        if when:
            found = [
                f
                for f in found
                if datetime.datetime.fromtimestamp(int(f["timestamp"])).isoformat()
                == when
            ]
        return files, (found or [None])[0]

    def result_post_upgrade(self, device: str, when: str) -> dict:
        """One post-upgrade comparison from the Results list, item by item, with the numbers before and after."""
        host = _host(device)
        files, picked = self._post_upgrade_file(host, when)
        detail = hub.post_upgrade_detail(self.library, picked, files)
        if detail is None:
            raise ApiError("That comparison is no longer there", 404)
        return detail

    def postupgrade_export(self, device: str, when: str = "") -> tuple[str, str, bytes]:
        """The latest post-upgrade comparison of a device as a CSV: for each item what changed, was lost or added,
        with the values before and after."""
        import csv
        import io

        host = _host(device)
        files, latest = self._post_upgrade_file(host, when)
        detail = hub.post_upgrade_detail(self.library, latest, files, cap=5000)
        if detail is None:
            raise ApiError("There is no post-upgrade check of this device yet", 404)
        out = io.StringIO()
        writer = csv.writer(out, quoting=csv.QUOTE_ALL, lineterminator="\n")
        writer.writerow(
            [
                "Item",
                "Result",
                "Kind",
                "Entry",
                "Property",
                "Before",
                "After",
                "Change %",
            ]
        )
        for item in detail["items"]:
            result = (
                "No data"
                if item.get("no_data")
                else "Matches" if item["passed"] else "Differs"
            )
            if item.get("no_data"):
                writer.writerow([item["label"], result, "", "", "", "", "", ""])
                continue
            if "before_count" in item:
                writer.writerow(
                    [
                        item["label"],
                        result,
                        "Entries",
                        "",
                        "",
                        item["before_count"],
                        item["after_count"],
                        "",
                    ]
                )
            for key in item["missing"]:
                writer.writerow(
                    [item["label"], result, "Missing", key, "", "present", "gone", ""]
                )
            for key in item["added"]:
                writer.writerow(
                    [item["label"], result, "Added", key, "", "absent", "present", ""]
                )
            for row in item["changes"]:
                writer.writerow(
                    [
                        item["label"],
                        result,
                        "Changed",
                        row["entry"],
                        row["property"],
                        row["before"],
                        row["after"],
                        "",
                    ]
                )
            for row in item.get("stats", []):
                writer.writerow(
                    [
                        item["label"],
                        result,
                        "Value",
                        row["entry"],
                        row["property"],
                        row["before"],
                        row["after"],
                        row.get("change") if row.get("change") is not None else "",
                    ]
                )
        return (
            self._export_name("post-upgrade", "post_upgrade", None, host, ".csv"),
            "text/csv; charset=utf-8",
            ("\ufeff" + out.getvalue()).encode("utf-8"),
        )

    def artifact_file(self, kind: str, name: str) -> pathlib.Path:
        """A file this tool saved, by kind and name. Nothing else can be reached through this."""
        path = self.library.path_of(kind, name)
        if path is None:
            raise ApiError("Not found", 404)
        return path

    def save_window(self, payload: dict) -> dict:
        path = self.windows_path
        if path is None:
            raise ApiError("Open an inventory first: the windows are saved next to it")
        name = _text(payload.get("name"), "name", 60).strip()
        if not re.fullmatch(r"[A-Za-z0-9 ._()-]+", name):
            raise ApiError(
                "A window name can use letters, digits, spaces and . _ ( ) -"
            )
        devices = payload.get("devices")
        if not isinstance(devices, list) or not devices or len(devices) > 5000:
            raise ApiError("Choose at least one device for the window")
        hosts = [_host(d) for d in devices]
        unknown = [h for h in dict.fromkeys(hosts) if h not in self._known_devices()]
        if (
            unknown
        ):  # results kept for a device are not a login: only the inventory's devices can be worked on
            raise ApiError(
                "These devices are not in the inventory, so the tool has no login for them: "
                + ", ".join(unknown[:5])
                + (" and more" if len(unknown) > 5 else "")
            )
        inventory, _ = self._load()
        if inventory is not None:
            panoramas = [h for h in dict.fromkeys(hosts) if inventory.is_panorama(h)]
            if panoramas and len(panoramas) != len(set(hosts)):
                raise ApiError(
                    "A maintenance window is for firewalls or for Panoramas, not both. Make one window for each."
                )
        note = _text(payload.get("note"), "note", 300, required=False)
        when = _text(payload.get("when"), "date", 60, required=False)
        target = _text(
            payload.get("target_version"), "target version", 40, required=False
        )
        snapshot = (
            self._snapshot_choice(payload.get("snapshot"))
            if isinstance(payload.get("snapshot"), dict)
            else None
        )
        if snapshot is not None:
            snapshot = {"items": snapshot["items"], "compare": snapshot["compare"]}
        hub.save_window(path, name, hosts, note, when, target, snapshot)
        return {"saved": name, "devices": len(set(hosts))}

    def rename_window(self, payload: dict) -> dict:
        path = self.windows_path
        name = _text(payload.get("name"), "name", 60)
        new_name = _text(payload.get("new_name"), "new name", 60).strip()
        if not re.fullmatch(r"[A-Za-z0-9 ._()-]+", new_name):
            raise ApiError(
                "A window name can use letters, digits, spaces and . _ ( ) -"
            )
        if path is None or name not in hub.load_windows(path):
            raise ApiError("There is no window with that name", 404)
        if new_name == name:
            return {"renamed": name}
        if new_name in hub.load_windows(path):
            raise ApiError("There is already a window with that name")
        running = self.jobs.running
        if running and (running.info or {}).get("window") == name:
            raise ApiError(
                "A run is in progress for this window. Rename it when the run ends."
            )
        hub.rename_window(path, name, new_name)
        return {"renamed": new_name}

    def delete_window(self, payload: dict) -> dict:
        path = self.windows_path
        name = _text(payload.get("name"), "name", 60)
        if path is None or not hub.delete_window(path, name):
            raise ApiError("There is no window with that name", 404)
        return {"deleted": name}

    def _capacity_files(self) -> dict:
        """What is known of each capacity result by (device, time of its data): the report page it is in, and when it was
        made. A capacity result is named after the time of the tech support file it was read from, which can be hours
        older than the report."""
        found = {}
        for file in self.store_path.glob("capacity_*.json"):
            try:
                _, device, stamp = details_from_filename(file.name)
                when = datetime.datetime.fromtimestamp(int(stamp)).isoformat()
                made = datetime.datetime.fromtimestamp(file.stat().st_mtime).isoformat(
                    timespec="seconds"
                )
                report = json.loads(file.read_text(encoding="utf-8")).get("report")
            except (ValueError, OSError):
                continue
            ok = isinstance(report, str) and hub.NAME.match(report)
            found[(device, when)] = {
                "made": made,
                "url": f"/api/reports/{report}" if ok else None,
            }
        return found

    def results(self) -> dict:
        if not self.store_path.exists() or not any(self.store_path.glob("*.json")):
            return {"rows": []}
        header, *rows = generate_reports_from_store(self.store_path).counts_as_table()
        names = {h: d["name"] for h, d in self._known_devices().items() if d["name"]}
        table = [dict(zip(header, row)) for row in rows]
        capacity = self._capacity_files()
        for row in table:
            row["name"] = names.get(row.get("device")) or ""
            if row.get("report_type") == "capacity":
                known = (
                    capacity.get((row.get("device"), str(row.get("timestamp")))) or {}
                )
                row["report_url"] = known.get(
                    "url"
                )  # a capacity result opens its report page, with nothing in between
                row["made"] = known.get(
                    "made"
                )  # when the report was made: the newest is first, whatever its data's age
        table.sort(
            key=lambda r: str(r.get("made") or r.get("timestamp")), reverse=True
        )  # the newest first
        return {"rows": table}

    def delete_result(self, payload: dict) -> dict:
        """Removes saved reports (the files in the store): one, or a list of them under `items`."""
        items = payload.get("items")
        if items is None:
            items = [payload]
        if not isinstance(items, list) or not items or len(items) > 5000:
            raise ApiError("Choose the reports to remove", 400)
        wanted = {
            (
                _text(i.get("type"), "type", 20),
                _host(i.get("device"), "device"),
                _text(i.get("timestamp"), "timestamp", 40),
            )
            for i in items
            if isinstance(i, dict)
        }
        removed = 0
        if self.store_path.is_dir():
            for file in self.store_path.glob("*.json"):
                try:
                    f_kind, f_device, stamp = details_from_filename(file.name)
                    f_when = datetime.datetime.fromtimestamp(int(stamp)).isoformat()
                except ValueError:
                    continue
                if (f_kind, f_device, f_when) in wanted:
                    file.unlink()
                    removed += 1
        if not removed:
            raise ApiError("Those reports are already gone", 404)
        return {"deleted": removed}

    def _stored_file(self, report_type: str, report) -> str | None:
        """The name of the file in the store that holds this result."""
        for file in sorted(self.store_path.glob(f"{report_type}_*.json")):
            try:
                _, device, stamp = details_from_filename(file.name)
            except ValueError:
                continue
            if device == report.device and int(stamp) == int(report.timestamp):
                return file.name
        return None

    def result_detail(self, device: str, report_type: str, when: str = "") -> dict:
        if not self.store_path.exists():
            raise ApiError("No results yet", 404)
        reports = generate_reports_from_store(self.store_path)
        report = next(
            (
                r
                for r in reports.sorted_reports
                if r.device == device
                and r.report_type.value == report_type
                and (not when or r.datetime.isoformat() == when)
            ),
            None,
        )
        if report is None:
            raise ApiError("No such report", 404)
        if report_type in ("capacity", "readiness"):
            stored = self._stored_file(report_type, report)
            if stored and report_type == "capacity":
                detail = hub.capacity_detail(self.library, {"name": stored})
                if (
                    detail
                ):  # the same view as on the device page, with the link to the report
                    return {"capacity": detail, "columns": [], "rows": []}
            if stored and report_type == "readiness":
                detail = hub.readiness_detail(self.library, {"name": stored})
                header, *rows = report.checks_as_table()
                # `readiness` is the view of the device page: every check with its priority, why and advice
                return {
                    "readiness": detail,
                    "columns": header,
                    "rows": [[_plain(v) for v in row] for row in rows],
                }
        if report_type == "capacity":
            rows = report.results or []
            columns = sorted({k for r in rows for k in r})
            return {
                "columns": columns,
                "rows": [[_plain(r.get(c)) for c in columns] for r in rows],
            }
        header, *rows = report.checks_as_table()
        return {"columns": header, "rows": [[_plain(v) for v in row] for row in rows]}

    def files(self) -> dict:
        folders = []
        roots = [(label, self.backup_path / sub) for label, sub in
                 (("Tech support files", BACKUP_SUBFOLDERS[BackupTypeEnum.tech_support_file]),
                  ("Device states", BACKUP_SUBFOLDERS[BackupTypeEnum.device_state]),
                  ("Configurations", BACKUP_SUBFOLDERS[BackupTypeEnum.configuration]))]  # fmt: skip
        roots.append(("Snapshots", self.snapshot_path))
        roots.append(("Reports", self.report_path))
        for label, path in roots:
            files = []
            if path.is_dir():
                for item in sorted(
                    path.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True
                )[:500]:
                    if item.is_file():
                        info = item.stat()
                        files.append(
                            {
                                "name": item.name,
                                "size": info.st_size,
                                "modified": datetime.datetime.fromtimestamp(
                                    info.st_mtime
                                ).isoformat(timespec="seconds"),
                            }
                        )
            folders.append({"label": label, "path": str(path), "files": files})
        return {"folders": folders}


class _Stub:
    """Just enough of a resolved device for looking up baselines before any login is known."""

    def __init__(self, hostname: str, name: str | None):
        self.hostname = hostname
        self.name = name


def _plain(value: Any) -> Any:
    return (
        value
        if isinstance(value, (str, int, float, bool)) or value is None
        else str(value)
    )
