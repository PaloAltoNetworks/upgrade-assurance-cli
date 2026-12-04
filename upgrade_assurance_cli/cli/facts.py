"""What the tool has learned from the devices themselves: their HA state, version and so on.

Facts are read from each device (never from a Panorama) by the connectivity check, and kept in a small file next to
the inventory (inventory.state.json for inventory.yaml). They are what lets a run be limited to, say, the passive
firewalls. The file is only a record of the last check: the inventory itself is not touched, and a fact is as old as
its `checked_at`. New kinds of facts can be added under a device without changing anything else.
"""

import datetime
import json
import os
import pathlib
import tempfile
import threading
from typing import Any

from upgrade_assurance_cli.cli.utils import log

# The groups a device falls into by its HA state. "unknown" means it has not been checked (or HA could not be read).
HA_ROLES = ("active", "passive", "standalone", "attention", "unknown")
HA_ROLE_LABELS = {
    "active": "Active",
    "passive": "Passive",
    "standalone": "Standalone",
    "attention": "Needs attention",
    "unknown": "Not checked",
}

_lock = threading.Lock()


def facts_path(inventory_path: pathlib.Path | str | None) -> pathlib.Path | None:
    """inventory.yaml -> inventory.state.json, next to it."""
    return (
        pathlib.Path(inventory_path).with_suffix(".state.json")
        if inventory_path
        else None
    )


def load_facts(path: pathlib.Path | None) -> dict[str, dict]:
    """Everything known, by device address. A missing or damaged file just means nothing is known."""
    if not path or not pathlib.Path(path).exists():
        return {}
    try:
        data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError) as e:
        log.warning(
            f"Could not read {path}: {e}. Device facts will be read again by the next check."
        )
        return {}


def save_facts(path: pathlib.Path | None, updates: dict[str, dict]):
    """Merges newly read facts into the file (a device's older facts that were not re-read are kept)."""
    if not path or not updates:
        return
    path = pathlib.Path(path)
    with _lock:
        facts = load_facts(path)
        for host, new in updates.items():
            facts[host] = {**facts.get(host, {}), **new}
        descriptor, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as fh:
                json.dump(facts, fh, indent=2, sort_keys=True)
            os.chmod(temp, 0o600)
            os.replace(temp, path)
        except Exception:
            if os.path.exists(temp):
                os.unlink(temp)
            raise


def now() -> str:
    return datetime.datetime.now(tz=datetime.UTC).isoformat(timespec="seconds")


_PROBLEM_STATES = (
    "non-functional",
    "suspended",
    "tentative",
    "initial",
    "unknown",
    "disabled",
    "inactive",
)


def role_of_state(state: str) -> str:
    """active / passive / attention, from a state like 'active', 'active-primary' (firewalls) or 'primary-active',
    'secondary-passive' (Panorama). Anything unhealthy, even 'primary-suspended', needs attention.
    """
    state = (state or "").lower()
    if not state or any(word in state for word in _PROBLEM_STATES):
        return "attention"
    if "passive" in state:
        return "passive"
    if "active" in state:
        return "active"
    return "attention"


def _find(node: Any, names: tuple[str, ...]) -> str | None:
    """The first value found under any of these keys, searching a nested answer. The layout of the device's answer
    differs a little between PAN-OS versions, so the tags are looked for rather than assumed at fixed places.
    """
    if isinstance(node, dict):
        for name in names:
            value = node.get(name)
            if isinstance(value, (str, int)) and str(value).strip():
                return str(value).strip()
        for value in node.values():
            found = _find(value, names)
            if found:
                return found
    elif isinstance(node, list):
        for value in node:
            found = _find(value, names)
            if found:
                return found
    return None


def _section(node: Any, name: str) -> dict:
    """The dict under `name`, wherever it sits in the answer. A firewall nests it in a `group`, a Panorama may not."""
    if isinstance(node, dict):
        if isinstance(node.get(name), dict):
            return node[name]
        for value in node.values():
            found = _section(value, name)
            if found:
                return found
    elif isinstance(node, list):
        for value in node:
            found = _section(value, name)
            if found:
                return found
    return {}


def _address(value: str | None) -> str | None:
    """'10.1.1.5/24' -> '10.1.1.5'"""
    return value.split("/")[0].strip() if value else None


_SERIAL = ("serial", "serial-num", "serial-number", "peer-serial")
_MGMT = (
    "mgmt-ip",
    "mgmt-ipv4",
    "management-ip",
    "mgmt-ip-address",
    "management-ipv4-address",
)
_HA1 = ("ha1-ipaddr", "ha1-ip", "ha1-ip-address")


def peering_details(everything: Any) -> dict:
    """Who a device is paired with, from `show high-availability all`: its group, and the serial and management
    address of itself and of its peer. Only what the device actually reported is filled in.
    """
    if isinstance(everything, dict) and isinstance(everything.get("result"), dict):
        everything = everything["result"]
    if not isinstance(everything, dict):
        return {}
    group = (
        everything.get("group")
        if isinstance(everything.get("group"), dict)
        else everything
    )
    local = _section(group, "local-info")
    peer = _section(group, "peer-info")
    link = _section(peer, "conn-ha1")
    details = {
        "group_id": _find(group, ("group-id", "id")),
        "serial": _find(local, _SERIAL),
        "mgmt_ip": _address(_find(local, _MGMT)),
        "ha1_ip": _address(_find(local, _HA1)),
        "peer_serial": _find(peer, _SERIAL),
        "peer_mgmt_ip": _address(_find(peer, _MGMT)),
        "peer_ha1_ip": _address(_find(peer, _HA1)),
        "peer_link_reason": _find(
            link, ("conn-desc", "conn-down-reason", "reason", "description")
        ),
    }
    return {k: v for k, v in details.items() if v}


def normalize_ha(result: Any, everything: Any = None) -> dict:
    """The output of `show high-availability state` (and optionally `... all`, for who the peer is), as a small dict
    that does not depend on the exact layout."""
    if isinstance(result, dict) and isinstance(result.get("result"), dict):
        result = result["result"]
    if not isinstance(result, dict):
        return {"enabled": None, "role": "unknown", "state": "unknown"}
    if str(result.get("enabled", "")).lower() != "yes":
        return {"enabled": False, "role": "standalone", "state": "standalone"}
    group = (
        result.get("group") if isinstance(result.get("group"), dict) else result
    )  # a Panorama's answer has no `group`
    local = _section(group, "local-info")
    peer = _section(group, "peer-info")
    link = _section(peer, "conn-ha1")
    state = str(local.get("state") or "unknown").lower()
    ha = {
        "enabled": True,
        "mode": _find(group, ("mode",)),
        "state": state,
        "role": role_of_state(state),
        "peer_state": str(peer.get("state") or "unknown").lower(),
        "peer_link": link.get("conn-status"),
        "sync": _find(group, ("running-sync",)),
    }
    # `state` alone may already say who the peer is; `all` says more
    ha.update(peering_details(result))
    ha.update(peering_details(everything))
    return ha


def read_ha(firewall) -> dict:
    """Asks the device itself for its HA state. Never raises: a device that can't answer is simply 'unknown'."""
    try:
        state = firewall.op_parser("show high-availability state")
        everything = None
        if isinstance(state, dict) and str(state.get("enabled", "")).lower() == "yes":
            try:  # for who the peer is; the state alone is enough if this is refused
                everything = firewall.op_parser("show high-availability all")
            except Exception:
                everything = None
        return normalize_ha(state, everything)
    except Exception as e:
        return {
            "enabled": None,
            "role": "unknown",
            "state": "unknown",
            "error": str(e)[:200],
        }


def ha_role(entry: dict | None) -> str:
    """The HA group of a device from its recorded facts."""
    ha = (entry or {}).get("ha")
    role = ha.get("role") if isinstance(ha, dict) else None
    return role if role in HA_ROLES else "unknown"


def ha_summary(ha: dict | None) -> str:
    """A short human sentence: 'HA active, peer passive', 'no HA'."""
    if not isinstance(ha, dict) or ha.get("enabled") is None:
        return ""
    if not ha["enabled"]:
        return "no HA"
    text = f"HA {ha.get('state', 'unknown')}"
    if ha.get("peer_state") and ha["peer_state"] != "unknown":
        text += f", peer {ha['peer_state']}"
    return text


def filter_devices(devices: list, facts: dict[str, dict], roles) -> tuple[list, int]:
    """The devices whose HA group is one of `roles`, and how many were left out. No roles means no filtering."""
    if not roles:
        return devices, 0
    kept = [d for d in devices if ha_role(facts.get(d.hostname)) in roles]
    return kept, len(devices) - len(kept)


def find_pairs(
    facts: dict[str, dict], serials: dict[str, str] | None = None
) -> dict[str, dict]:
    """Which devices are each other's HA peer, using only what the devices themselves reported.

    A device points at its peer by serial number or management address. The pair is `confirmed` when both devices
    point at each other, otherwise it is only `reported` by one side. A peer that is not in the inventory is still
    described (by serial or address), without a host. Returns {host: {"host", "serial", "mgmt_ip", "confirmed"}}.
    """
    serials = serials or {}
    own: dict[str, dict] = {}
    for host, entry in facts.items():
        ha = entry.get("ha") if isinstance(entry, dict) else None
        if isinstance(ha, dict) and ha.get("enabled"):
            own[host] = {
                "serial": ha.get("serial") or serials.get(host),
                "ips": {ip for ip in (host, ha.get("mgmt_ip")) if ip},
                "ha": ha,
            }
    pointing: dict[str, str] = {}
    for host, mine in own.items():
        ha = mine["ha"]
        for other, theirs in own.items():
            if other == host:
                continue
            same_serial = (
                ha.get("peer_serial") and ha["peer_serial"] == theirs["serial"]
            )
            same_address = (
                ha.get("peer_mgmt_ip") and ha["peer_mgmt_ip"] in theirs["ips"]
            )
            if same_serial or same_address:
                pointing[host] = other
                break
    pairs: dict[str, dict] = {}
    for host, other in pointing.items():
        pairs[host] = {
            "host": other,
            "serial": own[other]["serial"],
            "mgmt_ip": own[other]["ha"].get("mgmt_ip") or other,
            "confirmed": pointing.get(other) == host,
        }
    for host, mine in own.items():  # a peer that is not in the inventory
        ha = mine["ha"]
        if host not in pairs and (ha.get("peer_serial") or ha.get("peer_mgmt_ip")):
            pairs[host] = {
                "host": None,
                "serial": ha.get("peer_serial"),
                "mgmt_ip": ha.get("peer_mgmt_ip"),
                "confirmed": False,
            }
    return pairs
