"""YAML inventory support.

An inventory file lets each device (or group of devices) carry its own credentials, and lets groups of devices be
addressed by a single batch name at the command line. Example:

    panoramas:
      - host: panorama1.local
        user: user1
        password: PasswordA

    firewalls:
      - host: fw-standalone.local
        user: admin
        password_env: FW_STANDALONE_PASSWORD

    batches:
      - name: batch_firewalls_1
        user: user1
        password: PasswordC
        hosts:
          - 10.1.1.5
          - fw-edge-01.local
          - host: 10.1.1.7          # per-host override of the batch credentials
            password: PasswordD

Credential resolution for a device, first match wins per field (user and password are resolved independently):

    1. The device's own entry (a host override inside a batch, or a `firewalls`/`panoramas` entry)
    2. The batch's `user`/`password`, when the device was selected via that batch
    3. `--username`/`--password` or the UA_USERNAME/UA_PASSWORD environment variables
    4. An interactive prompt (asked once, then reused for every remaining device)
"""

import os
import pathlib
from dataclasses import dataclass
from typing import Callable

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from upgrade_assurance_cli.cli.utils import log, parse_file_to_devices


@dataclass(frozen=True)
class Credentials:
    user: str | None = None
    password: str | None = None

    def fill_from(self, other: "Credentials") -> "Credentials":
        return Credentials(
            user=self.user if self.user is not None else other.user,
            password=self.password if self.password is not None else other.password,
        )


class _CredentialFields(BaseModel):
    model_config = ConfigDict(extra="forbid", coerce_numbers_to_str=True)

    user: str | None = None
    password: str | None = None
    password_env: str | None = Field(
        default=None,
        description="Name of an environment variable holding the password, instead of storing it in the file",
    )

    @model_validator(mode="after")
    def _password_xor_password_env(self):
        if self.password is not None and self.password_env is not None:
            raise ValueError("Specify only one of 'password' or 'password_env'")
        return self

    def credentials(self) -> "Credentials":
        password = self.password
        if self.password_env is not None:
            password = os.environ.get(self.password_env)
            if password is None:
                log.warning(
                    f"Inventory references environment variable {self.password_env}, but it is not set"
                )
        return Credentials(user=self.user, password=password)


class HostEntry(_CredentialFields):
    host: str
    name: str | None = Field(
        default=None,
        description="Friendly name, normally the firewall's hostname. Shown next to the address in tables and "
        "progress. Filled in automatically when firewalls are discovered from Panorama.",
    )
    serial: str | None = Field(default=None, description="Serial number, for reference")
    model: str | None = Field(default=None, description="Hardware model, for reference")


class Batch(_CredentialFields):
    name: str
    hosts: list[HostEntry | str]

    def host_entries(self) -> list[HostEntry]:
        return [HostEntry(host=h) if isinstance(h, str) else h for h in self.hosts]


class Inventory(BaseModel):
    model_config = ConfigDict(extra="forbid")

    panoramas: list[HostEntry] = []
    firewalls: list[HostEntry] = []
    batches: list[Batch] = []
    panorama_batches: list[Batch] = Field(
        default=[],
        description="Batches of Panoramas, kept apart from the batches of firewalls. They are named and used the "
        "same way: a Panorama in one can have its own login, be checked, and be read from in Discover.",
    )

    def all_batches(self) -> list[Batch]:
        """The batches of firewalls, then the batches of Panoramas."""
        return [*self.batches, *self.panorama_batches]

    @model_validator(mode="after")
    def _unique_batch_names(self):
        names = [b.name for b in self.all_batches()]
        duplicates = {n for n in names if names.count(n) > 1}
        if duplicates:
            raise ValueError(f"Duplicate batch names: {', '.join(sorted(duplicates))}")
        return self

    def panorama_entries(self) -> list[HostEntry]:
        """Every Panorama: those in the `panoramas:` list and those in `panorama_batches:`."""
        entries = list(self.panoramas)
        seen = {e.host for e in entries}
        for batch in self.panorama_batches:
            for entry in batch.host_entries():
                if entry.host not in seen:
                    seen.add(entry.host)
                    entries.append(entry)
        return entries

    def is_panorama(self, host: str) -> bool:
        return any(p.host == host for p in self.panorama_entries())

    def host_names(self) -> dict[str, str]:
        """Maps each host to its friendly name (hostname), for those entries that have one."""
        entries = [*self.panoramas, *self.firewalls]
        for batch in self.all_batches():
            entries.extend(batch.host_entries())
        names: dict[str, str] = {}
        for entry in entries:
            if entry.name and entry.host not in names:
                names[entry.host] = entry.name
        return names

    def host_serials(self) -> dict[str, str]:
        """Maps each host to its serial number, for those entries that have one."""
        entries = [*self.panoramas, *self.firewalls]
        for batch in self.all_batches():
            entries.extend(batch.host_entries())
        serials: dict[str, str] = {}
        for entry in entries:
            if entry.serial and entry.host not in serials:
                serials[entry.host] = entry.serial
        return serials

    def get_batch(self, name: str) -> Batch | None:
        return next((b for b in self.all_batches() if b.name == name), None)

    def _host_index(
        self, include_batches: bool = True
    ) -> tuple[dict[str, Credentials], set[str]]:
        """Maps every host named in the inventory to its credentials.

        With `include_batches=False` only the standalone `panoramas:` and `firewalls:` entries count. That is what a
        batch may fall back on for a device that has no login of its own or from its batch: never another batch's
        login, which would silently hand one batch's password to the devices of another.

        Also returns the hosts that are listed more than once with different credentials. For those, the first
        entry wins when the host is targeted directly; selecting a batch by name always uses that batch's entry.
        """
        index: dict[str, Credentials] = {}
        conflicts: set[str] = set()

        def add(host: str, creds: Credentials):
            if creds == Credentials():
                return  # Nothing to say about this host, e.g. a batch entry that just references a Panorama
            if host in index and index[host] != creds:
                conflicts.add(host)
                return
            index.setdefault(host, creds)

        for entry in self.firewalls:
            add(entry.host, entry.credentials())
        for entry in self.panoramas:
            add(entry.host, entry.credentials())
        for batch in self.all_batches() if include_batches else []:
            batch_creds = batch.credentials()
            for entry in batch.host_entries():
                add(entry.host, entry.credentials().fill_from(batch_creds))
        return index, conflicts

    def lookup(self, host: str, index: dict | None = None) -> Credentials:
        """Returns the inventory credentials for a host, which may be partially or entirely empty."""
        index = self._host_index()[0] if index is None else index
        return index.get(host, Credentials())


@dataclass(frozen=True)
class ResolvedDevice:
    hostname: str
    username: str
    password: str
    name: str | None = (
        None  # friendly name (the firewall's hostname) from the inventory, if it has one
    )
    serial: str | None = None  # from the inventory, if it has one


class InventoryError(Exception):
    pass


DEFAULT_INVENTORY = "inventory.yaml"
INVENTORY_TEMPLATE = """\
# Upgrade Assurance inventory: your Panoramas, firewalls and batches, and their logins.
# This file is created for you and kept next to where you run the tool. It can hold passwords,
# so it is private (mode 600) and listed in .gitignore. Use password_env to keep a password out of it.
#
# Add to it from the web page (assurance-cli web) or the menu (assurance-cli), or write it by hand:
#
# panoramas:
#   - host: panorama1.example.com
#     user: admin
#     password_env: PANORAMA_PASSWORD
# batches:
#   - name: site-a
#     hosts:
#       - host: 10.1.1.5
#         user: admin
#         password_env: FW_PASSWORD
"""


def default_inventory_path(create: bool = False) -> pathlib.Path | None:
    """The inventory to use when none is named: UA_INVENTORY, else inventory.yaml (or .yml) in the folder the tool is
    run from. With `create`, an empty one is written there if there is none, so there is always a file to add to.
    """
    env = os.environ.get("UA_INVENTORY")
    for candidate in (env, DEFAULT_INVENTORY, "inventory.yml"):
        if candidate and pathlib.Path(candidate).exists():
            return pathlib.Path(candidate).resolve()
    if not create:
        return None
    path = pathlib.Path(env or DEFAULT_INVENTORY).expanduser().resolve()
    try:
        path.write_text(INVENTORY_TEMPLATE, encoding="utf-8")
        path.chmod(0o600)
        log.info(f"Created an empty inventory at {path}")
    except OSError as e:
        log.warning(f"Could not create an inventory at {path}: {e}")
        return None
    return path


def load_inventory(fp: pathlib.Path | None) -> Inventory | None:
    if not fp:
        return None
    try:
        with open(fp) as fh:
            data = yaml.safe_load(fh) or {}
        return Inventory(**data)
    except (OSError, yaml.YAMLError, TypeError, ValueError) as e:
        raise InventoryError(f"Could not load inventory file {fp}: {e}") from e


class CredentialPrompter:
    """Supplies fallback credentials, prompting only if (and when) they're actually needed, and only once."""

    def __init__(
        self,
        username: str | None,
        password: str | None,
        prompt: Callable[..., str],
    ):
        self._username = username
        self._password = password
        self._prompt = prompt

    @property
    def username(self) -> str:
        if self._username is None:
            self._username = self._prompt("username")
        return self._username

    @property
    def password(self) -> str:
        if self._password is None:
            self._password = self._prompt("password", hide_input=True)
        return self._password


def expand_targets(
    targets: list[str], inventory: Inventory | None, announce: bool = True
) -> list[tuple[str, Credentials]]:
    """Expands batch names and device files into (device, inventory credentials) pairs.

    Each target may be a batch name from the inventory, a path to a file of devices (one per line), or a device
    string (hostname or IP address). The credentials may be partially or entirely empty, and the
    result may contain duplicates. Never prompts.
    """
    index, conflicts = inventory._host_index() if inventory else ({}, set())
    # A batch's devices fall back on standalone entries only, never on another batch's login
    standalone, _ = (
        inventory._host_index(include_batches=False) if inventory else ({}, set())
    )
    candidates: list[tuple[str, Credentials]] = []

    for target in targets:
        batch = inventory.get_batch(target) if inventory else None
        if batch:
            batch_creds = batch.credentials()
            if announce:
                log.info(
                    f"Expanding batch '{batch.name}' to {len(batch.hosts)} devices"
                )
            for entry in batch.host_entries():
                creds = entry.credentials().fill_from(batch_creds)
                creds = creds.fill_from(inventory.lookup(entry.host, standalone))
                candidates.append((entry.host, creds))
            continue

        hosts = (
            parse_file_to_devices(pathlib.Path(target))
            if pathlib.Path(target).is_file()
            else [target]
        )
        for host in hosts:
            if announce and host in conflicts:
                log.warning(
                    f"{host} is listed more than once in the inventory with different credentials; using the "
                    f"first entry. Select the batch by name to use that batch's credentials."
                )
            creds = inventory.lookup(host, index) if inventory else Credentials()
            candidates.append((host, creds))
    return candidates


class KeyedPrompter:
    """Hands out one `CredentialPrompter` per key, so a login is asked for once per key: per batch, or per device."""

    def __init__(
        self,
        key_of: Callable[[str], str],
        make: Callable[[str], CredentialPrompter],
    ):
        self._key_of = key_of
        self._make = make
        self._by_key: dict[str, CredentialPrompter] = {}

    def for_device(self, host: str) -> CredentialPrompter:
        key = self._key_of(host)
        if key not in self._by_key:
            self._by_key[key] = self._make(key)
        return self._by_key[key]


def missing_logins(
    targets: list[str],
    inventory: Inventory | None,
    username: str | None = None,
    password: str | None = None,
    only: set[str] | None = None,
) -> dict[str, list[str]]:
    """Which devices will still need a username or password asked for, grouped by where they came from.

    The groups are batch names, "devices file" or "typed addresses". A username/password already supplied (on the
    command line or in the environment) covers devices that lack one in the inventory.
    With `only`, devices not in that set are ignored.
    """
    groups: dict[str, list[str]] = {}
    seen: set[str] = set()
    for target in targets:
        if inventory and inventory.get_batch(target):
            group = target
        elif pathlib.Path(target).is_file():
            group = "devices file"
        else:
            group = "typed addresses"
        for host, creds in expand_targets([target], inventory, announce=False):
            if not host or host in seen or (only is not None and host not in only):
                continue
            seen.add(host)
            if (creds.user is None and username is None) or (
                creds.password is None and password is None
            ):
                groups.setdefault(group, []).append(host)
    return groups


def resolve_devices(
    targets: list[str],
    inventory: Inventory | None,
    fallback: "CredentialPrompter | KeyedPrompter",
    only: set[str] | None = None,
) -> list[ResolvedDevice]:
    """Expands the targets into a de-duplicated list of devices with a username and password attached to each.

    Credentials missing from the inventory come from `fallback`: a `CredentialPrompter` asks at most once for all
    devices, a `KeyedPrompter` asks once per batch or once per device.
    With `only`, devices not in that set are left out (and never asked about).
    """
    candidates = expand_targets(targets, inventory)
    names = inventory.host_names() if inventory else {}
    serials = inventory.host_serials() if inventory else {}
    resolved: list[ResolvedDevice] = []
    seen: set[str] = set()
    for host, creds in candidates:
        if not host or host in seen or (only is not None and host not in only):
            continue
        seen.add(host)
        if inventory and creds == Credentials():
            log.info(f"{host} not found in inventory - using fallback credentials")
        asker = (
            fallback.for_device(host) if hasattr(fallback, "for_device") else fallback
        )
        resolved.append(
            ResolvedDevice(
                hostname=host,
                username=creds.user if creds.user is not None else asker.username,
                password=(
                    creds.password if creds.password is not None else asker.password
                ),
                name=names.get(host),
                serial=serials.get(host),
            )
        )
    return resolved
