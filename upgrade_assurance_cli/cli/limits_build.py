"""Builds the capacity limits file from Palo Alto Networks' product comparison page.

https://www.paloaltonetworks.com/products/product-comparison is the source of the per-model limits. The page is made
of two parts, and both are read here:

* its HTML carries the names of the fields (`featureMap`) and the notes that go with the groups (`groupMap`);
* its numbers come from a data service the page itself calls (`/apps/pan/public/solr/proxy`).

The result is `data/capacity_limits.yaml`, a plain file that people can read and that the code loads. Rebuilding it
(`assurance-cli capacity-limits --update`) is how the limits are brought up to date.

The page's data is cleaned on the way in, so each entry describes one platform without ambiguity:

* every model gets its own family ("PA-5400 Series") in place of the page's filter group ("PA-5500/5400/5200"), and the
  cards and modules the page lists (PA-7500 DPC, PA-5450 NC, PAN-PA-7000-DPC-A, ...) are marked as modules of their
  chassis, never as firewalls;
* a figure published as two numbers ("2,048/2,560": the second for a larger configuration) is used as the lower of the
  two, for safety, and the published text is kept beside it;
* the page's misspelled labels ("Custom App-ID sig-tures") are corrected, with the page's own label kept.

Another source of the same figures (the product selection page, exported) can be checked against it: where the two
disagree the lower number is used, and every disagreement is written into the file (see `crosscheck`).
"""

import json
import re
import datetime
from typing import Any

import requests
import yaml

PAGE_URL = "https://www.paloaltonetworks.com/products/product-comparison"
SITE = "https://www.paloaltonetworks.com"
DATA_URL = (
    SITE
    + "/apps/pan/public/solr/proxy?corename=productcompare&q=*:*&fq=language:%22en_US%22&rows=300&wt=json"
)
SKIPPED_GROUPS = {"Product"}  # about the product, not a limit
CLEAN_LABELS = {  # the page's spelling -> the right one
    "Custom App-ID sig-tures": "Custom App-ID signatures",
    "Bidirectioal Forwarding Detection (BFD) Sessions": "Bidirectional Forwarding Detection (BFD) Sessions",
    "PoE E-bled Interfaces": "PoE Enabled Interfaces",
}
NOT_PUBLISHED = {"", "-", "n/a", "na", "none"}

# Each platform's family, in order: the first pattern that matches the model's name wins.
FAMILIES = [
    (r"^PA-75\d\d\b", "PA-7500 Series"),
    (r"^(PA-70\d\d|PAN-PA-7000-)", "PA-7000 Series"),
    (r"^PA-55\d\d\b", "PA-5500 Series"),
    (r"^PA-54\d\d\b", "PA-5400 Series"),
    (r"^PA-52\d\d\b", "PA-5200 Series"),
    (r"^PA-34\d\d\b", "PA-3400 Series"),
    (r"^PA-32\d\d\b", "PA-3200 Series"),
    (r"^PA-14\d\d\b", "PA-1400 Series"),
    (r"^PA-8\d\d\b", "PA-800 Series"),
    (r"^PA-4\d\dR", "PA-400R Series (ruggedized)"),
    (r"^PA-4\d\d\b", "PA-400 Series"),
    (r"^PA-5\d\d\b", "PA-500 Series"),
    (r"^PA-220R\b", "PA-220R (ruggedized)"),
    (r"^PA-220\b", "PA-220"),
]
MODULAR = {
    "PA-7500",
    "PA-7050",
    "PA-7080",
    "PA-5450",
}  # chassis that take cards: their figures depend on them
MODULE_ROLES = {  # the card's code in the name -> what it is
    "MPC": "Management Processing Card",
    "NPC": "Network Processing Card",
    "DPC": "Data Processing Card",
    "NC": "Networking Card",
}


def platform(name: str) -> dict:
    """What a name on the page is: its family, and whether it is a firewall or a card of a chassis."""
    family = next((f for pattern, f in FAMILIES if re.search(pattern, name)), None)
    info: dict = {"family": family or "Unknown"}
    code = re.search(r"\b(MPC|NPC|DPC|NC)\b|-(NPC|DPC)-", name)
    if code:
        role = code.group(1) or code.group(2)
        chassis = name.split()[0] if " " in name else None
        info.update(
            type="module",
            role=MODULE_ROLES[role] + (" (100G)" if "100G" in name else ""),
            module_of=chassis or "PA-7050, PA-7080",
        )
    else:
        info.update(type="firewall", modular=name in MODULAR)
    return info


class LimitsSourceError(Exception):
    """The page or its data is not in the shape this builder expects."""


def _embedded(html: str, name: str) -> dict:
    """The JSON object a page script assigns to `var <name> = ...`."""
    match = re.search(r"var %s = " % re.escape(name), html)
    if not match:
        raise LimitsSourceError(
            f"The page no longer contains '{name}': the product comparison page has changed."
        )
    try:
        value, _ = json.JSONDecoder().raw_decode(html[match.end() :])
    except json.JSONDecodeError as e:
        raise LimitsSourceError(f"Could not read '{name}' from the page: {e}") from e
    return value


def parse_page(html: str) -> tuple[dict, dict]:
    """(field id -> {name, group, details}, group name -> {name, details}) from the page's HTML."""
    return _embedded(html, "featureMap"), _embedded(html, "groupMap")


def parse_data(text: str) -> list[dict]:
    """The products from the data service's answer."""
    try:
        data = json.loads(text.replace("var sliderData = ", "", 1))
        docs = data["response"]["docs"]
    except (ValueError, KeyError, TypeError) as e:
        raise LimitsSourceError(
            f"The product data is not in the expected shape: {e}"
        ) from e
    if not docs:
        raise LimitsSourceError("The product data holds no products.")
    return docs


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def field_slugs(features: dict) -> dict[str, str]:
    """A readable, stable name for each field, taken from its label (ids can be renumbered, labels rarely change).
    A label used twice gets its group in front."""
    usable = {
        fid: f
        for fid, f in features.items()
        if not f["name"].startswith("FACET") and f.get("group") not in SKIPPED_GROUPS
    }
    count: dict[str, int] = {}
    for f in usable.values():
        name = CLEAN_LABELS.get(f["name"], f["name"])
        count[slugify(name)] = count.get(slugify(name), 0) + 1
    slugs = {}
    for fid, f in usable.items():
        base = slugify(CLEAN_LABELS.get(f["name"], f["name"]))
        slugs[fid] = base if count[base] == 1 else f"{slugify(f['group'])}_{base}"
    if len(set(slugs.values())) != len(slugs):
        raise LimitsSourceError("Two fields ended up with the same name.")
    return slugs


def parse_value(raw: Any) -> Any:
    """A plain number where the page gives one, yes/no as a boolean, nothing for '-', else the text as shown."""
    if isinstance(raw, float) and raw.is_integer():
        raw = int(raw)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return raw
    text = re.sub(r"\s+", " ", str(raw)).strip() if raw is not None else ""
    if text.lower() in NOT_PUBLISHED:
        return None
    if re.fullmatch(r"\d[\d,]*", text):
        return int(text.replace(",", ""))
    if text.lower() in ("yes", "no"):
        return text.lower() == "yes"
    return text


LIST_FIELDS = {
    "poe_interface_speed"
}  # 'a/b/c' there is a list of speeds, not a choice of figures


def clean_value(raw: Any, field: str = "") -> tuple[Any, str | None]:
    """(the value to use, the published text when it is not that value).

    'A/B' (two numbers, a footnote star allowed) gives the lower number: the higher one is for a larger configuration
    of the platform, so the lower is the safe limit. A list of speeds ('10/100/1000') is left as it is.
    """
    value = parse_value(raw)
    if not isinstance(value, str) or field in LIST_FIELDS:
        return value, None
    parts = value.rstrip("*").split("/")
    if len(parts) == 2 and all(re.fullmatch(r"\s*\d[\d,]*\s*", p) for p in parts):
        return min(int(p.replace(",", "")) for p in parts), value
    return value, None


def build(html: str, data_text: str, captured: str | None = None) -> dict:
    """The whole limits table, ready to be written as YAML."""
    features, groups = parse_page(html)
    docs = parse_data(data_text)
    slugs = field_slugs(features)

    fields = {
        slugs[fid]: {
            "id": fid,
            "name": CLEAN_LABELS.get(f["name"], f["name"]),
            **({"page_label": f["name"]} if f["name"] in CLEAN_LABELS else {}),
            "group": f["group"],
            **(
                {"note": re.sub(r"<[^>]+>", "", f["details"]).strip()}
                if f.get("details")
                else {}
            ),
        }
        for fid, f in features.items()
        if fid in slugs
    }
    models = {}
    for doc in sorted(docs, key=lambda d: int(d.get("position") or 0)):
        name = doc.get("product_name")
        if not name:
            continue
        sheet = re.search(r"/([^/]+)\.html", doc.get("url", ""))
        pan_os = re.search(r"pan-os-(\d+)-(\d+)", sheet.group(1)) if sheet else None
        limits, published = {}, {}
        for fid, slug in slugs.items():
            value, text = clean_value(doc.get(fid), slug)
            if value is not None:
                limits[slug] = value
            if text is not None:
                published[slug] = text
        models[name] = {
            **platform(name),
            **({"datasheet": SITE + doc["url"]} if doc.get("url") else {}),
            **({"pan_os": f"{pan_os.group(1)}.{pan_os.group(2)}"} if pan_os else {}),
            "limits": limits,
            **({"published_as": published} if published else {}),
        }
    return {
        "source": {
            "name": "Palo Alto Networks product comparison",
            "url": PAGE_URL,
            "captured": captured or datetime.date.today().isoformat(),
            "note": "Limits are the published figures for each model, from the datasheet named per model. Where a "
            "figure was published as two numbers, or two sources disagree, the lower is used.",
        },
        "groups": {
            name: g["details"] for name, g in groups.items() if g.get("details")
        },
        "fields": fields,
        "models": models,
    }


def _comparable(value: Any, field: str) -> Any:
    return clean_value(value, field)[0]


def _label(text: str) -> str:
    """A label as both sources can agree on it: spaces evened out, the footnote star dropped."""
    return re.sub(r"\s+", " ", str(text)).strip().rstrip("*").strip()


def crosscheck(
    table: dict, other: dict[str, dict[str, Any]], name: str, where: str
) -> dict:
    """Compares the table with another source of the same figures: {model: {field label: value}}.

    Where both give a number and they differ, the lower is used in the table. Every difference is listed, numbers or
    not, and so are models one source has and the other lacks. Returns the record of the check, which is also added
    to the table's source."""
    by_label: dict[str, str] = {}
    for slug, f in table["fields"].items():
        by_label[_label(f["name"])] = slug
        if f.get("page_label"):
            by_label[_label(f["page_label"])] = slug
    differences, unknown_labels, compared = [], set(), 0
    for model, row in other.items():
        entry = table["models"].get(model)
        if entry is None:
            continue
        for label, raw in row.items():
            slug = by_label.get(_label(label))
            if slug is None:
                if label not in ("Product Series", "Product"):
                    unknown_labels.add(label)
                continue
            compared += 1
            ours, theirs = entry["limits"].get(slug), _comparable(raw, slug)
            if ours == theirs:
                continue
            record = {
                "model": model,
                "field": table["fields"][slug]["name"],
                "comparison_page": ours,
                name: theirs,
            }
            if isinstance(ours, (int, float)) and isinstance(theirs, (int, float)):
                record["used"] = min(ours, theirs)
                entry["limits"][slug] = record["used"]
            elif ours is None and isinstance(theirs, (int, float)):
                record["used"] = (
                    None  # published by one only: left unknown, not guessed
                )
            differences.append(record)
    check = {
        "name": name,
        "file": where,
        "models_compared": sorted(set(other) & set(table["models"])),
        "only_in_comparison_page": sorted(set(table["models"]) - set(other)),
        f"only_in_{name}": sorted(set(other) - set(table["models"])),
        "figures_compared": compared,
        "differences": differences,
        **({"labels_not_matched": sorted(unknown_labels)} if unknown_labels else {}),
    }
    table["source"].setdefault("checked_against", []).append(check)
    return check


def read_selection_xlsx(path) -> dict[str, dict[str, Any]]:
    """The product selection page's comparison, exported to a spreadsheet: a 'Feature' column, then a column per model
    (headed '<model>\\nRemove')."""
    try:
        import openpyxl
    except ImportError as e:  # only this check needs it
        raise LimitsSourceError(
            "Reading a spreadsheet needs openpyxl: pip install openpyxl"
        ) from e
    try:
        sheet = openpyxl.load_workbook(path, read_only=True, data_only=True).active
        rows = list(sheet.iter_rows(values_only=True))
    except Exception as e:
        raise LimitsSourceError(f"Could not read {path}: {e}") from e
    if not rows or str(rows[0][0]).strip() != "Feature":
        raise LimitsSourceError(
            f"{path} is not an export of the product selection comparison (no 'Feature' column)."
        )
    models = [
        re.sub(r"\s*Remove\s*$", "", str(h)).strip() if h else None for h in rows[0][1:]
    ]
    out: dict[str, dict[str, Any]] = {m: {} for m in models if m}
    for row in rows[1:]:
        label = re.sub(r"\s+", " ", str(row[0] or "")).strip()
        if not label or all(v is None for v in row[1:]):
            continue  # a heading
        for model, value in zip(models, row[1:]):
            if model:
                out[model][label] = value
    return out


def to_yaml(table: dict) -> str:
    header = (
        "# Per-model capacity limits, built from the Palo Alto Networks product comparison page.\n"
        "# Rebuild with: assurance-cli capacity-limits --update   (do not edit by hand: use capacity-overrides.yaml)\n"
    )
    return header + yaml.safe_dump(
        table, sort_keys=False, allow_unicode=True, width=120
    )


def download() -> tuple[str, str]:
    """The page and its data, from the web."""
    headers = {"User-Agent": "upgrade-assurance-cli"}
    try:
        page = requests.get(PAGE_URL, headers=headers, timeout=60)
        data = requests.get(DATA_URL, headers=headers, timeout=60)
        page.raise_for_status()
        data.raise_for_status()
    except requests.RequestException as e:
        raise LimitsSourceError(
            f"Could not download the product comparison: {e}"
        ) from e
    return page.text, data.text
