"""The one place that decides what every file the tool saves is called, and reads such names back.

A name has six parts, always in this order, so files sort by type and read the same everywhere:

    <type>_<hostname>_<address>_<model>_<serial>_<time>.<extension>
    configuration_east-fw-01_10.20.1.11_PA-3220_007900000010001_20261211T153524Z.xml

* type: what the file is (`tech-support`, `device-state`, `configuration`, `snapshot`, `post-upgrade`, `readiness`,
  `readiness-report`, `capacity`, `capacity-report`, `command-output`);
* hostname, address, model, serial: who it is about. A part that is not known (yet) is written as `-`, so every name has
  the same shape and can be read back. The tool fills the parts in once it has connected to the device;
* time: when it was made, in UTC (`YYYYMMDDTHHMMSSZ`), so names mean the same in every time zone.

Names made by earlier versions (`<type>_<address>[_<serial>]_<epoch>.<extension>`) are still read.
"""

import dataclasses
import datetime
import pathlib
import re

TYPES = (
    "tech-support",
    "device-state",
    "configuration",
    "snapshot",
    "post-upgrade",
    "readiness",
    "readiness-report",
    "capacity",
    "capacity-report",
    "command-output",
)
# the type names earlier versions used
LEGACY_TYPES = {
    "tech_support": "tech-support",
    "tech_support_file": "tech-support",
    "device_state": "device-state",
    "snapshotr": "post-upgrade",
    "commands": "command-output",
}
UNKNOWN = "-"
TIME_FORMAT = "%Y%m%dT%H%M%SZ"

_TYPE = "|".join(sorted(map(re.escape, (*TYPES, *LEGACY_TYPES)), key=len, reverse=True))
_NEW = re.compile(
    rf"^(?P<type>{_TYPE})_(?P<name>[^_]+)_(?P<address>[^_]+)_(?P<model>[^_]+)_(?P<serial>[^_]+)"
    r"_(?P<time>\d{8}T\d{6}Z)(?P<ext>\.[A-Za-z0-9.]+)?$"
)
_OLD = re.compile(
    rf"^(?P<type>{_TYPE})_(?P<address>[^_]+)(?:_(?P<serial>[^_]+))?_(?P<epoch>\d{{9,11}})(?P<ext>\.[A-Za-z0-9.]+)?$"
)


@dataclasses.dataclass(frozen=True)
class Name:
    type: str
    address: str
    epoch: int
    name: str | None = None  # the hostname
    model: str | None = None
    serial: str | None = None
    extension: str = ""
    legacy: bool = False  # made by an earlier version


def clean(part: str | None) -> str:
    """A part of a name: letters, digits, dots and hyphens only (an IPv6 address gets hyphens for its colons)."""
    text = re.sub(r"[^0-9A-Za-z.\-]+", "-", str(part or "").strip()).strip("-")
    return text or UNKNOWN


def stamp(when: int | float | datetime.datetime | None = None) -> str:
    """A time as written in names: UTC, `YYYYMMDDTHHMMSSZ`. Now when none is given."""
    if isinstance(when, datetime.datetime):
        moment = when.astimezone(datetime.UTC)
    elif when is None:
        moment = datetime.datetime.now(tz=datetime.UTC)
    else:
        moment = datetime.datetime.fromtimestamp(int(when), tz=datetime.UTC)
    return moment.strftime(TIME_FORMAT)


def _epoch(text: str) -> int:
    return int(
        datetime.datetime.strptime(text, TIME_FORMAT)
        .replace(tzinfo=datetime.UTC)
        .timestamp()
    )


def build(
    type: str,
    address: str,
    *,
    name: str | None = None,
    model: str | None = None,
    serial: str | None = None,
    when=None,
    extension: str = ".json",
) -> str:
    """A file name of the standard form. `when` is a time (epoch or datetime) and is now when left out."""
    if type not in TYPES:
        raise ValueError(f"'{type}' is not a type of file the tool saves")
    parts = [type, *map(clean, (name, address, model, serial)), stamp(when)]
    return "_".join(parts) + extension


def build_group(type: str, label: str, when=None, extension: str = ".html") -> str:
    """The name of a file that covers many devices at once: `<type>_<label>_<time>.<extension>`."""
    return f"{type}_{clean(label)}_{stamp(when)}{extension}"


def parse(filename: str) -> Name | None:
    """The parts of a file name made by the tool, in the standard or an earlier form. None for any other name."""
    filename = pathlib.PurePath(str(filename)).name
    match = _NEW.match(filename)
    if match:
        known = lambda key: None if match[key] == UNKNOWN else match[key]  # noqa: E731
        return Name(
            type=LEGACY_TYPES.get(match["type"], match["type"]),
            address=match["address"],
            epoch=_epoch(match["time"]),
            name=known("name"),
            model=known("model"),
            serial=known("serial"),
            extension=match["ext"] or "",
        )
    match = _OLD.match(filename)
    if match:
        return Name(
            type=LEGACY_TYPES.get(match["type"], match["type"]),
            address=match["address"],
            epoch=int(match["epoch"]),
            serial=match["serial"],
            extension=match["ext"] or "",
            legacy=True,
        )
    return None


def retype(filename: str, type: str, extension: str | None = None) -> str:
    """The same name as another kind of file: a snapshot's name as its post-upgrade result's name."""
    found = parse(filename)
    if found is None:
        raise ValueError(f"'{filename}' is not a file name made by the tool")
    return build(
        type,
        found.address,
        name=found.name,
        model=found.model,
        serial=found.serial,
        when=found.epoch,
        extension=found.extension if extension is None else extension,
    )


def fill(path, *, name=None, model=None, serial=None) -> pathlib.Path:
    """The path with the parts that were not known when its name was made filled in. Known parts stay as they are."""
    path = pathlib.Path(path)
    found = parse(path.name)
    if found is None or found.legacy:
        return path
    return path.with_name(
        build(
            found.type,
            found.address,
            name=found.name or name,
            model=found.model or model,
            serial=found.serial or serial,
            when=found.epoch,
            extension=found.extension,
        )
    )


def identity(firewall) -> dict:
    """The device's hostname, model and serial number from one `show system info`. Never raises: what it cannot read
    is left out."""
    try:
        info = firewall.op_parser("show system info").get("system") or {}
    except Exception:
        return {}
    return {
        key: str(info[source])
        for key, source in (
            ("name", "hostname"),
            ("model", "model"),
            ("serial", "serial"),
        )
        if info.get(source)
    }


def fill_from_device(path, firewall) -> pathlib.Path:
    """`fill`, with what the connected device says about itself."""
    path = pathlib.Path(path)
    found = parse(path.name)
    if (
        found is None
        or found.legacy
        or not (None in (found.name, found.model, found.serial))
    ):
        return path
    return fill(path, **identity(firewall))
