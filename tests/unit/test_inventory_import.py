import pytest

from upgrade_assurance_cli.cli import inventory_import as ii
from upgrade_assurance_cli.cli.inventory import InventoryError, load_inventory

HEADER = "type,host,name,serial,model,batch,username,password,password_env\n"


def analysed(text, inventory=None):
    parsed = ii.parse_csv(text)
    return parsed, ii.analyze(parsed, inventory)


def test_the_template_is_readable_and_its_sample_rows_must_be_replaced():
    parsed, rows = analysed(ii.TEMPLATE)
    assert [r["status"] for r in rows] == ["invalid", "invalid"]
    assert "example address" in rows[0]["problems"][0]


def test_other_delimiters_headings_and_a_byte_order_mark_are_understood():
    text = "﻿Address;Hostname;Serial Number;User\n10.0.0.1;fw1;0123456789;admin\n"
    parsed, rows = analysed(text)
    assert parsed.columns == ["host", "name", "serial", "username"]
    assert rows[0]["host"] == "10.0.0.1" and rows[0]["user"] == "admin"
    assert rows[0]["kind"] == "firewall"


def test_comment_lines_blank_lines_and_unknown_columns_are_handled():
    text = "# a note\n\nhost,colour\n10.0.0.1,red\n"
    parsed, rows = analysed(text)
    assert parsed.ignored == ["colour"] and len(rows) == 1


@pytest.mark.parametrize(
    "text, word",
    [
        ("", "empty"),
        ("PK\x03\x04binary", "spreadsheet workbook"),
        ("name,serial\nfw,1\n", "address"),
        ("host,name\n", "no devices"),
        ("justonecolumn\n10.0.0.1\n", "column names"),
    ],
)
def test_a_file_that_cannot_be_a_list_of_devices_says_why(text, word):
    with (
        pytest.raises(InventoryError, match=word)
        if text
        else pytest.raises(InventoryError)
    ):
        ii.parse_csv(text)


def test_each_problem_of_a_row_is_reported_in_plain_words():
    text = HEADER + (
        "firewall,10.0.0.1:443,,,,,,,\n"
        "firewall,10.0.0.2,,7.9E+11,,,,,\n"
        "firewall,10.0.0.3,,,,,u,secret,VAR\n"
        "firewall,10.0.0.4,,,,,u,,1BAD\n"
        "router,10.0.0.5,,,,,,,\n"
        "firewall,,,,,,,,\n"
        "firewall,https://10.0.0.6/,,,,,,,\n"
    )
    _, rows = analysed(text)
    said = [" ".join(r["problems"]) for r in rows]
    assert "port" in said[0]
    assert "spreadsheet" in said[1]
    assert "either a password or a password_env" in said[2]
    assert "environment variable name" in said[3]
    assert "not firewall or panorama" in said[4]
    assert "no address" in said[5].lower()
    assert rows[6]["status"] == "new" and rows[6]["host"] == "10.0.0.6"


def test_a_row_listed_twice_or_in_the_inventory_is_recognised(tmp_path):
    inv = tmp_path / "inventory.yaml"
    inv.write_text(
        "firewalls:\n  - host: 10.0.0.9\n    serial: S900000\npanoramas:\n  - host: pan.local\n"
    )
    text = HEADER + (
        "firewall,10.0.0.1,,,,,,,\n"
        "firewall,10.0.0.1,,,,,,,\n"
        "firewall,10.0.0.9,,,,,,,\n"
        "firewall,10.0.0.77,,S900000,,,,,\n"
        "firewall,pan.local,,,,,,,\n"
    )
    _, rows = analysed(text, load_inventory(inv))
    assert [r["status"] for r in rows] == [
        "new",
        "duplicate",
        "exists",
        "exists",
        "invalid",
    ]
    assert (
        "Panorama".lower() in rows[4]["problems"][0].lower()
        or "panorama" in rows[4]["problems"][0]
    )


def test_a_batch_cannot_hold_both_kinds_of_device():
    text = HEADER + "firewall,10.0.0.1,,,,b1,,,\npanorama,10.0.0.2,,,,b1,,,\n"
    _, rows = analysed(text)
    assert rows[0]["status"] == "new" and rows[1]["status"] == "invalid"


def choices(**kw):
    return {
        "firewall": ii.GroupChoice(**kw.get("firewall", {})),
        "panorama": ii.GroupChoice(**kw.get("panorama", {})),
    }


def test_firewalls_and_panoramas_are_placed_separately_and_the_comments_survive(
    tmp_path,
):
    inv = tmp_path / "inventory.yaml"
    inv.write_text("# my inventory\nfirewalls:\n  - host: 10.9.9.9  # keep me\n")
    text = HEADER + (
        "firewall,10.0.0.1,fw1,,,,admin,pw1,\n"
        "firewall,10.0.0.2,fw2,,,,,,\n"
        "panorama,10.0.1.1,pan1,,,,pu,,PAN_PW\n"
    )
    parsed, rows = analysed(text, load_inventory(inv))
    result = ii.apply_import(
        inv,
        parsed,
        rows,
        choices(
            firewall={"destination": "new", "batch": "branches"},
            panorama={"destination": "none"},
        ),
    )
    assert len(result.added) == 3 and result.batches_created == ["branches"]
    assert "# keep me" in inv.read_text() and "# my inventory" in inv.read_text()
    loaded = load_inventory(inv)
    assert [h.host for h in loaded.get_batch("branches").host_entries()] == [
        "10.0.0.1",
        "10.0.0.2",
    ]
    assert [p.host for p in loaded.panoramas] == ["10.0.1.1"]
    assert loaded.panoramas[0].password_env == "PAN_PW"
    assert (tmp_path / "inventory.yaml.bak").exists()


def test_panoramas_go_into_their_own_kind_of_batch(tmp_path):
    inv = tmp_path / "inventory.yaml"
    text = HEADER + "panorama,10.0.1.1,,,,,,,\n"
    parsed, rows = analysed(text)
    ii.apply_import(
        inv, parsed, rows, choices(panorama={"destination": "new", "batch": "pans"})
    )
    loaded = load_inventory(inv)
    assert [b.name for b in loaded.panorama_batches] == ["pans"] and not loaded.batches


def test_logins_can_be_left_out_or_shared(tmp_path):
    text = HEADER + "firewall,10.0.0.1,,,,,admin,pw,\nfirewall,10.0.0.2,,,,,,,\n"
    none = tmp_path / "none.yaml"
    parsed, rows = analysed(text)
    ii.apply_import(
        none,
        parsed,
        rows,
        choices(firewall={"destination": "new", "batch": "b", "logins": "none"}),
    )
    batch = load_inventory(none).get_batch("b")
    assert all(not (e.user or e.password) for e in batch.host_entries())

    same = tmp_path / "same.yaml"
    ii.apply_import(
        same,
        parsed,
        rows,
        choices(
            firewall={
                "destination": "new",
                "batch": "b",
                "logins": "same",
                "user": "svc",
                "password_env": "FW_PW",
            }
        ),
    )
    loaded = load_inventory(same)
    batch = loaded.get_batch("b")
    assert batch.user == "svc" and batch.password_env == "FW_PW"
    first, second = batch.host_entries()
    assert first.user == "admin" and first.password == "pw"  # its own login wins
    assert second.user is None  # inherits the batch login


def test_the_batch_column_can_decide_the_batches(tmp_path):
    inv = tmp_path / "inventory.yaml"
    text = HEADER + (
        "firewall,10.0.0.1,,,,east,,,\nfirewall,10.0.0.2,,,,west,,,\nfirewall,10.0.0.3,,,,,,,\n"
    )
    parsed, rows = analysed(text)
    ii.apply_import(inv, parsed, rows, choices(firewall={"destination": "file"}))
    loaded = load_inventory(inv)
    assert {b.name for b in loaded.batches} == {"east", "west"}
    assert [f.host for f in loaded.firewalls] == ["10.0.0.3"]


def test_devices_already_in_the_inventory_follow_the_chosen_policy(tmp_path):
    inv = tmp_path / "inventory.yaml"
    inv.write_text("firewalls:\n  - host: 10.0.0.1\n    user: keep\n")
    text = HEADER + "firewall,10.0.0.1,newname,,PA-440,,other,pw,\n"

    def run(policy):
        parsed, rows = analysed(text, load_inventory(inv))
        return ii.apply_import(
            inv,
            parsed,
            rows,
            choices(
                firewall={
                    "destination": "new",
                    "batch": f"b-{policy}",
                    "existing": policy,
                }
            ),
        )

    skipped = run("skip")
    assert skipped.skipped and not skipped.updated and not skipped.added
    updated = run("update")
    entry = load_inventory(inv).firewalls[0]
    assert updated.updated and entry.name == "newname" and entry.user == "keep"
    also = run("also_add")
    assert also.added and load_inventory(inv).get_batch("b-also_add")


def test_choices_that_make_no_sense_change_nothing(tmp_path):
    inv = tmp_path / "inventory.yaml"
    inv.write_text("batches:\n  - name: taken\n    hosts: [10.9.9.9]\n")
    before = inv.read_text()
    parsed, rows = analysed(HEADER + "firewall,10.0.0.1,,,,,,,\n")
    for bad in (
        {"destination": "new", "batch": "taken"},
        {"destination": "new", "batch": ""},
        {"destination": "existing", "batch": "missing"},
        {"destination": "none", "logins": "same"},
    ):
        with pytest.raises(InventoryError):
            ii.apply_import(inv, parsed, rows, choices(firewall=bad))
    assert inv.read_text() == before


def test_nothing_usable_is_an_error(tmp_path):
    parsed, rows = analysed(HEADER + "firewall,,,,,,,,\n")
    with pytest.raises(InventoryError, match="nothing to import"):
        ii.apply_import(tmp_path / "i.yaml", parsed, rows, choices())
