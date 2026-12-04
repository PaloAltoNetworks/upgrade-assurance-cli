"""Discovering firewalls from Panorama, and recording them in the inventory file.

Panorama knows every firewall it manages: serial, hostname, management IP, model, version, HA state and whether it is
connected. `fetch_firewalls` reads that list, and `add_firewalls_to_inventory` appends the chosen firewalls to the end
of an existing inventory file (or creates it), without disturbing anything already in it:

* comments and layout in the file are preserved
* a firewall whose address is already in the file is not added twice, but if its entry has no hostname yet, the
  hostname (and serial and model) are filled in
* firewalls from several Panoramas can be added one after another; each goes to its own batch
* the previous file is kept as <file>.bak, and restored if the result would not load as a valid inventory
"""

import io
import os
import pathlib
import shutil
import tempfile
from dataclasses import dataclass, field
from xml.etree.ElementTree import Element

from panos.panorama import Panorama
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq

from upgrade_assurance_cli.cli.inventory import (
    Inventory,
    InventoryError,
    load_inventory,
)
from upgrade_assurance_cli.cli.utils import log


@dataclass
class DiscoveredFirewall:
    serial: str
    ip: str
    hostname: str = ""
    model: str = ""
    sw_version: str = ""
    connected: bool = True
    ha_state: str = ""
    panorama: str = ""
    raw: dict = field(
        default_factory=dict, repr=False, compare=False
    )  # what Panorama sent, for diagnosis

    @property
    def label(self) -> str:
        return f"{self.ip} ({self.hostname})" if self.hostname else self.ip


# ----------------------------------------------------------------------------------------------------------------
# Reading from Panorama
# ----------------------------------------------------------------------------------------------------------------


def _clean(text: str | None) -> str:
    text = (text or "").strip()
    return "" if text.lower() == "unknown" else text


def parse_devices_xml(
    response: Element, panorama: str = ""
) -> list[DiscoveredFirewall]:
    """Turns the reply of `show devices all` into firewalls. Entries without a management IP are kept (with an
    empty `ip`) so the caller can say why they can't be added."""
    devices = response.find("result/devices")
    if devices is None:
        return []

    firewalls = []
    for entry in devices.findall("entry"):
        firewalls.append(
            DiscoveredFirewall(
                serial=_clean(entry.get("name") or entry.findtext("serial")),
                ip=_clean(entry.findtext("ip-address")),
                hostname=_clean(entry.findtext("hostname")),
                model=_clean(entry.findtext("model")),
                sw_version=_clean(entry.findtext("sw-version")),
                connected=_clean(entry.findtext("connected")).lower() == "yes",
                ha_state=_clean(entry.findtext("ha/state")),
                panorama=panorama,
                raw={
                    child.tag: (child.text or "").strip()[:60]
                    for child in entry
                    if len(child) == 0
                },
            )
        )
    return sorted(firewalls, key=lambda f: (f.hostname.lower(), f.ip))


def fetch_firewalls(
    panorama: str, username: str, password: str
) -> list[DiscoveredFirewall]:
    """Asks a Panorama for the firewalls it manages (a read-only operational command)."""
    device = Panorama(hostname=panorama, api_username=username, api_password=password)
    return parse_devices_xml(device.op("show devices all"), panorama)


# ----------------------------------------------------------------------------------------------------------------
# Writing to the inventory
# ----------------------------------------------------------------------------------------------------------------


@dataclass
class AddResult:
    batch: str
    added: list[DiscoveredFirewall] = field(default_factory=list)
    updated: list[DiscoveredFirewall] = field(
        default_factory=list
    )  # already present; hostname etc. filled in
    skipped: list[tuple[DiscoveredFirewall, str]] = field(default_factory=list)
    also_added: list[DiscoveredFirewall] = field(
        default_factory=list
    )  # existed elsewhere, added here as well
    where_updated: dict[str, list[str]] = field(
        default_factory=dict
    )  # address -> where its details were filled in
    changes: dict[str, list[tuple[str, str, str]]] = field(
        default_factory=dict
    )  # address -> (field, before, now) for each value replaced or filled in
    backup: pathlib.Path | None = None


def known_hosts(inventory: Inventory | None) -> dict[str, str | None]:
    """Every host already in the inventory, with its hostname if it has one."""
    if inventory is None:
        return {}
    entries = [*inventory.panoramas, *inventory.firewalls]
    for batch in inventory.all_batches():
        entries.extend(batch.host_entries())
    known: dict[str, str | None] = {}
    for entry in entries:
        if known.get(entry.host) is None:
            known[entry.host] = entry.name
    return known


@dataclass
class ExistingEntry:
    """Where a discovered firewall is already listed in the inventory."""

    host: str  # the address it is listed under
    where: str  # "panoramas", "firewalls" or "batch 'name'"
    batch: str | None
    matched_by: (
        str  # "address", or "serial" when it is listed under a different address
    )
    name: str | None = None
    serial: str | None = None
    model: str | None = None

    def missing_for(self, fw: DiscoveredFirewall) -> list[str]:
        """What Panorama knows about the firewall that this entry doesn't have yet."""
        return [
            label
            for label, known, current in (
                ("hostname", fw.hostname, self.name),
                ("serial", fw.serial, self.serial),
                ("model", fw.model, self.model),
            )
            if known and not current
        ]


def find_existing(
    inventory: Inventory | None, fw: DiscoveredFirewall
) -> list[ExistingEntry]:
    """Every place the firewall is already listed: by its address, or by its serial under another address.

    Hostnames are deliberately not matched on: they repeat (a lab full of 'PA-VM') and would merge different devices.
    """
    if inventory is None:
        return []
    places = [
        ("panoramas", None, inventory.panoramas),
        ("firewalls", None, inventory.firewalls),
    ]
    places += [
        (f"batch '{b.name}'", b.name, b.host_entries()) for b in inventory.batches
    ]

    found = []
    for where, batch, entries in places:
        for entry in entries:
            if fw.ip and entry.host == fw.ip:
                by = "address"
            elif fw.serial and entry.serial and str(entry.serial) == fw.serial:
                by = "serial"
            else:
                continue
            found.append(
                ExistingEntry(
                    entry.host, where, batch, by, entry.name, entry.serial, entry.model
                )
            )
    return found


def _yaml() -> YAML:
    yaml = YAML()  # round-trip mode keeps comments and ordering
    yaml.preserve_quotes = True
    yaml.indent(mapping=2, sequence=4, offset=2)
    yaml.width = 4096
    return yaml


def _with_header(original: str, data, new_text: str, was_empty: bool) -> str:
    """A file that held only comments (the template of a new inventory) keeps them above what is added."""
    if was_empty and original.strip() and data:
        return original.rstrip("\n") + "\n\n" + new_text
    return new_text


def _doc_entries(data: CommentedMap) -> list[tuple]:
    """(host, serial, batch name, container, index) for every entry in the document, to update entries in place."""
    entries = []
    for section in ("panoramas", "firewalls"):
        sequence = data.get(section) or []
        for i, item in enumerate(sequence):
            if isinstance(item, dict) and "host" in item:
                entries.append(
                    (
                        str(item["host"]),
                        str(item.get("serial") or "") or None,
                        None,
                        sequence,
                        i,
                    )
                )
    for batch in [*(data.get("batches") or []), *(data.get("panorama_batches") or [])]:
        hosts = batch.get("hosts") or []
        for i, item in enumerate(hosts):
            if isinstance(item, dict):
                host, serial = str(item["host"]), str(item.get("serial") or "") or None
            else:
                host, serial = str(item), None
            entries.append((host, serial, batch.get("name"), hosts, i))
    return entries


def _fill_details(
    container,
    index,
    fw: DiscoveredFirewall,
    overwrite_name: bool = False,
    overwrite_all: bool = False,
    record: list | None = None,
) -> bool:
    """Adds hostname/serial/model to an existing entry where they are missing. With `overwrite_name`, a hostname that
    differs from the device's own is replaced too. Returns whether anything changed."""
    item = container[index]
    if not isinstance(
        item, dict
    ):  # a plain "10.1.1.5" in a hosts list: make it a mapping
        entry = CommentedMap()
        entry["host"] = str(item)
        container[index] = entry
        item = entry
    changed = False
    for key, value in (
        ("name", fw.hostname),
        ("serial", fw.serial),
        ("model", fw.model),
    ):
        if not value:
            continue
        before = str(item.get(key) or "")
        if (
            not before
            or ((key == "name" and overwrite_name) or overwrite_all)
            and before != value
        ):
            item[key] = value
            changed = True
            if record is not None:
                record.append((key, before, value))
    return changed


def _new_entry(fw: DiscoveredFirewall) -> CommentedMap:
    entry = CommentedMap()
    entry["host"] = fw.ip
    for key, value in (
        ("name", fw.hostname),
        ("serial", fw.serial),
        ("model", fw.model),
    ):
        if value:
            entry[key] = value
    return entry


def add_firewalls_to_inventory(
    path: pathlib.Path,
    firewalls: list[DiscoveredFirewall],
    batch_name: str,
    user: str | None = None,
    password: str | None = None,
    password_env: str | None = None,
    only_update: bool = False,
    existing: str = "update",
    overwrite_name: bool = False,
    authoritative: bool = False,
    device_logins: dict[str, tuple] | None = None,
) -> AddResult:
    """Appends the firewalls to the batch `batch_name` (created at the end of the file if it doesn't exist).

    `user`/`password`/`password_env` are only used when the batch is created. `device_logins` maps an address to the
    (user, password, password_env) written on that firewall's own entry when it is added (to a new or an existing batch). With `only_update`, nothing new is
    added: firewalls already in the file just get their missing hostname/serial/model.

    What happens to a firewall that is already in the file (under the same address, or the same serial) is `existing`:
    "update" fills in its missing hostname/serial/model where it already is, "also_add" does that and adds it to
    `batch_name` too, and "skip" leaves it alone. Raises InventoryError, with the file
    left exactly as it was, if anything goes wrong.
    """
    path = pathlib.Path(path)
    original = path.read_text(encoding="utf-8") if path.exists() else ""
    yaml = _yaml()
    try:
        data = yaml.load(original) if original.strip() else CommentedMap()
    except Exception as e:
        raise InventoryError(f"Could not read {path}: {e}") from e
    was_empty = data is None
    if data is None:
        data = CommentedMap()
    if not isinstance(data, CommentedMap):
        raise InventoryError(
            f"{path} is not an inventory file (expected a mapping at the top level)"
        )

    result = AddResult(batch=batch_name)
    entries = _doc_entries(data)

    to_add: list[DiscoveredFirewall] = []
    seen: set[str] = set()
    for fw in firewalls:
        if not fw.ip:
            result.skipped.append((fw, "no management IP known to Panorama"))
            continue

        # what a device reports about itself is matched by its address alone: a changed serial must not point at
        # another entry
        matches = [
            e
            for e in entries
            if e[0] == fw.ip or (not authoritative and fw.serial and e[1] == fw.serial)
        ]
        if matches:
            if existing == "skip" and not only_update:
                result.skipped.append((fw, "already in the inventory (left as it is)"))
                continue
            where = []
            recorded: list = []
            for host, _serial, in_batch, container, index in matches:
                if _fill_details(
                    container,
                    index,
                    fw,
                    overwrite_name,
                    authoritative,
                    recorded,
                ):
                    where.append(f"batch '{in_batch}'" if in_batch else "the inventory")
            if where:
                result.updated.append(fw)
                result.where_updated[fw.ip] = where
                result.changes[fw.ip] = list(dict.fromkeys(recorded))
            else:
                result.skipped.append((fw, "already in the inventory"))

            if existing == "also_add" and not only_update:
                in_target = any(e[0] == fw.ip and e[2] == batch_name for e in entries)
                if not in_target and fw.ip not in seen:
                    seen.add(fw.ip)
                    to_add.append(fw)
                    result.also_added.append(fw)
            continue

        if only_update:
            result.skipped.append((fw, "not in the inventory"))
        elif fw.ip in seen:
            result.skipped.append((fw, "listed twice"))
        else:
            seen.add(fw.ip)
            to_add.append(fw)

    if to_add:
        if data.get("batches") is None:
            data["batches"] = CommentedSeq()
        batch = next((b for b in data["batches"] if b.get("name") == batch_name), None)
        if batch is None:
            batch = CommentedMap()
            batch["name"] = batch_name
            for key, value in (
                ("user", user),
                ("password", password),
                ("password_env", password_env),
            ):
                if value:
                    batch[key] = value
            batch["hosts"] = CommentedSeq()
            data["batches"].append(batch)
        elif batch.get("hosts") is None:
            batch["hosts"] = CommentedSeq()
        for fw in to_add:
            entry = _new_entry(fw)
            if device_logins and fw.ip in device_logins:
                for key, value in zip(
                    ("user", "password", "password_env"), device_logins[fw.ip]
                ):
                    if value:
                        entry[key] = value
            batch["hosts"].append(entry)
            result.added.append(fw)

    if not result.added and not result.updated:
        return result

    buffer = io.StringIO()
    yaml.dump(data, buffer)
    _write_validated(
        path,
        original,
        _with_header(original, data, buffer.getvalue(), was_empty),
        result,
    )
    return result


def _write_validated(
    path: pathlib.Path, original: str, new_text: str, result: AddResult
):
    """Writes the file (keeping a .bak of the old one) and rolls back if it doesn't load as a valid inventory."""
    existed = path.exists()
    mode = (path.stat().st_mode & 0o777) if existed else 0o600
    if existed:
        result.backup = path.with_name(path.name + ".bak")
        shutil.copy2(path, result.backup)

    descriptor, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as fh:
            fh.write(new_text)
        os.chmod(temp_name, mode)
        os.replace(temp_name, path)
    except Exception:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
        raise

    try:
        load_inventory(path)
    except InventoryError as e:
        if existed:
            path.write_text(original, encoding="utf-8")
        else:
            path.unlink()
        raise InventoryError(
            f"The updated inventory would not be valid, so {path} was left as it was: {e}"
        ) from e
    log.info(f"Inventory {path} updated")


def fill_details(path: pathlib.Path, details: dict[str, dict]) -> AddResult:
    """Brings devices already in the inventory up to date with what they reported: a blank value is filled in, and a
    hostname, serial number or model that differs from what the device now says is replaced. Never adds devices. `details` maps an address to {"name", "serial", "model"}.
    """
    firewalls = [
        DiscoveredFirewall(
            serial=d.get("serial") or "",
            ip=host,
            hostname=d.get("name") or "",
            model=d.get("model") or "",
        )
        for host, d in details.items()
    ]
    return add_firewalls_to_inventory(
        path,
        firewalls,
        batch_name="",
        only_update=True,
        overwrite_name=True,
        authoritative=True,
    )


def fill_hostnames(path: pathlib.Path, names: dict[str, str]) -> AddResult:
    """Records hostnames for devices that are already in the inventory but have none. Never adds devices."""
    firewalls = [
        DiscoveredFirewall(serial="", ip=host, hostname=name)
        for host, name in names.items()
    ]
    return add_firewalls_to_inventory(path, firewalls, batch_name="", only_update=True)
