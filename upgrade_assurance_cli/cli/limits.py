"""The capacity limits of each firewall model, as published by Palo Alto Networks.

Two files hold them (see `limits_build`): `capacity_limits.yaml`, every limit of every model, built from the product
comparison page; and `capacity_metrics.yaml`, the rows the capacity report shows, each tied to a field of the first.
A limit that is wrong for a customer can be corrected without touching either, in `capacity-overrides.yaml` next to
the inventory:

    models:
      PA-440:
        security_rules: 3000

The limits file is looked for, in this order: a path given, `capacity_limits.yaml` in the folder the tool runs
from (what `capacity-limits update` writes), and the one that ships with the tool.
"""

import functools
import pathlib
import re
from dataclasses import dataclass

import yaml

DATA = pathlib.Path(__file__).resolve().parent.parent / "data"
LIMITS_FILE = "capacity_limits.yaml"
METRICS_FILE = "capacity_metrics.yaml"
OVERRIDES_FILE = "capacity-overrides.yaml"
VM_FILE = "vm_limits.yaml"
CORRECTIONS_FILE = "capacity_corrections.yaml"  # figures the vendor does not publish


class LimitsError(Exception):
    """A limits or metrics file that cannot be used."""


@dataclass(frozen=True)
class Limit:
    metric: str
    label: str
    category: str
    value: (
        float | int | None
    )  # a number to compare with, when the published figure is one
    raw: str | int | None  # the figure as published, e.g. 'Up to 140K' or 2500
    field: str  # the field of the limits file it comes from
    unit: str | None = None
    note: str | None = None
    overridden: bool = False
    # the figure as published, when the value is the lower of two (e.g. '2,048/2,560')
    published_as: str | None = None
    # why, when the figure is not published and was filled in (capacity_corrections.yaml)
    corrected: str | None = None

    @property
    def known(self) -> bool:
        return self.value is not None


_SUFFIX = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}
_SPEED = {"kbps": 0.001, "mbps": 1, "gbps": 1_000, "tbps": 1_000_000}


def parse_number(raw) -> tuple[float | int | None, str | None]:
    """(number, unit) from a published figure. 'Up to 140K' -> 140000, '4.6 Gbps' -> 4600 Mbps, 'System Limit' -> None.
    Speeds come back in Mbps, so they can be compared with each other."""
    if isinstance(raw, bool) or raw is None:
        return None, None
    if isinstance(raw, (int, float)):
        return raw, None
    text = re.sub(r"(?i)^\s*up to\s*", "", str(raw)).replace(",", "").strip()
    parts = text.rstrip("*").split("/")
    if len(parts) > 1 and all(re.fullmatch(r"\s*\d+\s*", p) for p in parts):
        return min(int(p) for p in parts), None  # 'A/B': the lower, for safety
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([a-zA-Z]*)", text)
    if not match:
        return None, None
    number, word = float(match.group(1)), match.group(2).lower()
    if word in _SPEED:
        return number * _SPEED[word], "Mbps"
    if word in _SUFFIX:
        number *= _SUFFIX[word]
    elif word:
        return None, None
    return (int(number) if number == int(number) else number), None


def _read(path: pathlib.Path) -> dict:
    try:
        data = yaml.safe_load(pathlib.Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise LimitsError(f"Could not read {path}: {e}") from e
    if not isinstance(data, dict):
        raise LimitsError(f"{path} is not a limits file")
    return data


def limits_path(explicit: pathlib.Path | str | None = None) -> pathlib.Path:
    if explicit:
        return pathlib.Path(explicit)
    local = pathlib.Path(LIMITS_FILE)
    return local if local.exists() else DATA / LIMITS_FILE


@functools.lru_cache(maxsize=8)
def _load(path: str, modified: float, metrics_path: str, metrics_modified: float):
    return _read(pathlib.Path(path)), _read(pathlib.Path(metrics_path))


class Limits:
    """Looks up the published limit of a model for each row of the report."""

    def __init__(
        self,
        path: pathlib.Path | str | None = None,
        overrides: pathlib.Path | str | None = None,
        metrics: pathlib.Path | str | None = None,
    ):
        source = limits_path(path)
        metrics_file = pathlib.Path(metrics) if metrics else DATA / METRICS_FILE
        self.table, spec = _load(
            str(source),
            source.stat().st_mtime,
            str(metrics_file),
            metrics_file.stat().st_mtime,
        )
        self.categories: list[str] = spec.get("categories") or []
        self.metrics: list[dict] = spec.get("metrics") or []
        self.fields: dict = self.table.get("fields") or {}
        self.models: dict = dict(
            self.table.get("models") or {}
        )  # a copy: VM sizes are added as they are met
        self.source: dict = self.table.get("source") or {}
        vm_file = DATA / VM_FILE
        self.vm: dict = _read(vm_file) if vm_file.exists() else {}
        self.overrides = self._overrides(overrides)
        corrections = DATA / CORRECTIONS_FILE
        self.corrections: dict = (
            (_read(corrections).get("models") or {}) if corrections.exists() else {}
        )
        unknown = [m["key"] for m in self.metrics if m["field"] not in self.fields]
        if unknown:
            raise LimitsError(
                f"These rows name a field that is not in the limits file: {', '.join(unknown)}. "
                "The product comparison page may have renamed it: check capacity_metrics.yaml."
            )

    @staticmethod
    def _overrides(path) -> dict[str, dict]:
        if not path or not pathlib.Path(path).exists():
            return {}
        models = _read(pathlib.Path(path)).get("models") or {}
        if not isinstance(models, dict):
            raise LimitsError(f"{path}: 'models' must be a mapping of model names")
        return {str(name).lower(): values or {} for name, values in models.items()}

    def vm_model(self, sw_version: str | None, vm_tier: str | None) -> str | None:
        """The entry for a VM-Series firewall of this size, made on first use from vm_limits.yaml: the tier its memory
        puts it in sets the policy and object limits, the memory and the PAN-OS version set the sessions. None when
        the size or the version is not one the published page covers."""
        tier = re.match(r"T(\d)-(\d+(?:\.\d+)?)", vm_tier or "")
        version = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", sw_version or "")
        tiers = self.vm.get("tiers") or {}
        if not tier or not version or int(tier.group(1)) not in tiers:
            return None
        number, memory = int(tier.group(1)), float(tier.group(2))
        v = tuple(int(x or 0) for x in version.groups())
        if v >= (12, 2):
            tab, label = "12.2", "PAN-OS 12.2 and later"
        elif v >= (11, 2):
            tab, label = "11.2", "PAN-OS 11.2 and later"
        elif v[:2] == (11, 1):
            tab, label = "11.1", "PAN-OS 11.1"
        else:
            return None
        by_memory = (self.vm.get("sessions") or {}).get(tab) or {}
        if number == 1 and tab == "12.2" or not by_memory:
            return None  # Tier 1 is not offered from PAN-OS 12.2
        # the sessions listed for this memory, or for the largest size below it
        sizes = sorted(float(k) for k in by_memory)
        fit = max((s for s in sizes if s <= memory), default=None)
        if fit is None:
            return None
        key = next(k for k in by_memory if float(k) == fit)
        sessions = by_memory[key]
        # the sessions of 8 GB to 14 GB VMs were reduced in PAN-OS 12.1.2
        cut = self.vm.get("sessions_12_1_2") or {}
        reduced = (12, 1, 2) <= v < (12, 2) and str(int(fit)) in cut
        if reduced:
            sessions, label = cut[str(int(fit))], "PAN-OS 12.1.2 to 12.1.x"
        alternatives = sessions if isinstance(sessions, list) else [sessions]
        name = f"VM-Series Tier {number}, {memory:g} GB, {label}"
        if name not in self.models:
            self.models[name] = {
                "family": "VM",
                "type": "vm",
                "datasheet": (self.vm.get("source") or {}).get("url"),
                "pan_os": label.removeprefix("PAN-OS "),
                "tier": f"Tier {number}",
                "memory_gb": memory,
                "session_alternatives": alternatives,
                "sessions_reduced_in_12_1_2": reduced,
                "limits": {
                    **(tiers[number] or {}),
                    "max_sessions_for_l7_inspection": alternatives[0],
                },
            }  # fmt: skip
        return name

    def vm_performance(self, mode: str | None, vcpus: int | None) -> dict | None:
        """The throughput Palo Alto Networks publishes for a VM-Series firewall of this many vCPUs on this hypervisor
        (App-ID and Threat Prevention, in Mbps). None for a hypervisor or cloud the private cloud page does not cover,
        and for a number of vCPUs it does not list."""
        text = (mode or "").lower()
        hypervisor = (
            "ESXi" if "esxi" in text or "vmware" in text
            else "KVM" if "kvm" in text
            else "Hyper-V" if "hyper-v" in text or "hyperv" in text
            else None
        )  # fmt: skip
        figures = ((self.vm.get("performance") or {}).get(hypervisor) or {}).get(
            str(vcpus)
        )
        if not figures:
            return None
        return {
            "hypervisor": hypervisor,
            "vcpus": vcpus,
            "app_id": parse_number(figures.get("app_id"))[0],
            "threat": parse_number(figures.get("threat"))[0],
            "source": self.vm.get("performance_source") or {},
        }

    def source_of(self, model: str | None) -> dict:
        """Where the limits of this model come from: the product comparison page, or for a VM its memory page."""
        entry = self.models.get(self.find_model(model) or "") or {}
        return (
            (self.vm.get("source") or {}) if entry.get("type") == "vm" else self.source
        )

    def find_model(self, model: str | None) -> str | None:
        """The firewall's name as the table spells it, or None (a VM, a Panorama, or a model the table lacks).
        The cards of a chassis are never a match: a firewall is judged on its own limits.
        """
        wanted = (model or "").strip().lower()
        return (
            next(
                (
                    name
                    for name, entry in self.models.items()
                    if name.lower() == wanted and entry.get("type") != "module"
                ),
                None,
            )
            if wanted
            else None
        )

    def datasheet(self, model: str) -> dict:
        """Where the model's numbers come from: its datasheet link and the PAN-OS version it describes."""
        name = self.find_model(model)
        entry = self.models.get(name, {}) if name else {}
        return {
            k: entry[k]
            for k in ("family", "type", "modular", "datasheet", "pan_os")
            if k in entry
        }

    def limit(self, model: str, key: str) -> Limit | None:
        """The limit of one report row for a model; None when the model is not in the table."""
        name = self.find_model(model)
        spec = next((m for m in self.metrics if m["key"] == key), None)
        if name is None or spec is None:
            return None
        field = self.fields[spec["field"]]
        raw = self.models[name]["limits"].get(spec["field"])
        published = (self.models[name].get("published_as") or {}).get(spec["field"])
        corrected = None
        fix = (self.corrections.get(name) or {}).get(spec["field"])
        if (
            raw is None and fix is not None
        ):  # a published figure always wins over a correction
            raw = fix.get("value")
            corrected = " ".join(str(fix.get("reason", "")).split())
        overridden = False
        mine = self.overrides.get(name.lower(), {})
        for alias in (spec["key"], spec["field"]):
            if alias in mine:
                raw, overridden, published, corrected = mine[alias], True, None, None
        value, unit = parse_number(raw)
        return Limit(
            metric=spec["key"],
            label=spec["label"],
            category=spec["category"],
            value=value,
            raw=raw,
            field=spec["field"],
            unit=spec.get("unit") or unit,
            note=field.get("note"),
            overridden=overridden,
            published_as=published,
            corrected=corrected,
        )

    def field_value(
        self, model: str, field: str
    ) -> tuple[float | int | None, str | None]:
        """(number, unit) of any published field of a firewall, not only the report's rows."""
        name = self.find_model(model)
        if name is None:
            return None, None
        return parse_number(self.models[name]["limits"].get(field))

    def limits_for(self, model: str) -> list[Limit]:
        """Every row of the report for a model, in report order. Empty if the model is not in the table."""
        if self.find_model(model) is None:
            return []
        return [
            self.limit(model, m["key"]) for m in self.metrics if not m.get("vm_only")
        ]
