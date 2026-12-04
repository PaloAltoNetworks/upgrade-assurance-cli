"""The snapshot of a Panorama, and its comparison with a later one.

The library that takes the snapshot of a firewall does not know Panorama, so a Panorama's is taken here, with the
same file layout: each item is `{"state", "status", "reason", "snapshot": {entry: {property: value}}}`. A comparison
uses the library's own, so its results look like a firewall's and are shown the same way.

What a Panorama snapshot holds:

* the managed firewalls and whether each is connected (`show devices all`),
* the policy and template synchronization of each (`show devices all`),
* the log collectors and their health (`show log-collector-group all`),
* the Panorama's own HA state (`show high-availability state`),
* its licenses (`request license info`).
"""

from panos_upgrade_assurance.snapshot_compare import SnapshotCompare

# the items only a Panorama has; `license` is the firewall's own item, taken the same way
PANORAMA_ONLY = ("pano_devices", "pano_sync", "pano_log_collectors", "pano_ha")
PANORAMA_ITEMS = (*PANORAMA_ONLY, "license")

LOG_COLLECTOR_FIELDS = (
    "host-name",
    "connected",
    "config-status",
    "interlc-status",
    "logd",
    "vldmgr",
    "vlds",
    "es",
    "searchengine-status",
)


def _text(value) -> str:
    if isinstance(
        value, list
    ):  # a field the device repeats: the first is the current one
        value = value[0] if value else ""
    return "" if value is None or isinstance(value, dict) else str(value).strip()


def _entries(node, key: str) -> list[dict]:
    """The `entry` elements under `node[key]`, as a list (the parser gives one entry as a dict)."""
    found = ((node or {}).get(key) or {}) if isinstance(node, dict) else {}
    entries = found.get("entry") if isinstance(found, dict) else None
    if entries is None:
        return []
    return [
        e
        for e in (entries if isinstance(entries, list) else [entries])
        if isinstance(e, dict)
    ]


def managed_devices(proxy) -> dict:
    out = {}
    for entry in _entries(proxy.op_parser("show devices all"), "devices"):
        serial = _text(entry.get("serial")) or _text(entry.get("@name"))
        out[serial] = {
            "hostname": _text(entry.get("hostname")),
            "ip-address": _text(entry.get("ip-address")),
            "model": _text(entry.get("model")),
            "sw-version": _text(entry.get("sw-version")),
            "connected": _text(entry.get("connected")),
        }
    return out


def device_sync(proxy) -> dict:
    out = {}
    for entry in _entries(proxy.op_parser("show devices all"), "devices"):
        serial = _text(entry.get("serial")) or _text(entry.get("@name"))
        policy = [
            _text(v.get("shared-policy-status"))
            for v in _entries(entry, "vsys")
            if _text(v.get("shared-policy-status"))
        ]
        out[serial] = {
            "hostname": _text(entry.get("hostname")),
            "shared-policy-status": ", ".join(policy),
            "template-status": _text(entry.get("template-status")),
        }
    return out


def log_collectors(proxy) -> dict:
    out = {}
    for group in _entries(
        proxy.op_parser("show log-collector-group all"), "log-collector-group"
    ):
        for entry in _entries(group, "log-collector"):
            serial = _text(entry.get("serial")) or _text(entry.get("@name"))
            out[serial] = {"group": _text(group.get("@name"))} | {
                field: _text(entry.get(field)) for field in LOG_COLLECTOR_FIELDS
            }
    return out


def panorama_ha(proxy) -> dict:
    answer = proxy.op_parser("show high-availability state") or {}
    local = answer.get("local-info") or {}
    peer = answer.get("peer-info") or {}
    return {
        "this Panorama": {
            "enabled": _text(answer.get("enabled")),
            "state": _text(local.get("state")),
            "peer-state": _text(peer.get("state")),
            "peer-connection": _text(peer.get("conn-status")),
            "running-sync": _text(answer.get("running-sync")),
        }
    }


def licenses(proxy) -> dict:
    out = {}
    for entry in _entries(proxy.op_parser("request license info"), "licenses"):
        feature = _text(entry.get("feature"))
        if feature:
            out[feature] = {
                "feature": feature,
                "description": _text(entry.get("description")),
                "serial": _text(entry.get("serial")),
                "issued": _text(entry.get("issued")),
                "expires": _text(entry.get("expires")),
                "expired": _text(entry.get("expired")),
            }
    return out


READERS = {
    "pano_devices": managed_devices,
    "pano_sync": device_sync,
    "pano_log_collectors": log_collectors,
    "pano_ha": panorama_ha,
    "license": licenses,
}


def capture(proxy, names=None) -> dict:
    """The snapshot of a Panorama: each item asked for (all of them by default), in the library's layout. An item the
    Panorama cannot give says why instead of stopping the others."""
    wanted = [n for n in (names or PANORAMA_ITEMS) if n in READERS]
    result = {}
    for name in wanted:
        try:
            result[name] = {
                "state": True,
                "status": "SUCCESS",
                "reason": "",
                "snapshot": READERS[name](proxy),
            }
        except Exception as e:
            result[name] = {
                "state": False,
                "status": "ERROR",
                "reason": str(e),
                "snapshot": None,
            }
    return result


def is_panorama_snapshot(data) -> bool:
    """Whether a saved snapshot is a Panorama's: it holds an item only a Panorama has."""
    return isinstance(data, dict) and any(name in data for name in PANORAMA_ONLY)


class PanoramaSnapshotCompare(SnapshotCompare):
    """The library's comparison, which also knows the items of a Panorama."""

    def __init__(self, left_snapshot, right_snapshot) -> None:
        super().__init__(left_snapshot, right_snapshot)
        for name in PANORAMA_ONLY:
            self._functions_mapping[name] = self.compare_type_generic
