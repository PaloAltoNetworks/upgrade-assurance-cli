import json
import pathlib

import pytest
import yaml
from typer.testing import CliRunner

from upgrade_assurance_cli.cli import limits, limits_build
from upgrade_assurance_cli.cli.limits import Limits, LimitsError, parse_number
from upgrade_assurance_cli.cli.main import app

FEATURES = {
    "1-0-2-1_dfi": {"name": "Product Series", "group": "Product"},
    "5-0-7-1_dfi": {"name": "FACETApp-ID firewall throughput", "group": "Performance"},
    "5-0-11-1_dfi": {"name": "Connections per second", "group": "Performance"},
    "18-0-20-1_dfi": {"name": "Security rulebase", "group": "Policies"},
    "33-0-35-1_dfi": {
        "name": "Routes",
        "group": "Objects",
        "details": "<b>Shared</b> capacity",
    },
    "184-0-186-1_dfi": {"name": "Routes", "group": "Multicast"},
}
HTML = "<script>var featureMap = %s; var groupMap = %s;</script>" % (
    json.dumps(FEATURES),
    json.dumps(
        {
            "Performance": {"name": "Performance", "details": "AppMix"},
            "Policies": {"name": "Policies"},
        }
    ),
)
DOCS = {"response": {"docs": [
    {"product_name": "PA-1", "position": "2", "url": "/c/pa-1-series-pan-os-11-0.html", "1-0-2-1_dfi": "PA-1 series",
     "5-0-11-1_dfi": "1,500", "18-0-20-1_dfi": "-", "33-0-35-1_dfi": "Up to 2M", "184-0-186-1_dfi": "Yes"},
    {"product_name": "PA-2", "position": "1", "5-0-11-1_dfi": "9,000", "18-0-20-1_dfi": "2,500"},
]}}  # fmt: skip


def test_the_page_and_its_data_become_a_limits_table():
    table = limits_build.build(HTML, json.dumps(DOCS), captured="2026-01-01")
    assert list(table["models"]) == ["PA-2", "PA-1"]  # in the page's own order
    # a label used twice gets its group in front; filters and product info are not limits
    assert set(table["fields"]) == {
        "connections_per_second",
        "security_rulebase",
        "objects_routes",
        "multicast_routes",
    }
    assert table["fields"]["objects_routes"] == {
        "id": "33-0-35-1_dfi",
        "name": "Routes",
        "group": "Objects",
        "note": "Shared capacity",
    }
    pa1 = table["models"]["PA-1"]
    assert (
        pa1["family"]
        == "Unknown"  # not a family the builder knows: said so, not guessed
        and pa1["type"] == "firewall"
        and "series" not in pa1  # the page's filter group is not kept
        and pa1["pan_os"] == "11.0"
        and pa1["datasheet"].endswith("/c/pa-1-series-pan-os-11-0.html")
    )
    assert pa1["limits"] == {
        "connections_per_second": 1500,
        "objects_routes": "Up to 2M",
        "multicast_routes": True,
    }  # '-' is left out
    assert table["groups"] == {"Performance": "AppMix"}
    assert (
        table["source"]["url"] == limits_build.PAGE_URL
        and table["source"]["captured"] == "2026-01-01"
    )
    assert (
        yaml.safe_load(limits_build.to_yaml(table))["models"]["PA-2"]["limits"][
            "security_rulebase"
        ]
        == 2500
    )


@pytest.mark.parametrize("html, data, message", [
    ("<html></html>", json.dumps(DOCS), "has changed"),
    (HTML, "not json", "not in the expected shape"),
    (HTML, json.dumps({"response": {"docs": []}}), "holds no products"),
])  # fmt: skip
def test_a_page_that_changed_shape_is_reported_instead_of_misread(html, data, message):
    with pytest.raises(limits_build.LimitsSourceError, match=message):
        limits_build.build(html, data)


def test_downloading_reports_a_failure_plainly(monkeypatch):
    import requests

    def refuse(*a, **k):
        raise requests.ConnectionError("no route")

    monkeypatch.setattr(limits_build.requests, "get", refuse)
    with pytest.raises(limits_build.LimitsSourceError, match="Could not download"):
        limits_build.download()


@pytest.mark.parametrize("raw, expected", [
    ("2,500", (2500, None)), (2500, (2500, None)), ("Up to 140K", (140000, None)), ("1.4M", (1400000, None)),
    ("4.6 Gbps", (4600.0, "Mbps")), ("1 Tbps", (1000000.0, "Mbps")), ("System Limit", (None, None)), (True, (None, None)), (None, (None, None)),
])  # fmt: skip
def test_published_figures_become_numbers_where_they_are_numbers(raw, expected):
    assert parse_number(raw) == expected


# ---- the table that ships with the tool, against the sample report this is meant to reproduce -------------------


PA_460_AS_IN_THE_SAMPLE_REPORT = {
    "connections_per_second": 67000, "max_sessions": 400000, "security_rules": 2500, "nat_rules": 3000,
    "decryption_rules": 500, "app_override_rules": 500, "qos_rules": 2000, "sdwan_rules": 250, "pbf_rules": 500,
    "address_objects": 15000, "address_groups": 500, "address_group_members": 2500, "service_objects": 2000,
    "service_groups": 1000, "service_group_members": 1000, "fqdn_objects": 2000, "virtual_routers": 5,
    "virtual_wires": 1024, "custom_app_ids": 6000, "ip_user_mappings": 512000, "gp_tunnels": 1500, "gp_ssl_tunnels": 200,
}  # fmt: skip


def test_the_shipped_table_reproduces_every_number_of_the_sample_report():
    table = Limits()
    for key, expected in PA_460_AS_IN_THE_SAMPLE_REPORT.items():
        assert table.limit("PA-460", key).value == expected, key
    assert (
        len(table.models) == 62
        and "PA-440" in table.models
        and "PA-VM" not in table.models
    )
    assert table.datasheet("PA-460")["pan_os"] == "10.2"


def test_every_row_of_the_report_is_in_its_category_and_has_a_field():
    table = Limits()
    assert {m["category"] for m in table.metrics} <= set(table.categories)
    for row in table.limits_for("PA-3420"):
        assert (
            row.known
        ), row.label  # a model of the table has a number for each row of the report


def test_models_are_found_whatever_the_capitalisation_and_unknown_ones_say_so():
    table = Limits()
    assert table.find_model(" pa-440 ") == "PA-440"
    assert (
        table.find_model("PA-VM") is None
        and table.limits_for("PA-VM") == []
        and table.limit("PA-VM", "security_rules") is None
    )
    assert table.find_model(None) is None and table.find_model("") is None


def test_notes_from_the_page_come_with_the_limit():
    assert Limits().limit("PA-460", "service_groups").note == "System wide capacity"


def test_a_customers_correction_wins_and_is_marked(tmp_path):
    overrides = tmp_path / "capacity-overrides.yaml"
    overrides.write_text(
        yaml.safe_dump(
            {
                "models": {
                    "pa-440": {
                        "security_rules": 3000,
                        "max_virtual_wires": 1,
                        "virtual_wires": 8,
                    }
                }
            }
        )
    )
    row = Limits(overrides=overrides).limit("PA-440", "security_rules")
    assert (row.value, row.overridden) == (3000, True)
    assert Limits(overrides=overrides).limit("PA-440", "virtual_wires").value == 8
    assert (
        Limits(overrides=overrides).limit("PA-460", "security_rules").overridden
        is False
    )
    overrides.write_text("models: [oops]")
    with pytest.raises(LimitsError, match="mapping of model names"):
        Limits(overrides=overrides)


def test_a_rename_on_the_page_is_caught_when_the_rows_no_longer_match(tmp_path):
    table = yaml.safe_load((limits.DATA / limits.LIMITS_FILE).read_text())
    table["fields"].pop("security_rulebase")
    broken = tmp_path / "capacity_limits.yaml"
    broken.write_text(yaml.safe_dump(table))
    with pytest.raises(LimitsError, match="security_rules.*renamed"):
        Limits(path=broken)


def test_a_file_in_the_current_folder_is_used_before_the_one_that_ships(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    assert limits.limits_path() == limits.DATA / limits.LIMITS_FILE
    (tmp_path / "capacity_limits.yaml").write_text("models: {}")
    assert limits.limits_path() == pathlib.Path("capacity_limits.yaml")
    assert limits.limits_path("/elsewhere.yaml") == pathlib.Path("/elsewhere.yaml")


# ---- the command ------------------------------------------------------------------------------------------------


def test_the_command_shows_a_models_limits_and_says_when_it_has_none():
    shown = CliRunner().invoke(app, ["capacity-limits", "PA-460"])
    assert (
        shown.exit_code == 0
        and "2,500" in shown.output
        and "Security Rules" in shown.output
        and "PAN-OS 10.2" in shown.output
    )
    missing = CliRunner().invoke(app, ["capacity-limits", "PA-VM"])
    assert missing.exit_code == 1 and "not in the table" in missing.output
    listing = CliRunner().invoke(app, ["capacity-limits"])
    assert "62 models" in listing.output and "PA-5450" in listing.output


def test_the_update_command_writes_a_file_here(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(limits_build, "download", lambda: (HTML, json.dumps(DOCS)))
    done = CliRunner().invoke(app, ["capacity-limits", "--update"])
    assert (
        done.exit_code == 0
        and (tmp_path / "capacity_limits.yaml").exists()
        and "2 models" in done.output
    )


# ---- cleaning the page's data, and checking it against another source ---------------------------------------------


@pytest.mark.parametrize(
    "name, family, kind",
    [
        ("PA-5420", "PA-5400 Series", "firewall"),
        ("PA-5450", "PA-5400 Series", "firewall"),
        ("PA-5250", "PA-5200 Series", "firewall"),
        ("PA-5560", "PA-5500 Series", "firewall"),
        ("PA-3430", "PA-3400 Series", "firewall"),
        ("PA-3220", "PA-3200 Series", "firewall"),
        ("PA-1410", "PA-1400 Series", "firewall"),
        ("PA-850", "PA-800 Series", "firewall"),
        ("PA-455-5G", "PA-400 Series", "firewall"),
        ("PA-455R-5G", "PA-400R Series (ruggedized)", "firewall"),
        ("PA-545-POE", "PA-500 Series", "firewall"),
        ("PA-220R", "PA-220R (ruggedized)", "firewall"),
        ("PA-7080", "PA-7000 Series", "firewall"),
        ("PA-7500 DPC", "PA-7500 Series", "module"),
        ("PA-5450 NC", "PA-5400 Series", "module"),
        ("PAN-PA-7000-100G-NPC-A", "PA-7000 Series", "module"),
    ],
)
def test_every_platform_gets_its_own_family_and_cards_are_modules_of_their_chassis(
    name, family, kind
):
    info = limits_build.platform(name)
    assert (info["family"], info["type"]) == (family, kind)
    if kind == "module":
        assert info["role"] and info["module_of"]


def test_two_figures_give_the_lower_and_keep_the_published_text():
    assert limits_build.clean_value("2,048/2,560") == (2048, "2,048/2,560")
    assert limits_build.clean_value("2,000/2,500*") == (2000, "2,000/2,500*")
    assert limits_build.clean_value("10/100/1000", "poe_interface_speed") == (
        "10/100/1000",
        None,
    )  # a list of speeds
    assert limits_build.clean_value("10/100/1000") == (
        "10/100/1000",
        None,
    )  # 3 parts: not a choice
    assert limits_build.clean_value("N/A") == (None, None)
    assert limits_build.clean_value(4000.0) == (4000, None)
    assert parse_number("40000/60000") == (
        40000,
        None,
    )  # an override typed that way is read the same


def test_the_misspelled_labels_of_the_page_are_corrected_and_kept():
    features = {
        "1-0-1-1_dfi": {"name": "Custom App-ID sig-tures", "group": "App-ID"},
    }
    html = f"var featureMap = {json.dumps(features)}; var groupMap = {{}};"
    table = limits_build.build(html, json.dumps(DOCS))
    assert (
        table["fields"]["custom_app_id_signatures"]["name"]
        == "Custom App-ID signatures"
    )
    assert (
        table["fields"]["custom_app_id_signatures"]["page_label"]
        == "Custom App-ID sig-tures"
    )


def test_a_second_source_is_compared_and_the_lower_figure_wins_with_every_difference_listed():
    table = limits_build.build(HTML, json.dumps(DOCS), captured="2026-01-01")
    other = {
        "PA-1": {
            "Connections per second": 1200,
            "Security rulebase*": None,
        },  # lower; and the star is a footnote
        "PA-2": {
            "Connections per second": "9,000",
            "Security rulebase": 3000,
        },  # same; higher
        "PA-9": {"Connections per second": 1},  # a model the page lacks
    }
    check = limits_build.crosscheck(table, other, "xlsx", "export.xlsx")
    assert table["models"]["PA-1"]["limits"]["connections_per_second"] == 1200
    assert (
        table["models"]["PA-2"]["limits"]["security_rulebase"] == 2500
    )  # ours was lower: kept
    used = {(d["model"], d["field"]): d.get("used") for d in check["differences"]}
    assert used == {
        ("PA-1", "Connections per second"): 1200,
        ("PA-2", "Security rulebase"): 2500,
    }
    assert check["only_in_xlsx"] == ["PA-9"] and check["figures_compared"] == 4
    assert table["source"]["checked_against"][0] is check


def test_the_product_selection_export_is_read_as_one_row_per_feature(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["Feature", "PA-1\nRemove", "PA-2\nRemove"])
    sheet.append(["Policies", None, None])  # a heading
    sheet.append(["Security rulebase", 2500.0, "-"])
    book.save(tmp_path / "x.xlsx")
    assert limits_build.read_selection_xlsx(tmp_path / "x.xlsx") == {
        "PA-1": {"Security rulebase": 2500.0},
        "PA-2": {"Security rulebase": "-"},
    }
    sheet["A1"] = "Something else"
    book.save(tmp_path / "y.xlsx")
    with pytest.raises(limits_build.LimitsSourceError, match="Feature"):
        limits_build.read_selection_xlsx(tmp_path / "y.xlsx")


def test_the_shipped_table_is_clean():
    table = Limits()
    families = {e["family"] for e in table.models.values()}
    assert not any("/" in f for f in families) and "Unknown" not in families
    assert (
        table.find_model("PA-7500 DPC") is None
    )  # a card is never a firewall to judge
    assert table.find_model("pa-5420") == "PA-5420"
    wires = table.limit("PA-7080", "virtual_wires")
    assert wires.value == 2048 and wires.published_as == "2,048/2,560"
    checks = {c["name"]: c for c in table.source["checked_against"]}
    assert set(checks) == {"product_selection_xlsx", "product_selection_pdf"}
    assert all(c["differences"] == [] for c in checks.values())


def test_a_figure_the_vendor_does_not_publish_can_be_corrected_but_never_over_a_published_one(
    tmp_path,
):
    table = Limits()
    pa440 = table.limit("PA-440", "decryption_rules")
    assert pa440.value == 300 and "PA-445" in pa440.corrected
    pa450 = table.limit("PA-450", "decryption_rules")
    assert pa450.value == 500 and pa450.corrected is None  # published: untouched
    table.corrections["PA-450"] = {
        "ssl_decryption_rulebase": {"value": 1, "reason": "x"}
    }
    assert (
        table.limit("PA-450", "decryption_rules").value == 500
    )  # a published figure wins
    overrides = tmp_path / "o.yaml"
    overrides.write_text("models:\n  PA-440:\n    decryption_rules: 250\n")
    mine = Limits(overrides=overrides).limit("PA-440", "decryption_rules")
    assert (
        mine.value == 250 and mine.overridden and mine.corrected is None
    )  # the customer's word wins


def test_a_vm_is_sized_by_its_memory_tier_and_its_pan_os_version():
    table = Limits()

    def sessions(version, tier):
        name = table.vm_model(version, tier)
        return name and table.limit(name, "max_sessions").value

    assert sessions("11.1.0", "T1-5.5GB") == 50000
    assert sessions("11.2.4", "T1-8GB") == 300000
    assert sessions("12.1.1", "T1-8GB") == 300000  # before the reduction of 12.1.2
    assert sessions("12.1.10-h4", "T1-8GB") == 64000  # the 12.1 release notes
    assert sessions("12.1.5", "T2-14GB") == 512000
    assert sessions("12.1.5", "T2-16GB") == 1100000  # not reduced
    assert sessions("12.2.3", "T2-16GB") == 512000
    assert sessions("12.2.3", "T4-128GB") == 10000000
    assert sessions("12.2.3", "T1-8GB") is None  # Tier 1 is not offered from 12.2
    assert sessions("10.2.9", "T1-8GB") is None  # a version the page does not cover
    assert sessions("11.2.1", None) is None and sessions(None, "T1-8GB") is None
    tier1 = table.vm_model("11.2.4", "T1-8GB")
    assert table.limit(tier1, "security_rules").value == 1500
    assert (
        table.limit(table.vm_model("11.2.4", "T3-32GB"), "security_rules").value
        == 20000
    )
    assert (
        table.limit(tier1, "connections_per_second").value is None
    )  # not published by memory
    assert table.source_of(tier1)["url"].endswith("maximum-limits-based-on-memory")
    assert table.source_of("PA-440") is table.source  # hardware keeps its own source
    assert (
        "PA-VM" not in table.models and tier1 not in Limits().models
    )  # nothing leaks between tables


def test_a_vms_throughput_is_published_by_hypervisor_and_number_of_vcpus():
    table = Limits()
    esxi = table.vm_performance("VMware ESXi", 4)
    assert (esxi["hypervisor"], esxi["app_id"], esxi["threat"]) == ("ESXi", 5500, 3000)
    assert table.vm_performance("KVM", 4)["threat"] == 3500
    assert table.vm_performance("Microsoft Hyper-V", 2)["threat"] == 600
    assert table.vm_performance("Hyper-V", 32) is None  # the page has no figure
    assert table.vm_performance("VMware ESXi", 6) is None  # not a size the page lists
    assert (
        table.vm_performance("Amazon Web Services", 4) is None
    )  # the public clouds have pages of their own
    assert table.vm_performance(None, None) is None
    assert table.source_of(table.vm_model("11.2.4", "T3-32GB"))["url"]
    assert table.limit(table.vm_model("11.2.4", "T1-8GB"), "security_zones").value == 40
    assert (
        table.limit(table.vm_model("11.2.4", "T4-128GB"), "security_zones").value
        == 17000
    )
