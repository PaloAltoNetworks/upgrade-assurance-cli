"""Editing an existing inventory file: rename batches, change or remove logins, edit or remove devices.

Like discovery, this edits the YAML in place so comments and ordering survive, keeps the previous file as <file>.bak,
and puts the old file back if the result would not load as a valid inventory.
"""

import io
import pathlib

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq

from upgrade_assurance_cli.cli.discovery import (
    AddResult,
    _with_header,
    _write_validated,
    _yaml,
)
from upgrade_assurance_cli.cli.inventory import InventoryError

LOGIN_KEYS = ("user", "password", "password_env")
DETAIL_KEYS = ("name", "serial", "model")


def _load(path: pathlib.Path) -> tuple[str, YAML, CommentedMap]:
    if not path.exists():
        raise InventoryError(f"{path} does not exist")
    original = path.read_text(encoding="utf-8")
    yaml = _yaml()
    try:
        data = yaml.load(original)
    except Exception as e:
        raise InventoryError(f"Could not read {path}: {e}") from e
    if data is None:  # a new inventory holds only comments
        data = CommentedMap()
    if not isinstance(data, CommentedMap):
        raise InventoryError(f"{path} is not an inventory file")
    return original, yaml, data


BATCH_SECTIONS = {"firewalls": "batches", "panoramas": "panorama_batches"}


def _find_batch(data: CommentedMap, name: str) -> tuple[CommentedMap, str] | None:
    """A batch and the kind of batch it is ("firewalls" or "panoramas"), from either section of the file."""
    for kind, section in BATCH_SECTIONS.items():
        for batch in data.get(section) or []:
            if batch.get("name") == name:
                return batch, kind
    return None


def _batch(data: CommentedMap, name: str) -> CommentedMap:
    found = _find_batch(data, name)
    if found is None:
        raise InventoryError(f"There is no batch called '{name}'")
    return found[0]


def _entry(
    data: CommentedMap, host: str, batch: str | None, section: str | None
) -> tuple[list, int]:
    """The list and position of a device entry, in a batch or in the panoramas/firewalls sections."""
    sequence = (
        _batch(data, batch).get("hosts") if batch else data.get(section or "") or []
    )
    for i, item in enumerate(sequence or []):
        if str(item.get("host") if isinstance(item, dict) else item) == host:
            return sequence, i
    where = f"batch '{batch}'" if batch else f"the {section} list"
    raise InventoryError(f"{host} is not in {where}")


def _as_mapping(sequence, index) -> CommentedMap:
    """A plain address in a hosts list becomes a mapping, so it can carry a login."""
    item = sequence[index]
    if not isinstance(item, dict):
        entry = CommentedMap()
        entry["host"] = str(item)
        sequence[index] = entry
        item = entry
    return item


def _apply_login(
    target,
    user: str | None,
    password: str | None,
    password_env: str | None,
    clear: bool,
):
    """Sets or removes a login. A password left empty is kept, so the username can change on its own."""
    if clear:
        for key in LOGIN_KEYS:
            target.pop(key, None)
        return
    if not user and not password and not password_env:
        raise InventoryError("Enter a username and a password, or remove the login")
    if password and password_env:
        raise InventoryError(
            "Give either a password or the name of an environment variable, not both"
        )
    if user:
        target["user"] = user
    if password:
        target.pop("password_env", None)
        target["password"] = password
    elif password_env:
        target.pop("password", None)
        target["password_env"] = password_env


def _split_batch_login(batch_map: CommentedMap):
    """Moves a batch's login onto each of its firewalls (the ones that lack their own), leaving none on the batch."""
    hosts = batch_map.get("hosts") or []
    for index in range(len(hosts)):
        target = _as_mapping(hosts, index)
        has_password = "password" in target or "password_env" in target
        if "user" not in target and batch_map.get("user"):
            target["user"] = batch_map["user"]
        if not has_password:
            for key in ("password", "password_env"):
                if batch_map.get(key):
                    target[key] = batch_map[key]
    for key in LOGIN_KEYS:
        batch_map.pop(key, None)


def edit_inventory(
    path: pathlib.Path,
    op: str,
    *,
    batch: str | None = None,
    host: str | None = None,
    section: str | None = None,
    new_name: str | None = None,
    user: str | None = None,
    password: str | None = None,
    password_env: str | None = None,
    clear: bool = False,
    details: dict | None = None,
    create: bool = False,
    batch_type: str = "firewalls",
) -> str:
    """Applies one change and returns a sentence describing it. Raises InventoryError, leaving the file as it was.

    Operations: rename_batch, batch_login, split_batch_login, device_login, device_details, remove_device, add_device, remove_batch.
    A device is in `batch`, or in the `section` ("panoramas" or "firewalls") when it is not in a batch.
    """
    path = pathlib.Path(path)
    original, yaml, data = _load(path)
    was_empty = not data

    if op == "rename_batch":
        if not new_name:
            raise InventoryError("Enter a name for the batch")
        if _find_batch(data, new_name):
            raise InventoryError(f"There is already a batch called '{new_name}'")
        _batch(data, batch or "")["name"] = new_name
        message = f"Batch '{batch}' is now called '{new_name}'"

    elif op == "batch_login":
        # A login for "the batch" is written on every firewall in it, so each can be changed or removed on its own.
        batch_map = _batch(data, batch or "")
        _split_batch_login(batch_map)
        hosts = batch_map.get("hosts") or []
        for index in range(len(hosts)):
            _apply_login(_as_mapping(hosts, index), user, password, password_env, clear)
        message = (
            f"Removed the logins of the firewalls in batch '{batch}'"
            if clear
            else f"Saved the login for every firewall in batch '{batch}'"
        )

    elif op == "split_batch_login":
        batch_map = _batch(data, batch or "")
        if not any(batch_map.get(k) for k in LOGIN_KEYS):
            raise InventoryError(f"Batch '{batch}' has no login to hand out")
        _split_batch_login(batch_map)
        message = f"Each firewall in batch '{batch}' now has its own login"

    elif op == "device_login":
        if (
            batch
        ):  # a login on the batch would be shared: hand it out first, so this one can differ
            batch_map = _batch(data, batch)
            if any(batch_map.get(k) for k in LOGIN_KEYS):
                _split_batch_login(batch_map)
        sequence, index = _entry(data, host or "", batch, section)
        target = _as_mapping(sequence, index)
        _apply_login(target, user, password, password_env, clear)
        message = (
            f"Removed the login from {host}" if clear else f"Saved the login for {host}"
        )

    elif op == "device_details":
        sequence, index = _entry(data, host or "", batch, section)
        target = _as_mapping(sequence, index)
        for key in DETAIL_KEYS:
            if details and key in details:
                value = (details[key] or "").strip()
                if value:
                    target[key] = value
                else:
                    target.pop(key, None)
        new_host = (details or {}).get("host")
        if new_host and new_host != host:
            target["host"] = new_host
        message = f"Saved the details of {new_host or host}"

    elif op == "remove_device":
        sequence, index = _entry(data, host or "", batch, section)
        del sequence[index]
        message = f"Removed {host}" + (f" from batch '{batch}'" if batch else "")

    elif op == "add_device":
        if not batch or not host:
            raise InventoryError("Choose a batch and enter an address")
        if batch_type not in BATCH_SECTIONS:
            raise InventoryError("Unknown kind of batch")
        located = _find_batch(data, batch)
        if located is None and create:  # a new batch, at the end of its section
            found = CommentedMap()
            found["name"] = batch
            found["hosts"] = CommentedSeq()
            section_name = BATCH_SECTIONS[batch_type]
            if data.get(section_name) is None:
                # Panoramas come first in the file: right after the `panoramas:` list, or at the very top
                keys = list(data.keys())
                position = keys.index("panoramas") + 1 if "panoramas" in keys else 0
                data.insert(position, section_name, CommentedSeq())
            data[section_name].append(found)
        elif located is None:
            raise InventoryError(f"There is no batch called '{batch}'")
        else:
            found, kind = located
            if kind != batch_type:
                what = "Panoramas" if kind == "panoramas" else "firewalls"
                raise InventoryError(f"Batch '{batch}' holds {what}, not {batch_type}")
        hosts = found.get("hosts")
        if any(str(i.get("host") if isinstance(i, dict) else i) == host for i in hosts):
            raise InventoryError(f"{host} is already in batch '{batch}'")
        entry = CommentedMap()
        entry["host"] = host
        for key in DETAIL_KEYS:
            value = ((details or {}).get(key) or "").strip()
            if value:
                entry[key] = value
        if user or password or password_env:
            _apply_login(entry, user, password, password_env, False)
        hosts.append(entry)
        message = f"Added {host} to batch '{batch}'"

    elif op == "remove_batch":
        located = _find_batch(data, batch or "")
        if located is None:
            raise InventoryError(f"There is no batch called '{batch}'")
        batch_map, kind = located
        data[BATCH_SECTIONS[kind]].remove(batch_map)
        what = "Panoramas" if kind == "panoramas" else "firewalls"
        message = f"Removed batch '{batch}'. The {what} in it are no longer listed."

    else:
        raise InventoryError("Unknown change")

    buffer = io.StringIO()
    yaml.dump(data, buffer)
    text = _with_header(original, data, buffer.getvalue(), was_empty)
    _write_validated(path, original, text, AddResult(batch=""))
    return message
