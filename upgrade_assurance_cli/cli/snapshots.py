"""What a snapshot can hold, and how a snapshot is compared with a later one.

A snapshot records the state of a firewall (routes, interfaces, licenses, ...) before an upgrade. After the upgrade a
second snapshot of the same items is compared with it, item by item, to show what changed. The items come from the
`panos-upgrade-assurance` library; this module describes them for the web page and turns the choices made there into
the library's configuration.
"""

import json
import pathlib

# name, label, what it is, the command it reads, whether it is in the standard snapshot and how it is compared by default.
# Comparison options (the library's own): `properties` (the fields to compare; a name with ! in front leaves it out),
# `count_change_threshold` (the % change in the number of entries still accepted) and, for the session statistics,
# `thresholds` (a % per counter).
CATALOG: list[dict] = [
    {"name": "nics", "label": "Interfaces", "reads": "show interface hardware", "default_on": True,
     "description": "The hardware interfaces and their state.",
     "compare": {"count_change_threshold": 10}},
    {"name": "routes", "label": "Routing table", "reads": "show routing route", "default_on": True,
     "description": "The routes of every virtual router.",
     "compare": {"properties": ["!flags"], "count_change_threshold": 10}},
    {"name": "bgp_peers", "label": "BGP peers", "reads": "show routing protocol bgp peer", "default_on": True,
     "description": "The BGP peers and their state.",
     "compare": {"properties": ["status"]}},
    {"name": "license", "label": "Licenses", "reads": "request license info", "default_on": True,
     "description": "Every license and when it expires.",
     "compare": {"properties": ["!serial"]}},
    {"name": "arp_table", "label": "ARP table", "reads": "show arp all", "default_on": True,
     "description": "The ARP entries of every interface.",
     "compare": {"properties": ["!ttl"], "count_change_threshold": 10}},
    {"name": "session_stats", "label": "Session statistics", "reads": "show session info", "default_on": True,
     "description": "The session counters: maximum, active, TCP, UDP and others.",
     "compare": {"thresholds": [{"num-max": 10}, {"num-tcp": 10}]}},
    {"name": "ip_sec_tunnels", "label": "IPsec tunnels", "reads": "show running tunnel flow all", "default_on": True,
     "description": "The IPsec tunnels and their state.",
     "compare": {"properties": ["state"]}},
    {"name": "content_version", "label": "Content version", "reads": "show system info", "default_on": False,
     "description": "The installed content release.", "compare": {}},
    {"name": "fib_routes", "label": "Forwarding table (FIB)", "reads": "show routing fib", "default_on": False,
     "description": "The forwarding information base.",
     "compare": {"properties": ["!flags"], "count_change_threshold": 10}},
    {"name": "mtu", "label": "Interface MTU", "reads": "the MTU of every interface", "default_on": False,
     "description": "The MTU of each interface.", "compare": {},
     "param": {"key": "include_subinterfaces", "label": "Include subinterfaces", "default": False}},
    {"name": "global_jumbo_frame", "label": "Jumbo frames", "reads": "show system setting jumbo-frame", "default_on": False,
     "description": "The global jumbo-frame setting.", "compare": {}},
    {"name": "are_routes", "label": "Advanced routing: routes", "reads": "show advanced-routing route", "default_on": False,
     "description": "The routes of the Advanced Routing Engine, for firewalls that use it.",
     "compare": {"properties": ["!uptime", "!internalNextHopNum"], "count_change_threshold": 10}},
    {"name": "are_fib_routes", "label": "Advanced routing: forwarding table", "reads": "show advanced-routing fib", "default_on": False,
     "description": "The forwarding table of the Advanced Routing Engine.",
     "compare": {"properties": ["!flags"], "count_change_threshold": 10}},
]  # fmt: skip
# What a Panorama's snapshot holds (taken by panorama_snapshot, not by the library). Its licenses are the firewall's item.
PANORAMA_CATALOG: list[dict] = [
    {"name": "pano_devices", "label": "Managed firewalls", "reads": "show devices all", "default_on": True,
     "description": "Every firewall the Panorama manages, and whether each is connected or disconnected.",
     "compare": {"properties": ["connected"]}},
    {"name": "pano_sync", "label": "Policy and template sync", "reads": "show devices all", "default_on": True,
     "description": "Whether the policy and the templates of each managed firewall are in sync with the Panorama.",
     "compare": {"properties": ["shared-policy-status", "template-status"]}},
    {"name": "pano_log_collectors", "label": "Log collectors", "reads": "show log-collector-group all", "default_on": True,
     "description": "The log collectors, whether they are connected and in sync, and the health of their services.",
     "compare": {"properties": ["connected", "config-status", "interlc-status", "logd", "vldmgr", "vlds", "es", "searchengine-status"]}},
    {"name": "pano_ha", "label": "Panorama HA", "reads": "show high-availability state", "default_on": True,
     "description": "The HA state of this Panorama and its peer, and whether the configuration is synchronized.",
     "compare": {"properties": ["enabled", "state", "peer-state", "running-sync"]}},
]  # fmt: skip
PANORAMA_ITEM_NAMES = [*(i["name"] for i in PANORAMA_CATALOG), "license"]
ALL_CATALOG = [*CATALOG, *PANORAMA_CATALOG]
BY_NAME = {item["name"]: item for item in ALL_CATALOG}
DEFAULT_ITEMS = [item["name"] for item in CATALOG if item["default_on"]]


class SnapshotChoiceError(Exception):
    """A choice that cannot be used (an unknown item, a threshold out of range)."""


def _items(raw) -> list[str]:
    if raw is None:
        return list(DEFAULT_ITEMS)
    if not isinstance(raw, list) or not raw:
        raise SnapshotChoiceError("Choose at least one item")
    names = []
    for entry in raw:
        name = entry.get("name") if isinstance(entry, dict) else entry
        if name not in BY_NAME:
            raise SnapshotChoiceError(f"There is no snapshot item called '{name}'")
        if name not in names:
            names.append(name)
    return names


def params_of(raw) -> dict[str, dict]:
    """The settings of the items taken (only the MTU has one), from a list of {"name", "params"}."""
    found: dict[str, dict] = {}
    for entry in raw or []:
        if isinstance(entry, dict) and entry.get("name") == "mtu":
            if (entry.get("params") or {}).get("include_subinterfaces") is True:
                found["mtu"] = {"include_subinterfaces": True}
    return found


def compare_options(name: str, raw) -> dict:
    """The comparison options of one item: what was asked for, checked, or the item's defaults when nothing was."""
    spec = BY_NAME[name]
    if not isinstance(raw, dict) or not raw:
        return json.loads(json.dumps(spec["compare"]))
    options: dict = {}
    if "properties" in raw and raw["properties"] not in (None, []):
        props = raw["properties"]
        if not isinstance(props, list) or not all(
            isinstance(p, str) and 0 < len(p.strip()) <= 100 for p in props
        ):
            raise SnapshotChoiceError(
                f"The properties of '{spec['label']}' are not valid"
            )
        options["properties"] = [p.strip() for p in props]
    if raw.get("count_change_threshold") not in (None, ""):
        try:
            value = float(raw["count_change_threshold"])
        except (TypeError, ValueError):
            raise SnapshotChoiceError(
                f"The accepted change in count of '{spec['label']}' must be a number"
            ) from None
        if not 0 <= value <= 100:
            raise SnapshotChoiceError(
                f"The accepted change in count of '{spec['label']}' must be between 0 and 100"
            )
        options["count_change_threshold"] = int(value) if value == int(value) else value
    if raw.get("thresholds") not in (None, []):
        thresholds = raw["thresholds"]
        if name != "session_stats" or not isinstance(thresholds, list):
            raise SnapshotChoiceError(f"'{spec['label']}' has no thresholds")
        cleaned = []
        for entry in thresholds:
            if not isinstance(entry, dict) or len(entry) != 1:
                raise SnapshotChoiceError("A threshold is a counter and a percentage")
            ((counter, percent),) = entry.items()
            try:
                percent = float(percent)
            except (TypeError, ValueError):
                raise SnapshotChoiceError(
                    f"The threshold of {counter} must be a number"
                ) from None
            if (
                not isinstance(counter, str)
                or not counter.strip()
                or not 0 <= percent <= 100
            ):
                raise SnapshotChoiceError(
                    f"The threshold of {counter} must be between 0 and 100"
                )
            cleaned.append(
                {counter.strip(): int(percent) if percent == int(percent) else percent}
            )
        options["thresholds"] = cleaned
    return options


def snapshot_config(raw_items) -> list:
    """The library's list for taking a snapshot: the items chosen (the standard ones when nothing was chosen)."""
    names = _items(raw_items)
    params = params_of(raw_items)
    return [{n: params[n]} if n in params else n for n in names]


def comparison_config(names: list[str], options: dict | None) -> list:
    """The library's list for comparing two snapshots: each of `names` with its options (or the item's defaults)."""
    options = options if isinstance(options, dict) else {}
    config = []
    for name in names:
        chosen = compare_options(name, options.get(name))
        config.append({name: chosen} if chosen else name)
    return config


def items_in(snapshot_file: pathlib.Path) -> list[str]:
    """The items a saved snapshot holds: the ones that were collected, not the ones that came back empty."""
    try:
        data = json.loads(pathlib.Path(snapshot_file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    return [
        k
        for k, v in data.items()
        if k in BY_NAME and isinstance(v, dict) and v.get("snapshot") is not None
    ]


def mtu_includes_subinterfaces(snapshot_file: pathlib.Path) -> bool:
    """Whether a saved snapshot's MTU item was taken with the subinterfaces (their names have a dot)."""
    try:
        data = json.loads(pathlib.Path(snapshot_file).read_text(encoding="utf-8"))
        return any(
            "." in str(k) for k in ((data.get("mtu") or {}).get("snapshot") or {})
        )
    except (OSError, ValueError, AttributeError):
        return False


def view() -> dict:
    return {
        "items": CATALOG,
        "default_items": DEFAULT_ITEMS,
        "panorama_items": [BY_NAME[n] for n in PANORAMA_ITEM_NAMES],
    }


def split_items(names: list[str]) -> tuple[list[str], list[str]]:
    """The items of a list that are a firewall's and those that are a Panorama's. `license` is both."""
    firewall = [
        n
        for n in names
        if n not in ("pano_devices", "pano_sync", "pano_log_collectors", "pano_ha")
    ]
    panorama = [n for n in names if n in PANORAMA_ITEM_NAMES]
    return firewall, panorama


# ----------------------------------------------------------------------------------------------------------------
# Reading a comparison back: the numbers before and after
# ----------------------------------------------------------------------------------------------------------------


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _plain(value) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, default=str, separators=(",", ":"))[:300]
    return "" if value is None else str(value)


def flatten_changes(changed_raw, entry: str = "", limit: int = 5000) -> list[dict]:
    """The changed values of a comparison as rows: which entry, which property, its value before and after."""
    rows: list[dict] = []

    def walk(node, path: list[str]):
        if len(rows) >= limit or not isinstance(node, dict):
            return
        if "left_snap" in node and "right_snap" in node:
            rows.append(
                {
                    "entry": path[0] if len(path) > 1 else entry,
                    "property": "/".join(path[1:] if len(path) > 1 else path),
                    "before": _plain(node["left_snap"]),
                    "after": _plain(node["right_snap"]),
                }
            )
            return
        for key, value in node.items():
            if key in ("passed", "missing", "added") and not isinstance(value, dict):
                continue
            if (
                key in ("changed",)
                and isinstance(value, dict)
                and "changed_raw" in value
            ):
                walk(value["changed_raw"], path)
            elif key == "changed_raw":
                walk(value, path)
            elif key in ("missing", "added"):
                continue
            else:
                walk(value, path + [str(key)])

    walk(changed_raw or {}, [])
    return rows


def entries_of(name: str, snapshot) -> dict:
    """The entries of an item's snapshot, by name. The IPsec tunnels come in groups, which are flattened."""
    if not isinstance(snapshot, dict):
        return {}
    if name == "ip_sec_tunnels":
        flat = {}
        for group, tunnels in snapshot.items():
            if isinstance(tunnels, dict):
                for tunnel, data in tunnels.items():
                    flat[f"{group}/{tunnel}"] = (
                        data if isinstance(data, dict) else {"value": data}
                    )
        return flat
    return snapshot


STATE_FIELD = {
    "bgp_peers": "status",
    "ip_sec_tunnels": "state",
    "pano_devices": "connected",
    "pano_sync": "shared-policy-status",
    "pano_log_collectors": "connected",
    "pano_ha": "state",
}
# how a state is worded where the numbers of a comparison are shown
STATE_LABELS = {
    "pano_devices": {"yes": "connected", "no": "disconnected"},
    "pano_log_collectors": {"yes": "connected", "no": "disconnected"},
    "pano_sync": {"": "not reported"},
}
STATS_ITEMS = (
    "bgp_peers",
    "ip_sec_tunnels",
    "session_stats",
)  # the items whose numbers are shown in full


def describe(name: str, left, right, limit: int = 200) -> dict:
    """What the two snapshots hold for one item, in numbers: the entries, the states and the counters."""
    out: dict = {}
    before, after = entries_of(name, left), entries_of(name, right)
    if name != "session_stats":
        out["before_count"], out["after_count"] = len(before), len(after)
    field = STATE_FIELD.get(name)
    if field:
        states: dict[str, list[int]] = {}
        for side, data in enumerate((before, after)):
            for entry in data.values():
                state = (
                    str(entry.get(field, "unknown"))
                    if isinstance(entry, dict)
                    else "unknown"
                )
                state = STATE_LABELS.get(name, {}).get(state, state)
                states.setdefault(state, [0, 0])[side] += 1
        out["states"] = {k: v for k, v in sorted(states.items())}
    if name == "session_stats":
        rows = []
        for key in sorted(set(before) | set(after)):
            a, b = _number(before.get(key)), _number(after.get(key))
            if a is None and b is None:
                continue
            change = (
                round((b - a) / a * 100, 1)
                if a not in (None, 0) and b is not None
                else None
            )
            rows.append(
                {
                    "entry": "",
                    "property": key,
                    "before": _plain(before.get(key)),
                    "after": _plain(after.get(key)),
                    "change": change,
                    "differs": a != b,
                }
            )
        out["stats"] = sorted(rows, key=lambda r: (not r["differs"], r["property"]))[
            :limit
        ]
    elif name in STATE_FIELD and name.startswith("pano_"):
        # a Panorama's items: for each firewall, collector or peer, the state of what is compared, before and now
        wording = STATE_LABELS.get(name, {})
        shown = BY_NAME[name]["compare"].get("properties", [])
        rows = []
        for key in sorted(set(before) | set(after)):
            old, new = before.get(key) or {}, after.get(key) or {}
            label = (
                old.get("hostname")
                or new.get("hostname")
                or old.get("host-name")
                or new.get("host-name")
                or key
            )
            for prop in shown:
                a, b = old.get(prop), new.get(prop)
                rows.append(
                    {
                        "entry": f"{label} ({key})" if label != key else key,
                        "property": prop,
                        "before": (
                            wording.get(_plain(a), _plain(a))
                            if prop == field
                            else _plain(a)
                        ),
                        "after": (
                            wording.get(_plain(b), _plain(b))
                            if prop == field
                            else _plain(b)
                        ),
                        "differs": a != b,
                        "change": None,
                    }
                )
        out["stats"] = sorted(
            rows, key=lambda r: (not r["differs"], r["entry"], r["property"])
        )[:limit]
    elif name in ("bgp_peers", "ip_sec_tunnels"):
        rows = []
        for key in sorted(set(before) | set(after)):
            old, new = before.get(key) or {}, after.get(key) or {}
            for prop in sorted(set(old) | set(new)):
                a, b = old.get(prop), new.get(prop)
                if _number(a) is None and _number(b) is None and prop != field:
                    continue  # the numbers, and the state
                rows.append(
                    {
                        "entry": key,
                        "property": prop,
                        "before": _plain(a),
                        "after": _plain(b),
                        "differs": a != b,
                        "change": (
                            round((_number(b) - _number(a)) / _number(a) * 100, 1)
                            if _number(a) not in (None, 0) and _number(b) is not None
                            else None
                        ),
                    }
                )
        out["stats"] = sorted(
            rows, key=lambda r: (not r["differs"], r["entry"], r["property"])
        )[:limit]
    return out
