"""The made-up estate of the demo: a production-like set of firewalls and Panoramas, and what they would hold.

`assurance-cli web --demo` starts with two maintenance windows already under way: one for firewalls (mixed platforms and
HA states) and one for a Panorama HA pair. Their devices are at different points of the upgrade path, so everything can
be shown: a step that is done, a step to run (and watch fill its progress bars), and a post-upgrade comparison that
finds what went missing: a route, a BGP peer, sessions.

Everything is made up and deterministic: the same device always holds the same routes, so a demo is repeatable. The
files are written in the real formats and read by the real code, so the pages show what they would show for real.
"""

import dataclasses
import datetime
import io
import ipaddress
import json
import math
import pathlib
import random
import tarfile

from upgrade_assurance_cli.cli import filenames

TARGET_VERSION = "12.1.10-h7"
FIREWALL_WINDOW = "Wave 1 - firewalls to 12.1.10-h7"
PANORAMA_WINDOW = "Panorama upgrade to 12.1.10-h7"


@dataclasses.dataclass(frozen=True)
class Device:
    host: str
    name: str
    model: str
    version: str  # what it runs now
    role: str  # active, passive, standalone or attention (an HA pair that needs a look)
    batch: str
    stage: str = (
        ""  # how far its window has got: A done, B waiting for the upgrade, C partly, D not started
    )
    kind: str = "firewall"  # or panorama
    site: str = "branch"  # dc, hq, regional, branch or cloud: how big its tables are
    mode: str = "Active-Passive"
    peer: str = ""

    @property
    def serial(self) -> str:
        return (
            "0079" + "".join(c for c in self.host if c.isdigit()).rjust(11, "0")[-11:]
        )

    @property
    def vm(self) -> bool:
        return self.model == "PA-VM"

    @property
    def panorama(self) -> bool:
        return self.kind == "panorama"


def _fw(host, name, model, version, role, batch, stage, site, **more) -> Device:
    return Device(
        host, name, model, version, role, batch, stage, "firewall", site, **more
    )


# fmt: off
FIREWALLS = [  # the firewalls of the first window
    _fw("10.20.5.51", "dc-core-01", "PA-5450", "11.0.4-h2", "active", "dc-core", "B", "dc", peer="10.20.5.52"),
    _fw("10.20.5.52", "dc-core-02", "PA-5450", "12.1.10-h7", "passive", "dc-core", "A", "dc", peer="10.20.5.51"),
    _fw("10.20.6.61", "dc-edge-01", "PA-5430", "10.2.9-h1", "active", "dc-core", "C", "dc", peer="10.20.6.62"),
    _fw("10.20.6.62", "dc-edge-02", "PA-5430", "10.2.9-h1", "attention", "dc-core", "C", "dc", peer="10.20.6.61"),
    _fw("10.20.7.71", "hq-fw-01", "PA-3430", "11.0.6", "active", "hq", "B", "hq", mode="Active-Active", peer="10.20.7.72"),
    _fw("10.20.7.72", "hq-fw-02", "PA-3430", "11.0.6", "active", "hq", "B", "hq", mode="Active-Active", peer="10.20.7.71"),
    _fw("10.20.1.11", "east-fw-01", "PA-3220", "10.2.10", "active", "east-region", "B", "regional", peer="10.20.1.12"),
    _fw("10.20.1.12", "east-fw-02", "PA-3220", "12.1.10-h7", "passive", "east-region", "A", "regional", peer="10.20.1.11"),
    _fw("10.20.3.31", "branch-a", "PA-440", "12.1.10-h7", "standalone", "branches", "A", "branch"),
    _fw("10.20.3.33", "branch-c", "PA-1410", "10.2.9-h1", "standalone", "branches", "C", "branch"),
    _fw("10.20.3.34", "branch-d", "PA-460", "11.0.4-h2", "standalone", "branches", "D", "branch"),
    _fw("10.20.8.81", "aws-vm-01", "PA-VM", "11.0.6", "active", "cloud", "B", "cloud", peer="10.20.8.82"),
    _fw("10.20.8.82", "aws-vm-02", "PA-VM", "12.1.10-h7", "passive", "cloud", "A", "cloud", peer="10.20.8.81"),
    _fw("10.20.8.83", "azure-vm-01", "PA-VM", "10.2.10", "standalone", "cloud", "D", "cloud"),
]
OTHERS = [  # in the inventory but not in a window: one cannot be logged in to, to show how a failure looks
    _fw("10.20.1.13", "east-fw-03", "PA-3220", "10.2.7", "standalone", "east-region", "", "regional"),
    _fw("10.20.1.14", "east-fw-04", "PA-440", "10.2.9-h1", "standalone", "east-region", "", "branch"),
    _fw("10.20.3.32", "edge-branch-b", "PA-460", "11.0.3", "standalone", "edge-sites", "", "branch"),
    _fw("10.20.3.35", "edge-branch-e", "PA-440", "10.2.9-h1", "standalone", "edge-sites", "", "branch"),
]
PANORAMAS = [
    Device("10.20.0.1", "pano-hq-01", "M-600", "11.0.6", "active", "hq-panoramas", "B", "panorama", "dc",
           mode="Active-Passive", peer="10.20.0.2"),
    Device("10.20.0.2", "pano-hq-02", "M-600", "12.1.10-h7", "passive", "hq-panoramas", "A", "panorama", "dc",
           mode="Active-Passive", peer="10.20.0.1"),
]  # fmt: skip
BY_HOST = {d.host: d for d in (*FIREWALLS, *OTHERS, *PANORAMAS)}

# what goes missing or changes after the upgrade of a device, when its snapshot is taken again: the comparison finds it
PROBLEMS = {
    "10.20.1.12": {"routes_lost": 1},  # east-fw-02: an OSPF route did not come back
    "10.20.8.82": {
        "bgp_down": 1,
        "routes_lost": 6,
        "sessions": 0.62,
    },  # aws-vm-02: a BGP peer is idle, so are its routes
    "10.20.7.72": {
        "routes_lost": 2
    },  # hq-fw-02: shown when its post-upgrade check is run live
    "10.20.0.2": {
        "pano_disconnected": 1
    },  # pano-hq-02: a managed firewall has not reconnected
}

# the standard readiness checks that do not pass, by device: (status, why). The rest pass or do not apply.
READINESS = {
    "10.20.6.62": {"ha": ("FAIL", "The HA peer dc-edge-01 is not functional: the HA1 link is down and the configurations are not synchronized.")},
    "10.20.6.61": {"ha": ("FAIL", "This firewall's peer dc-edge-02 is non-functional, so the pair cannot fail over safely.")},
    "10.20.3.33": {"candidate_config": ("FAIL", "There are uncommitted changes in the candidate configuration (3 pending changes by admin)."),
                   "recent_backup": ("FAIL", "The last device state exported with this tool is 41 days old; the limit is 30.")},
    "10.20.1.11": {"ntp_sync": ("FAIL", "The firewall is not synchronized with any NTP server: the clock drifted 4 seconds."),
                   "expired_licenses": ("FAIL", "The Threat Prevention license expires in 12 days (December 27, 2026).")},
    "10.20.7.71": {"dynamic_updates": ("FAIL", "An Applications and Threats update is scheduled at 02:00, inside the window.")},
    "10.20.7.72": {"recent_crashes": ("FAIL", "2 process crashes (routed) in the last 3 days.")},
    "10.20.8.81": {"expired_certificates": ("FAIL", "The certificate gp-portal-2025 expired on December 1, 2026.")},
    "10.20.8.83": {"ntp_sync": ("FAIL", "No NTP server is configured on this firewall.")},
    "10.20.3.34": {"environmentals": ("ERROR", "The environmental sensors could not be read: the request timed out.")},
    "10.20.5.51": {"scheduled_backup": ("FAIL", "No scheduled configuration export is set up.")},
    "10.20.0.1": {"scheduled_backup": ("FAIL", "No scheduled configuration export is set up on this Panorama.")},
}  # fmt: skip
# more of what a real estate shows: some block the upgrade (priority 1), most are warnings to read and decide on
_MORE_READINESS = {
    "10.20.5.51": {"master_key": ("FAIL", "The master key expires in 23 days (January 7, 2027). Refresh it, or the firewall cannot decrypt its configuration after that.")},
    "10.20.6.61": {"planes_clock_sync": ("FAIL", "The data plane clock is 9 seconds ahead of the management plane."),
                   "jobs": ("FAIL", "A commit job (ID 4821, started by admin) is still running.")},
    "10.20.6.62": {"config_locks": ("FAIL", "The configuration is locked by admin-jsmith (a commit lock, since 09:14 UTC).")},
    "10.20.7.71": {"active_support": ("FAIL", "The support contract ended on November 30, 2026, so software updates are no longer entitled.")},
    "10.20.7.72": {"url_cloud_connectivity": ("FAIL", "The URL filtering cloud is not reachable: the connection timed out after 5 seconds.")},
    "10.20.1.11": {"certificates_requirements": ("FAIL", "The certificate vpn-gw-2024 uses a 1024-bit RSA key; 2048 bits or more is required.")},
    "10.20.1.12": {"ace_connectivity": ("FAIL", "The App-ID Cloud Engine is not reachable from this firewall.")},
    "10.20.3.33": {"disk_usage": ("FAIL", "The partition /opt/panlogs is 91% full; the limit is 85%. Clear old logs before upgrading.")},
    "10.20.3.34": {"mlav_connectivity": ("FAIL", "The local malware analysis cloud (MLAV) could not be reached."),
                   "config_size": ("FAIL", "The running configuration is 41 MB, close to the 50 MB this model accepts.")},
    "10.20.8.81": {"device_root_certificate_issue": ("FAIL", "The device still trusts the older PAN-OS root certificate (G1). Install the G2 root before the upgrade.")},
    "10.20.8.83": {"device_certificate": ("FAIL", "The device certificate expires in 6 days (December 21, 2026)."),
                   "recent_backup": ("FAIL", "No device state or configuration has been exported with this tool yet.")},
    "10.20.0.1": {"ntp_sync": ("FAIL", "The NTP server 10.20.0.250 is not reachable; the clock has not been synchronized for 3 hours.")},
}  # fmt: skip
for _host, _more in _MORE_READINESS.items():
    READINESS.setdefault(_host, {}).update(_more)
# checks that cannot apply: (check, why) for the devices they do not fit
NOT_APPLICABLE = {
    "ha": ("standalone", "Standalone firewall: there is no HA pair to check."),
    "ha_preemption": (
        "standalone",
        "Not in an HA pair, so there is no preemption to check.",
    ),
    "environmentals": ("vm", "Virtual machine: it has no hardware sensors."),
    "chassis_ready": (
        "non-chassis",
        "Not a chassis model: there are no line cards to check.",
    ),
    "panorama": ("no-panorama", "This firewall is not managed by a Panorama."),
    "vm_memory": (
        "hardware",
        "Hardware firewall: the memory check is for virtual firewalls.",
    ),
    "panorama_disk": ("m-series", "M-Series Panorama: its disk is not a virtual disk."),
}


# fmt: on


def rnd(*parts) -> random.Random:
    return random.Random("-".join(str(p) for p in parts))


# ------------------------------------------------------------------------------------------------------------------
# What a device holds: routes, BGP peers, ARP, interfaces, sessions, licenses, tunnels
# ------------------------------------------------------------------------------------------------------------------

SIZE = {  # per kind of site: routes, BGP peers, ARP entries, interfaces, active sessions, tunnels
    "dc": (412, 6, 164, 24, 186_400, 4),
    "hq": (226, 4, 96, 16, 72_800, 6),
    "regional": (138, 2, 58, 12, 31_200, 8),
    "branch": (22, 1, 14, 8, 4_900, 2),
    "cloud": (96, 3, 22, 6, 18_600, 3),
}


def _routes(device: Device) -> dict:
    r = rnd(device.host, "routes")
    count = SIZE[device.site][0]
    gateway = (
        ".".join(device.host.split(".")[:3]) + ".1"
    )  # the next hop of the default route: the first address of its network
    nic = lambda n: f"ethernet1/{n}"  # noqa: E731
    routes: dict[str, dict] = {}

    def add(vr, destination, interface, nexthop, flags, metric=10):
        key = f"{vr}_{destination}_{interface}_{nexthop.replace(' ', '-')}"
        routes[key] = {"age": None, "destination": destination, "flags": flags, "interface": interface,
                       "metric": str(metric), "nexthop": nexthop, "route-table": "unicast", "virtual-router": vr}  # fmt: skip

    add("default", "0.0.0.0/0", nic(1), gateway, "A S", 10)
    for n in range(2, 2 + max(2, SIZE[device.site][3] // 4)):  # connected networks
        net = ipaddress.ip_network(f"10.{r.randint(100, 199)}.{r.randint(0, 250)}.0/24")
        add("default", str(net), nic(n), "0.0.0.0", "A C", 0)
    protocols = (("A O", "ospf"), ("A B", "bgp"), ("A S", "static"))
    seen = set()
    while len(routes) < count:
        kind = r.choices(
            protocols, weights=[4, 5 if SIZE[device.site][1] > 1 else 1, 2]
        )[0][0]
        prefix = r.choice([24, 24, 24, 23, 22, 16])
        first = r.choice([10, 10, 10, 172, 192])
        second = {10: r.randint(0, 99), 172: r.randint(16, 31), 192: 168}[first]
        net = ipaddress.ip_network(
            f"{first}.{second}.{r.randint(0, 255)}.0/{prefix}", strict=False
        )
        if str(net) in seen:
            continue
        seen.add(str(net))
        hop = ipaddress.ip_address(f"10.{r.randint(200, 203)}.0.{r.randint(2, 30)}")
        add(
            "default",
            str(net),
            nic(r.randint(1, 4)),
            str(hop),
            kind,
            110 if kind == "A O" else 20 if kind == "A B" else 10,
        )
    return routes


def _bgp(device: Device) -> dict:
    r = rnd(device.host, "bgp")
    names = [
        "ISP-A",
        "ISP-B",
        "DC-Fabric-1",
        "DC-Fabric-2",
        "Partner-Edge",
        "Cloud-Interconnect",
    ]
    peers = {}
    for n in range(SIZE[device.site][1]):
        group = names[n % len(names)]
        peer = f"{group}-peer{n + 1}"
        address = f"10.{r.randint(200, 203)}.0.{r.randint(2, 30)}"
        peers[f"default_{group}_{peer}"] = {
            "@peer": peer, "@vr": "default", "peer-group": group, "peer-router-id": address,
            "remote-as": str(64500 + n), "status": "Established", "status-duration": str(r.randint(86_400, 6_000_000)),
            "peer-address": f"{address}:{r.randint(30000, 60000)}", "local-address": f"10.{r.randint(200, 203)}.0.1:179",
            "msg-total-in": str(r.randint(40_000, 900_000)), "msg-total-out": str(r.randint(40_000, 900_000)),
            "prefix-limit": "5000", "holdtime": "90", "keepalive": "30", "established-counts": str(r.randint(1, 4)),
            "status-flap-counts": str(r.randint(0, 5)), "last-error": "None",
        }  # fmt: skip
    return peers


def _arp(device: Device) -> dict:
    r = rnd(device.host, "arp")
    arp = {}
    for _ in range(SIZE[device.site][2]):
        interface = f"ethernet1/{r.randint(2, 5)}"
        ip = f"10.{r.randint(100, 199)}.{r.randint(0, 250)}.{r.randint(2, 250)}"
        arp[f"{interface}_{ip}"] = {"interface": interface, "ip": ip, "mac": ":".join(f"{r.randint(0, 255):02x}" for _ in range(6)),
                                    "port": interface, "status": "c", "ttl": str(r.randint(200, 1800))}  # fmt: skip
    return arp


def _nics(device: Device) -> dict:
    r = rnd(device.host, "nics")
    return {f"ethernet1/{n}": ("down" if (n > SIZE[device.site][3] - 2 and r.random() < 0.7) else "up")
            for n in range(1, SIZE[device.site][3] + 1)}  # fmt: skip


def _sessions(device: Device) -> dict:
    r = rnd(device.host, "sessions")
    active = SIZE[device.site][4] + r.randint(-900, 900)
    tcp, udp = int(active * 0.78), int(active * 0.19)
    return {
        "num-max": str({"dc": 4_000_000, "hq": 1_000_000, "regional": 500_000, "branch": 64_000, "cloud": 250_000}[device.site]),
        "num-active": str(active), "num-installed": str(active + r.randint(100, 600)), "num-tcp": str(tcp),
        "num-udp": str(udp), "num-icmp": str(active - tcp - udp - 40), "num-mcast": "12", "num-bcast": "0",
        "num-predict": str(r.randint(30, 400)), "cps": str(r.randint(300, 4200)), "pps": str(r.randint(20_000, 900_000)),
        "kbps": str(r.randint(40_000, 4_000_000)), "tmo-tcp": "3600", "tmo-udp": "30", "dis-tcp": "90", "dis-udp": "60",
        "age-scan-thresh": "80", "age-scan-tmo": "10", "icmp-unreachable-rate": "200",
    }  # fmt: skip


def _licenses(device: Device) -> dict:
    r = rnd(device.host, "lic")
    soon = datetime.date.today() + datetime.timedelta(
        days=12 if device.host == "10.20.1.11" else r.randint(160, 700)
    )
    features = [
        "Threat Prevention",
        "PAN-DB URL Filtering",
        "WildFire License",
        "DNS Security",
        "GlobalProtect Gateway",
        "Premium Support",
    ]
    if device.vm:
        features.insert(0, "PA-VM")
    out = {}
    for feature in features:
        expires = (
            soon
            if feature == "Threat Prevention"
            else datetime.date.today() + datetime.timedelta(days=r.randint(160, 700))
        )
        out[feature] = {"authcode": None, "description": feature, "expired": "no", "expires": expires.strftime("%B %d, %Y"),
                        "feature": feature, "issued": "January 12, 2026", "serial": device.serial}  # fmt: skip
    return out


def _tunnels(device: Device) -> dict:
    r = rnd(device.host, "tunnels")
    tunnels = {}
    for n in range(SIZE[device.site][5]):
        name = f"vpn-{['london', 'frankfurt', 'singapore', 'sydney', 'dallas', 'tokyo', 'paris', 'mumbai'][n % 8]}"
        tunnels[name] = {"gwid": str(n + 1), "id": str(n + 1), "inner-if": f"tunnel.{n + 1}", "localip": "0.0.0.0", "mon": "off",
                         "name": name, "outer-if": "ethernet1/1", "owner": "1", "peerip": f"198.51.100.{r.randint(2, 250)}",
                         "state": "active"}  # fmt: skip
    return tunnels


def _wrap(data) -> dict:
    return {"state": True, "status": "SUCCESS", "reason": "", "snapshot": data}


def _firewall_items(device: Device) -> dict:
    return {
        "nics": _nics(device), "routes": _routes(device), "bgp_peers": _bgp(device), "license": _licenses(device),
        "arp_table": _arp(device), "session_stats": _sessions(device), "ip_sec_tunnels": _tunnels(device),
        "mtu": {n: "1500" for n in _nics(device)}, "global_jumbo_frame": {"mode": False},
    }  # fmt: skip


def _managed(device: Device) -> dict:
    """The firewalls a Panorama manages, as its snapshot records them."""
    managed = {}
    for fw in FIREWALLS:
        managed[fw.serial] = {"hostname": fw.name, "ip-address": fw.host, "model": fw.model, "sw-version": fw.version,
                              "connected": "yes"}  # fmt: skip
    for fw in OTHERS:
        managed[fw.serial] = {"hostname": fw.name, "ip-address": fw.host, "model": fw.model, "sw-version": fw.version,
                              "connected": "yes"}  # fmt: skip
    return managed


def _panorama_items(device: Device) -> dict:
    managed = _managed(device)
    return {
        "pano_devices": managed,
        "pano_sync": {s: {"hostname": m["hostname"], "shared-policy-status": "In Sync", "template-status": "In Sync"}
                      for s, m in managed.items()},
        "pano_log_collectors": {
            "007900000099001": {"group": "dc-collectors", "connected": "yes", "config-status": "In Sync", "interlc-status": "In Sync",
                                "logd": "Running", "vldmgr": "Running", "vlds": "Running", "es": "Running", "searchengine-status": "Running"},
            "007900000099002": {"group": "dc-collectors", "connected": "yes", "config-status": "In Sync", "interlc-status": "In Sync",
                                "logd": "Running", "vldmgr": "Running", "vlds": "Running", "es": "Running", "searchengine-status": "Running"},
        },
        "pano_ha": {"this Panorama": {"enabled": "yes", "state": "active-primary" if device.role == "active" else "passive-secondary",
                                      "peer-state": "passive-secondary" if device.role == "active" else "active-primary",
                                      "peer-connection": "Up", "running-sync": "synchronized"}},
        "license": {"Panorama support": {"feature": "Premium Support", "description": "Premium Support", "serial": device.serial,
                                         "issued": "January 12, 2026", "expires": "December 30, 2027", "expired": "no"}},
    }  # fmt: skip


def snapshot_items(
    device: Device, wanted: list[str] | None = None, after: bool = False
) -> dict:
    """What a snapshot of this device holds, in the format the tool saves. `after` is the same device once upgraded: it
    still holds what it held, less what that device is known to lose (see PROBLEMS), and a little ordinary change.
    """
    items = _panorama_items(device) if device.panorama else _firewall_items(device)
    if after:
        _upgrade_effects(device, items)
    return {
        name: _wrap(data)
        for name, data in items.items()
        if wanted is None or name in wanted
    }


def _upgrade_effects(device: Device, items: dict):
    problems, r = PROBLEMS.get(device.host, {}), rnd(device.host, "after")
    if device.panorama:
        for _ in range(problems.get("pano_disconnected", 0)):
            serial = sorted(items["pano_devices"])[3]
            items["pano_devices"][serial]["connected"] = "no"
            items["pano_sync"][serial]["shared-policy-status"] = "Out of Sync"
        return
    routes = items["routes"]
    lost = [
        k
        for k, v in routes.items()
        if v["flags"] in ("A B", "A O") and v["destination"] != "0.0.0.0/0"
    ]
    r.shuffle(lost)
    for key in lost[: problems.get("routes_lost", 0)]:
        del routes[key]
    arp = items["arp_table"]
    for key in list(arp)[: problems.get("arp_lost", 0)]:
        del arp[key]
    for peer in list(items["bgp_peers"].values())[: problems.get("bgp_down", 0)]:
        peer["status"] = "Idle"
        peer["status-duration"] = "41"
    stats = items["session_stats"]
    factor = problems.get("sessions", r.uniform(0.985, 1.02))
    for key in ("num-active", "num-installed", "num-tcp", "num-udp"):
        stats[key] = str(int(int(stats[key]) * factor))
    stats["cps"] = str(int(int(stats["cps"]) * r.uniform(0.9, 1.1)))
    for entry in items[
        "arp_table"
    ].values():  # ARP ages move on, which a comparison ignores
        entry["ttl"] = str(r.randint(200, 1800))


# ------------------------------------------------------------------------------------------------------------------
# Readiness, capacity and the exports
# ------------------------------------------------------------------------------------------------------------------


def readiness_report(
    device: Device, plan: list[str], target_version: str | None = TARGET_VERSION
) -> dict:
    """A result for each check of the plan, in the format the tool saves."""
    flagged = READINESS.get(device.host, {})
    out = {}
    for check in plan:
        why = None
        if (
            check == "ha"
            and device.role == "standalone"
            or check == "ha_preemption"
            and device.role == "standalone"
        ):
            why = NOT_APPLICABLE[check][1]
        elif check == "environmentals" and device.vm:
            why = NOT_APPLICABLE[check][1]
        elif check == "vm_memory" and not device.vm:
            why = NOT_APPLICABLE[check][1]
        elif check == "panorama_disk" and device.model.startswith("M-"):
            why = NOT_APPLICABLE[check][1]
        elif check == "chassis_ready" and device.model not in ("PA-5450", "PA-7500"):
            why = NOT_APPLICABLE[check][1]
        elif (
            check in ("target_image", "content_minimum", "vm_memory", "panorama_disk")
            and not target_version
        ):
            why = "No target version was chosen."
        if why:
            out[check] = {"state": False, "status": "SKIPPED", "reason": why}
        elif check in flagged:
            status, reason = flagged[check]
            out[check] = {"state": False, "status": status, "reason": reason}
        else:
            out[check] = {"state": True, "status": "SUCCESS", "reason": ""}
    return out


def _timeline(device: Device, taken: datetime.datetime):
    """Three days of CPU and memory readings, every ten minutes, with a working-hours rhythm."""
    from upgrade_assurance_cli.cli.capacity_collect import DpReading, MgmtReading

    r = rnd(device.host, "load")
    busy = {"dc": 46, "hq": 34, "regional": 28, "branch": 12, "cloud": 24}[device.site]
    mp, dp = [], []
    for step in range(432, -1, -1):
        t = taken - datetime.timedelta(minutes=10 * step)
        wave = 0.5 + 0.5 * math.sin((t.hour + t.minute / 60 - 6) / 24 * 2 * math.pi)
        cpu = max(1.0, busy * (0.55 + 0.7 * wave) + r.uniform(-3, 3))
        mp.append(
            MgmtReading(
                t,
                round(cpu * 0.5 + 4, 1),
                round(52 + 6 * wave + r.uniform(-1, 1), 1),
                round(cpu * 0.6 + 6, 1),
            )
        )
        dp.append(DpReading(t, round(cpu, 1), round(min(99.0, cpu * 1.35), 1), round(8 + 12 * wave, 1), round(14 + 14 * wave, 1),
                            round(6 + 6 * wave, 1), round(9 + 8 * wave, 1)))  # fmt: skip
    return mp, dp


def capacity_snapshot(device: Device, taken: datetime.datetime, limits):
    """A reading of a device as the capacity analysis wants it, with a few figures near their limits."""
    from upgrade_assurance_cli.cli.capacity_collect import DeviceSnapshot

    r = rnd(device.host, "capacity")
    snap = DeviceSnapshot(
        source="live", host=device.host, hostname=device.name, serial=device.serial, model=device.model,
        family="Panorama" if device.panorama else "VM" if device.vm else device.model.split("-")[1], sw_version=device.version,
        uptime=f"{r.randint(20, 240)} days, {r.randint(0, 23)}:{r.randint(10, 59)}:{r.randint(10, 59)}", taken_at=taken,
    )  # fmt: skip
    snap.panorama = device.panorama
    mp, dp = _timeline(device, taken)
    snap.mp_timeline, snap.mp_now = mp, mp[-1]
    if device.panorama:
        return snap
    snap.dp_timeline, snap.dp_cpu_now = dp, dp[-1].cpu
    snap.vm_tier = "T3-16GB" if device.vm else None
    key = limits.vm_model(device.version, snap.vm_tier) if device.vm else device.model
    if key:
        for metric in limits.metrics:
            published = limits.limit(key, metric["key"])
            if published and published.value:
                near = r.random() < 0.3
                share = (
                    r.choice([0.45, 0.62, 0.74, 0.86, 0.93])
                    if near
                    else r.uniform(0.01, 0.3)
                )
                snap.counts[metric["key"]] = (round(published.value * share, 1) if published.unit == "Mbps"
                                              else int(published.value * share))  # fmt: skip
        sessions = limits.limit(key, "max_sessions")
        snap.session_maximum = sessions.value if sessions else None
    wave = [r.randint(5, 60) for _ in range(24)]
    snap.session_history = {
        "hour": {"average": [w // 2 for w in wave], "maximum": wave},
        "day": {"average": [r.randint(1, 30) for _ in range(7)], "maximum": [r.randint(30, 80) for _ in range(7)]},
        "week": {"average": [r.randint(1, 25) for _ in range(13)], "maximum": [r.randint(25, 90) for _ in range(13)]},
    }  # fmt: skip
    return snap


def tech_support_bytes(device: Device) -> bytes:
    """A small, valid archive standing in for a tech support file or a device state."""
    body = (f"hostname: {device.name}\nmodel: {device.model}\nserial: {device.serial}\nsw-version: {device.version}\n"
            "(a demo file: a real one holds the logs, the configuration and the state of the device)\n").encode()  # fmt: skip
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        info = tarfile.TarInfo("tmp/cli/techsupport.txt")
        info.size = len(body)
        archive.addfile(info, io.BytesIO(body))
    return buffer.getvalue()


def configuration_bytes(device: Device) -> bytes:
    return (
        '<?xml version="1.0"?>\n<config version="11.1.0" urldb="paloaltonetworks">\n  <devices>\n    <entry name="localhost.localdomain">\n'
        f"      <deviceconfig><system><hostname>{device.name}</hostname><ip-address>{device.host}</ip-address></system></deviceconfig>\n"
        '      <vsys><entry name="vsys1"/></vsys>\n    </entry>\n  </devices>\n</config>\n'
    ).encode()


def name_of(kind: str, device: Device, when=None, extension: str = ".json") -> str:
    return filenames.build(
        kind,
        device.host,
        name=device.name,
        model=device.model,
        serial=device.serial,
        when=when,
        extension=extension,
    )


def facts_of(device: Device, now: datetime.datetime | None = None) -> dict:
    """What a connectivity check would have learned: the HA state and the version it runs."""
    checked = (now or datetime.datetime.now(tz=datetime.UTC)).isoformat(
        timespec="seconds"
    )
    if device.role == "standalone":
        ha = {"enabled": False, "role": "standalone", "state": "standalone"}
    elif device.role == "attention":
        ha = {"enabled": True, "mode": device.mode, "state": "non-functional", "role": "attention", "peer_state": "active",
              "peer_link": "down", "sync": "unknown"}  # fmt: skip
    else:
        peer = "passive" if device.role == "active" else "active"
        ha = {"enabled": True, "mode": device.mode, "state": device.role, "role": device.role, "peer_state": peer,
              "peer_link": "up", "sync": "synchronized"}  # fmt: skip
    return {
        "ha": ha,
        "sw_version": device.version,
        "uptime": "86 days, 3:12:09",
        "checked_at": checked,
    }


# ------------------------------------------------------------------------------------------------------------------
# The inventory
# ------------------------------------------------------------------------------------------------------------------


def inventory_yaml() -> str:
    def host(d: Device, indent: str) -> str:
        return f"{indent}- host: {d.host}\n{indent}  name: {d.name}\n{indent}  serial: '{d.serial}'\n{indent}  model: {d.model}\n"

    lines = ["# A demo inventory: made-up firewalls, no real passwords.\n", "panoramas: []\n\n", "panorama_batches:\n",
             "  - name: hq-panoramas\n    user: admin\n    password_env: DEMO_LOGIN\n    hosts:\n"]  # fmt: skip
    lines += [host(d, "      ") for d in PANORAMAS]
    lines.append("\nbatches:\n")
    for batch in ("dc-core", "hq", "east-region", "branches", "cloud"):
        members = [d for d in (*FIREWALLS, *OTHERS) if d.batch == batch]
        lines.append(
            f"  - name: {batch}\n    user: admin\n    password_env: DEMO_LOGIN\n    hosts:\n"
        )
        lines += [host(d, "      ") for d in members]
        lines.append("\n")
    lines.append("""  - name: edge-sites
    user: admin
    hosts:
      - host: 10.20.3.32
        name: edge-branch-b
        serial: '007900001020332'
        model: PA-460
        password_env: DEMO_LOGIN
      - host: 10.20.3.35
        name: edge-branch-e
        serial: '007900001020335'
        model: PA-440

""")
    lines.append("""  - name: lab-west
    hosts:
      - host: 10.20.2.21
        name: west-fw-01
        model: PA-VM
      - host: 10.20.2.22
        name: west-fw-02
        model: PA-VM
      - 10.20.2.23
""")
    return "".join(lines)


def fleet_hosts() -> dict[str, list[str]]:
    return {
        FIREWALL_WINDOW: [d.host for d in FIREWALLS],
        PANORAMA_WINDOW: [d.host for d in PANORAMAS],
    }


def epoch(moment: datetime.datetime) -> int:
    return int(moment.timestamp())


def write(path: pathlib.Path, data: bytes | str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())


def dumps(data) -> str:
    return json.dumps(data, indent=2)
