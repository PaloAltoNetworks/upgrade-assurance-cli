"""Importing devices into the inventory from a CSV file.

The file is a spreadsheet saved as CSV, one device per row, with these columns (only `host` is required):

    type, host, name, serial, model, batch, username, password, password_env

`parse_csv` reads and checks it without touching the inventory, `analyze` says what each row would do (new, already
in the inventory, listed twice, or not usable and why), and `apply_import` writes the usable rows in one change, keeping
the comments of the inventory file, with a `.bak` of the old file and a roll-back if the result would not be valid.
Firewalls and Panoramas are decided separately: each has its own destination batch, its own way of handling logins and
its own choice for the devices that are already in the inventory.
"""

import csv
import io
import pathlib
import re
from dataclasses import dataclass, field

from ruamel.yaml.comments import CommentedMap, CommentedSeq

from upgrade_assurance_cli.cli.discovery import (
    DiscoveredFirewall,
    _doc_entries,
    _fill_details,
    _new_entry,
    _with_header,
    _write_validated,
    _yaml,
)
from upgrade_assurance_cli.cli.inventory import Inventory, InventoryError

MAX_ROWS = 5000
MAX_CHARS = 900_000
FIREWALL, PANORAMA = "firewall", "panorama"
COLUMNS = [
    "type",
    "host",
    "name",
    "serial",
    "model",
    "batch",
    "username",
    "password",
    "password_env",
]
ALIASES = {
    "type": {"type", "kind", "device_type", "devicetype"},
    "host": {
        "host",
        "address",
        "ip",
        "ip_address",
        "ipaddress",
        "management_ip",
        "mgmt_ip",
        "fqdn",
        "host_address",
    },
    "name": {"name", "hostname", "device_name", "friendly_name", "devicename"},
    "serial": {"serial", "serial_number", "serialnumber", "serial_no", "sn"},
    "model": {"model", "hardware_model", "platform"},
    "batch": {"batch", "batch_name", "group", "group_name"},
    "username": {"username", "user", "user_name", "login", "admin_user"},
    "password": {"password", "pass", "passwd"},
    "password_env": {
        "password_env",
        "password_variable",
        "password_env_var",
        "env_var",
        "password_environment_variable",
    },
}
KINDS = {
    FIREWALL: {"firewall", "firewalls", "fw", "pa", "ngfw"},
    PANORAMA: {"panorama", "panoramas", "pan", "m-series", "management"},
}
HOST_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\-]{0,252}$")
ENV_NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,100}$")
# addresses reserved for documentation: the sample rows of the template use them
EXAMPLE_ADDRESS = re.compile(r"^(192\.0\.2|198\.51\.100|203\.0\.113)\.\d{1,3}$")
SPREADSHEET_NUMBER = re.compile(r"^\d(\.\d+)?[eE]\+?\d+$")

TEMPLATE = (
    "# Device import template. Lines that start with # are ignored: you can delete them.\n"
    "# One device per row. Only 'host' is required; leave any other cell empty if it does not apply.\n"
    "#   type          firewall or panorama (empty means firewall)\n"
    "#   host          the management address or the name that resolves to it\n"
    "#   name          a friendly name, normally the hostname (optional)\n"
    "#   serial, model for reference (optional). Format the serial column as Text so a spreadsheet keeps it as it is\n"
    "#   batch         the batch the device belongs to; used when you choose 'Use the batch column of the file'\n"
    "#   username      the login for this device. Leave username and password empty to save no login: it is asked for when you run\n"
    "#   password      saved in the inventory file in plain text. Prefer password_env\n"
    "#   password_env  the name of an environment variable that holds the password, so it is not saved in the file\n"
    "# The two example rows below use documentation addresses: replace or delete them.\n"
    "type,host,name,serial,model,batch,username,password,password_env\n"
    "firewall,192.0.2.10,branch-fw-01,,PA-440,branch-offices,,,\n"
    "panorama,192.0.2.20,panorama-01,,,management,admin,,PANORAMA_PASSWORD\n"
)


@dataclass
class Row:
    line: int
    kind: str = FIREWALL
    host: str = ""
    name: str = ""
    serial: str = ""
    model: str = ""
    batch: str = ""
    user: str = ""
    password: str = ""
    password_env: str = ""
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    duplicate_of: int | None = None

    @property
    def has_login(self) -> bool:
        return bool(self.user or self.password or self.password_env)


@dataclass
class Parsed:
    rows: list[Row]
    columns: list[str]  # the columns that were recognised, by their usual names
    ignored: list[str]  # the columns that were not


def _canonical(header: str) -> str | None:
    key = re.sub(r"[\s\-/]+", "_", header.strip().lower().lstrip("﻿"))
    for name, names in ALIASES.items():
        if key in names:
            return name
    return None


def _clean(value: str | None) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", "", (value or "")).strip()


def parse_csv(text: str) -> Parsed:
    """Reads the file. Raises InventoryError, in plain words, when it cannot be a list of devices at all."""
    text = (text or "").lstrip("﻿")
    if len(text) > MAX_CHARS:
        raise InventoryError(
            "The file is too large. Import it in parts of up to about 5,000 devices."
        )
    if "\x00" in text[:2000] or text.startswith("PK"):
        raise InventoryError(
            "This looks like a spreadsheet workbook, not a CSV file. In your spreadsheet choose "
            "Save As, then 'CSV (Comma delimited)'."
        )
    lines = [ln for ln in text.splitlines() if ln.strip()]
    first = next((ln for ln in lines if not ln.lstrip().startswith("#")), None)
    if first is None:
        raise InventoryError("The file has no devices in it.")
    delimiter = max(",;\t", key=first.count)
    if not first.count(delimiter):
        raise InventoryError(
            "The first row does not look like the column names (type, host, name, ...). "
            "Start from the template."
        )
    table = [
        cells
        for cells in csv.reader(io.StringIO(text), delimiter=delimiter)
        if cells
        and any(c.strip() for c in cells)
        and not cells[0].strip().startswith("#")
    ]
    header, *body = table
    index: dict[str, int] = {}
    ignored = []
    for position, title in enumerate(header):
        name = _canonical(title)
        if name is None:
            if title.strip():
                ignored.append(title.strip())
        elif name in index:
            ignored.append(title.strip())
        else:
            index[name] = position
    if "host" not in index:
        raise InventoryError(
            "There is no column for the address. Name it 'host' (found: "
            + (", ".join(c.strip() for c in header if c.strip()) or "none")
            + ")."
        )
    if not body:
        raise InventoryError("The file has column names but no devices.")
    if len(body) > MAX_ROWS:
        raise InventoryError(
            f"The file has {len(body):,} devices. Import up to {MAX_ROWS:,} at a time."
        )

    def cell(cells, name, keep_spaces=False):
        position = index.get(name)
        if position is None or position >= len(cells):
            return ""
        value = cells[position]
        return (
            re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", value)
            if keep_spaces
            else _clean(value)
        )

    rows = []
    for number, cells in enumerate(body, start=1):
        row = Row(line=number)
        kind = cell(cells, "type").lower()
        if "type" in index and kind:
            for known, names in KINDS.items():
                if kind in names:
                    row.kind = known
                    break
            else:
                row.problems.append(
                    f"The type '{cell(cells, 'type')}' is not firewall or panorama."
                )
        elif "type" in index:
            row.warnings.append("No type: treated as a firewall.")
        host = cell(cells, "host")
        cleaned = re.sub(r"^[a-z]+://", "", host, flags=re.I).rstrip("/")
        if cleaned != host and cleaned:
            row.warnings.append(f"'{host}' was shortened to '{cleaned}'.")
            host = cleaned
        row.host = host
        row.name = cell(cells, "name")[:200]
        row.serial = cell(cells, "serial")[:100]
        row.model = cell(cells, "model")[:100]
        row.batch = cell(cells, "batch")[:120]
        row.user = cell(cells, "username")[:200]
        password = cell(cells, "password", keep_spaces=True)
        row.password = password if password.strip() else ""
        row.password_env = cell(cells, "password_env")[:101]
        _check(row)
        rows.append(row)
    return Parsed(rows, list(index), ignored)


def _check(row: Row) -> None:
    if not row.host:
        row.problems.append("There is no address.")
    elif not HOST_PATTERN.match(row.host):
        row.problems.append(f"'{row.host}' is not a valid address or name.")
    elif re.match(r"^[\w.\-]+:\d{1,5}$", row.host):
        row.problems.append(
            "An address with a port is not supported: enter the address only."
        )
    elif EXAMPLE_ADDRESS.match(row.host):
        row.problems.append(
            "This is an example address from the template: replace it or delete the row."
        )
    if row.serial and SPREADSHEET_NUMBER.match(row.serial):
        row.problems.append(
            f"The serial '{row.serial}' was changed by the spreadsheet. Format the column as Text and enter it again."
        )
    elif row.serial and not re.match(r"^[A-Za-z0-9\-]{6,25}$", row.serial):
        row.warnings.append(
            f"The serial '{row.serial}' does not look like a serial number."
        )
    if row.password and row.password_env:
        row.problems.append("Give either a password or a password_env, not both.")
    if row.password_env and not ENV_NAME_PATTERN.match(row.password_env):
        row.problems.append(
            f"'{row.password_env}' is not a valid environment variable name."
        )
    if row.batch and re.search(r"[\\/]", row.batch):
        row.problems.append("A batch name cannot contain / or \\.")


def _inventory_index(inventory: Inventory | None):
    """What the inventory holds: the kind of each address, the batches by kind, and where each serial is."""
    kinds: dict[str, str] = {}
    serials: dict[str, str] = {}
    batches = {FIREWALL: [], PANORAMA: []}
    if inventory is None:
        return kinds, serials, batches
    for entry in inventory.firewalls:
        kinds.setdefault(entry.host.lower(), FIREWALL)
        if entry.serial:
            serials.setdefault(entry.serial, entry.host)
    for entry in inventory.panoramas:
        kinds.setdefault(entry.host.lower(), PANORAMA)
        if entry.serial:
            serials.setdefault(entry.serial, entry.host)
    for kind, group in (
        (FIREWALL, inventory.batches),
        (PANORAMA, inventory.panorama_batches),
    ):
        for batch in group:
            batches[kind].append(batch.name)
            for entry in batch.host_entries():
                kinds.setdefault(entry.host.lower(), kind)
                if entry.serial:
                    serials.setdefault(entry.serial, entry.host)
    return kinds, serials, batches


def analyze(parsed: Parsed, inventory: Inventory | None) -> list[dict]:
    """What each row would do. A row is `new`, `exists` (already in the inventory), `duplicate` (listed before in the
    file) or `invalid`; only new and existing rows are imported."""
    kinds, serials, batches = _inventory_index(inventory)
    first_seen: dict[str, Row] = {}
    serial_seen: dict[str, Row] = {}
    batch_kind: dict[str, str] = {}
    out = []
    for row in parsed.rows:
        problems, warnings = list(row.problems), list(row.warnings)
        status, where = "new", ""
        key = row.host.lower()
        if not problems:
            earlier = first_seen.get(key)
            if earlier is not None:
                if earlier.kind != row.kind:
                    problems.append(
                        f"Listed as a {earlier.kind} on row {earlier.line} and as a {row.kind} here."
                    )
                else:
                    status = "duplicate"
                    row.duplicate_of = earlier.line
                    problems.append(
                        f"Same address as row {earlier.line}: this row is ignored."
                    )
            else:
                first_seen[key] = row
        if row.serial:
            other = serial_seen.get(row.serial)
            if other is not None and other.host.lower() != key:
                warnings.append(f"Same serial number as row {other.line}.")
            serial_seen.setdefault(row.serial, row)
        if not problems:
            have = kinds.get(key)
            if have and have != row.kind:
                problems.append(
                    f"Already in the inventory as a {have}, not a {row.kind}."
                )
            elif have:
                status, where = "exists", "its address"
            elif row.serial and row.serial in serials:
                status, where = (
                    "exists",
                    f"its serial number (as {serials[row.serial]})",
                )
        if row.batch and not problems:
            owner = batch_kind.setdefault(row.batch, row.kind)
            in_inventory = next(
                (k for k, names in batches.items() if row.batch in names), None
            )
            if owner != row.kind:
                problems.append(
                    f"The batch '{row.batch}' is used for firewalls and for Panoramas: a batch has one kind."
                )
            elif in_inventory and in_inventory != row.kind:
                problems.append(
                    f"A batch called '{row.batch}' already exists for the other kind of device."
                )
        invalid = bool(problems) and status != "duplicate"
        out.append(
            {
                "line": row.line,
                "kind": row.kind,
                "host": row.host,
                "name": row.name,
                "serial": row.serial,
                "model": row.model,
                "batch": row.batch,
                "user": row.user,
                "has_password": bool(row.password),
                "password_env": row.password_env,
                "status": "invalid" if invalid else status,
                "where": where,
                "problems": problems,
                "warnings": warnings,
            }
        )
    return out


def summarize(parsed: Parsed, rows: list[dict], inventory: Inventory | None) -> dict:
    _, _, batches = _inventory_index(inventory)
    counts = {"rows": len(rows)}
    for status in ("new", "exists", "duplicate", "invalid"):
        counts[status] = sum(1 for r in rows if r["status"] == status)
    usable = [r for r in rows if r["status"] in ("new", "exists")]
    kinds = {}
    for kind in (FIREWALL, PANORAMA):
        mine = [r for r in usable if r["kind"] == kind]
        kinds[kind] = {
            "rows": len(mine),
            "new": sum(1 for r in mine if r["status"] == "new"),
            "exists": sum(1 for r in mine if r["status"] == "exists"),
            "with_login": sum(
                1 for r in mine if r["user"] or r["has_password"] or r["password_env"]
            ),
            "file_batches": sorted({r["batch"] for r in mine if r["batch"]}),
            "without_batch": sum(1 for r in mine if not r["batch"]),
            "existing_batches": batches[kind],
        }
    return {
        "counts": counts,
        "kinds": kinds,
        "columns": parsed.columns,
        "ignored_columns": parsed.ignored,
        "inventory_exists": inventory is not None,
    }


# ----------------------------------------------------------------------------------------------------------------
# Writing
# ----------------------------------------------------------------------------------------------------------------


@dataclass
class GroupChoice:
    """What to do with the rows of one kind of device."""

    destination: str = "none"  # none | new | existing | file
    batch: str = ""  # the batch for `new` and `existing`
    logins: str = "file"  # file | none | same
    user: str = ""
    password: str = ""
    password_env: str = ""
    existing: str = "skip"  # skip | update | also_add


@dataclass
class ImportResult:
    added: list[Row] = field(default_factory=list)
    updated: list[Row] = field(default_factory=list)
    skipped: list[tuple[Row, str]] = field(default_factory=list)
    batches_created: list[str] = field(default_factory=list)
    backup: pathlib.Path | None = None


def _fw(row: Row) -> DiscoveredFirewall:
    return DiscoveredFirewall(
        serial=row.serial, ip=row.host, hostname=row.name, model=row.model
    )


def _login_keys(entry: CommentedMap, user: str, password: str, env: str) -> None:
    for key, value in (("user", user), ("password", password), ("password_env", env)):
        if value:
            entry[key] = value


def apply_import(
    path: pathlib.Path,
    parsed: Parsed,
    analysed: list[dict],
    choices: dict[str, GroupChoice],
) -> ImportResult:
    """Writes the usable rows. The file is left exactly as it was if anything goes wrong."""
    path = pathlib.Path(path)
    usable = {r["line"]: r for r in analysed if r["status"] in ("new", "exists")}
    rows = [r for r in parsed.rows if r.line in usable]
    if not rows:
        raise InventoryError("There is nothing to import: no row can be used.")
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
        raise InventoryError(f"{path} is not an inventory file")

    section = {FIREWALL: "firewalls", PANORAMA: "panoramas"}
    batch_key = {FIREWALL: "batches", PANORAMA: "panorama_batches"}
    existing_names = {
        b.get("name"): kind
        for kind, key in batch_key.items()
        for b in (data.get(key) or [])
    }
    # the choices must make sense before anything is written
    new_names: dict[str, str] = {}
    for kind in (FIREWALL, PANORAMA):
        choice = choices.get(kind, GroupChoice())
        if not any(r.kind == kind for r in rows):
            continue
        if choice.destination in ("new", "existing"):
            name = choice.batch.strip()
            if not name:
                raise InventoryError(
                    f"Choose a batch for the {kind}s, or a different destination."
                )
            if choice.destination == "new":
                if name in existing_names:
                    raise InventoryError(
                        f"A batch called '{name}' already exists. Choose it as an existing batch, or pick another name."
                    )
                if name in new_names:
                    raise InventoryError(
                        "Firewalls and Panoramas cannot go into batches with the same name."
                    )
                new_names[name] = kind
            elif existing_names.get(name) != kind:
                raise InventoryError(f"There is no batch of {kind}s called '{name}'.")
        if choice.logins == "same" and not (
            choice.user or choice.password or choice.password_env
        ):
            raise InventoryError(
                f"Enter the login to use for the {kind}s, or choose another way to handle logins."
            )
        if choice.password and choice.password_env:
            raise InventoryError("Give either a password or a password_env, not both.")
        if choice.password_env and not ENV_NAME_PATTERN.match(choice.password_env):
            raise InventoryError(
                f"'{choice.password_env}' is not a valid environment variable name."
            )

    result = ImportResult()
    entries = _doc_entries(data)

    def batch_of(kind: str, name: str, create_login: tuple | None):
        key = batch_key[kind]
        if data.get(key) is None:
            data[key] = CommentedSeq()
        batch = next((b for b in data[key] if b.get("name") == name), None)
        if batch is None:
            batch = CommentedMap()
            batch["name"] = name
            if create_login:
                _login_keys(batch, *create_login)
            batch["hosts"] = CommentedSeq()
            data[key].append(batch)
            result.batches_created.append(name)
        elif batch.get("hosts") is None:
            batch["hosts"] = CommentedSeq()
        return batch

    added_hosts: set[str] = set()
    for row in rows:
        kind = row.kind
        choice = choices.get(kind, GroupChoice())
        status = usable[row.line]["status"]
        fw = _fw(row)
        if choice.destination in ("new", "existing"):
            target = choice.batch.strip()
        elif choice.destination == "file":
            target = row.batch
        else:
            target = ""
        if status == "exists":
            if choice.existing == "skip":
                result.skipped.append((row, "already in the inventory (left as it is)"))
                continue
            matches = [
                e
                for e in entries
                if e[0].lower() == row.host.lower()
                or (row.serial and e[1] == row.serial)
            ]
            changed = False
            for _host, _serial, _in_batch, container, index in matches:
                changed = _fill_details(container, index, fw) or changed
            if changed:
                result.updated.append(row)
            else:
                result.skipped.append((row, "already in the inventory"))
            if choice.existing != "also_add" or not target:
                continue
            if any(
                e[0].lower() == row.host.lower() and e[2] == target for e in entries
            ):
                continue
        if row.host.lower() in {h for h, k in added_hosts if k == (target, kind)}:
            continue
        # the login of the device
        if choice.logins == "none":
            login = ("", "", "")
        elif choice.logins == "same" and not row.has_login:
            login = (choice.user, choice.password, choice.password_env)
        else:
            login = (row.user, row.password, row.password_env)
        same_on_batch = (
            choice.logins == "same"
            and choice.destination == "new"
            and target == choice.batch.strip()
        )
        entry = _new_entry(fw)
        if not (
            same_on_batch
            and login == (choice.user, choice.password, choice.password_env)
        ):
            _login_keys(entry, *login)
        if target:
            batch = batch_of(
                kind,
                target,
                (
                    (choice.user, choice.password, choice.password_env)
                    if same_on_batch
                    else None
                ),
            )
            batch["hosts"].append(entry)
        else:
            if data.get(section[kind]) is None:
                data[section[kind]] = CommentedSeq()
            data[section[kind]].append(entry)
        added_hosts.add((row.host.lower(), (target, kind)))
        result.added.append(row)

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
