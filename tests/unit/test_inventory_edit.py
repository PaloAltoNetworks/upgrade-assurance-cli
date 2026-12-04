import pytest

from upgrade_assurance_cli.cli.inventory import (
    CredentialPrompter,
    InventoryError,
    load_inventory,
    missing_logins,
    resolve_devices,
)
from upgrade_assurance_cli.cli.inventory_edit import edit_inventory
from upgrade_assurance_cli.web.service import ApiError, Service

PW_PW = "zq7" + "pw"
PW_X = "zq7x"
PW_A = "zq7a"
TEXT = """\
# keep this comment
batches:
  - name: east
    user: admin
    password: %(east)s
    hosts:
      - host: 10.0.0.1
        name: fw-one
        user: own
        password: %(own)s
      - 10.0.0.2
  - name: west
    hosts: [10.1.0.1]
firewalls:
  - host: 10.9.9.9
""" % {"east": "zq7east", "own": "zq7own"}


@pytest.fixture
def path(tmp_path):
    p = tmp_path / "inv.yaml"
    p.write_text(TEXT)
    return p


def test_rename_keeps_comments_and_makes_backup(path):
    edit_inventory(path, "rename_batch", batch="east", new_name="lab")
    assert "# keep this comment" in path.read_text()
    assert [b.name for b in load_inventory(path).batches] == ["lab", "west"]
    assert path.with_name("inv.yaml.bak").read_text() == TEXT


def test_rename_to_existing_name_is_refused(path):
    with pytest.raises(InventoryError):
        edit_inventory(path, "rename_batch", batch="east", new_name="west")
    assert path.read_text() == TEXT


def _logins(path, batch):
    return {
        e.host: (e.user, e.password, e.password_env)
        for e in load_inventory(path).get_batch(batch).host_entries()
    }


def test_a_batch_login_is_written_on_every_firewall(path):
    edit_inventory(path, "batch_login", batch="west", user="u2", password_env="FW_V")
    west = load_inventory(path).get_batch("west")
    assert (west.user, west.password, west.password_env) == (None, None, None)
    assert _logins(path, "west") == {"10.1.0.1": ("u2", None, "FW_V")}


def test_removing_the_batch_login_clears_every_firewall(path):
    edit_inventory(path, "batch_login", batch="east", clear=True)
    assert set(_logins(path, "east").values()) == {(None, None, None)}
    assert load_inventory(path).get_batch("east").user is None


def test_changing_only_the_username_keeps_each_password(path):
    edit_inventory(path, "batch_login", batch="east", user="newname")
    assert _logins(path, "east") == {
        "10.0.0.1": ("newname", "zq7own", None),
        "10.0.0.2": ("newname", "zq7east", None),
    }


def test_editing_one_device_hands_out_a_legacy_batch_login_first(path):
    edit_inventory(path, "device_login", batch="east", host="10.0.0.2", clear=True)
    assert _logins(path, "east") == {
        "10.0.0.1": ("own", "zq7own", None),
        "10.0.0.2": (None, None, None),
    }
    assert load_inventory(path).get_batch("east").user is None


def test_device_login_set_on_plain_address_and_removed_from_another(path):
    edit_inventory(
        path, "device_login", batch="east", host="10.0.0.2", user="x", password=PW_X
    )
    edit_inventory(path, "device_login", batch="east", host="10.0.0.1", clear=True)
    entries = {e.host: e for e in load_inventory(path).get_batch("east").host_entries()}
    assert (entries["10.0.0.2"].user, entries["10.0.0.2"].password) == ("x", "zq7x")
    assert entries["10.0.0.1"].user is None and entries["10.0.0.1"].password is None
    assert entries["10.0.0.1"].name == "fw-one"  # the rest of the entry is untouched


def test_empty_login_is_refused(path):
    with pytest.raises(InventoryError):
        edit_inventory(path, "batch_login", batch="east")


def test_details_remove_add_and_standalone(path):
    edit_inventory(
        path,
        "device_details",
        batch="east",
        host="10.0.0.2",
        details={"name": "fw-two", "model": "PA-VM"},
    )
    edit_inventory(
        path,
        "device_details",
        section="firewalls",
        host="10.9.9.9",
        details={"name": "solo"},
    )
    edit_inventory(
        path,
        "add_device",
        batch="west",
        host="10.1.0.9",
        details={"name": "n"},
        user="a",
        password=PW_A,
    )
    edit_inventory(path, "remove_device", batch="west", host="10.1.0.1")
    inv = load_inventory(path)
    assert inv.host_names()["10.0.0.2"] == "fw-two"
    assert inv.host_names()["10.9.9.9"] == "solo"
    west = inv.get_batch("west").host_entries()
    assert [(e.host, e.user) for e in west] == [("10.1.0.9", "a")]


def test_remove_batch_and_unknown_things(path):
    edit_inventory(path, "remove_batch", batch="west")
    assert [b.name for b in load_inventory(path).batches] == ["east"]
    with pytest.raises(InventoryError):
        edit_inventory(path, "remove_device", batch="east", host="1.2.3.4")
    with pytest.raises(InventoryError):
        edit_inventory(path, "rename_batch", batch="nope", new_name="x")


def test_only_limits_devices_and_logins(path):
    inv = load_inventory(path)
    assert missing_logins(["west"], inv) == {"west": ["10.1.0.1"]}
    assert missing_logins(["west"], inv, only={"10.0.0.1"}) == {}
    devices = resolve_devices(
        ["east"],
        inv,
        CredentialPrompter(None, None, lambda *a, **k: ""),
        only={"10.0.0.2"},
    )
    assert [(d.hostname, d.username) for d in devices] == [("10.0.0.2", "admin")]


def test_service_edit_validates_and_never_returns_passwords(path):
    service = Service(inventory_path=path)
    out = service.edit(
        {"op": "batch_login", "batch": "west", "user": "u", "password": PW_PW}
    )
    assert "zq7pw" not in str(out)
    view = service.inventory_view()
    (device,) = next(b for b in view["batches"] if b["name"] == "west")["devices"]
    assert device["own"] == {
        "user": "u",
        "password": "stored in the file",
        "password_env": None,
    }
    assert "zq7pw" not in str(view)
    for bad in (
        {"op": "nonsense"},
        {
            "op": "device_login",
            "batch": "east",
            "host": "../etc",
            "user": "a",
            "password": "b",
        },
        {"op": "batch_login", "batch": "east", "user": "a", "password_env": "bad name"},
        {"op": "remove_device", "section": "other", "host": "10.9.9.9"},
    ):
        with pytest.raises(ApiError):
            service.edit(bad)


def test_splitting_a_batch_login_gives_each_firewall_its_own(path):
    edit_inventory(path, "split_batch_login", batch="east")
    east = load_inventory(path).get_batch("east")
    assert (east.user, east.password) == (None, None)
    entries = {e.host: (e.user, e.password) for e in east.host_entries()}
    assert entries["10.0.0.1"] == ("own", "zq7own")  # its own login is kept
    assert entries["10.0.0.2"] == ("admin", "zq7east")  # the rest get a copy
    edit_inventory(path, "device_login", batch="east", host="10.0.0.2", clear=True)
    assert load_inventory(path).get_batch("east").host_entries()[1].user is None
    with pytest.raises(InventoryError):
        edit_inventory(path, "split_batch_login", batch="west")  # nothing to hand out


def test_panoramas_can_be_added_to_a_batch_of_panoramas(path):
    edit_inventory(
        path, "add_device", batch="panos", create=True, batch_type="panoramas",
        host="pan1.local", details={"name": "pano"}, user="pa", password=PW_A,
    )  # fmt: skip
    edit_inventory(
        path, "add_device", batch="panos", batch_type="panoramas", host="pan2.local"
    )
    inventory = load_inventory(path)
    batch = inventory.get_batch("panos")
    assert [b.name for b in inventory.panorama_batches] == [
        "panos"
    ]  # kept apart from the firewall batches
    assert "panos" not in [b.name for b in inventory.batches]
    assert batch.user is None
    assert [(e.host, e.user) for e in batch.host_entries()] == [
        ("pan1.local", "pa"),
        ("pan2.local", None),
    ]
    assert [p.host for p in inventory.panorama_entries()] == [
        "pan1.local",
        "pan2.local",
    ]
    assert inventory.lookup("pan1.local").user == "pa"
    text = path.read_text()
    assert text.index("panorama_batches:") < text.index(
        "\nbatches:"
    )  # its own section, above the firewalls
    assert "type:" not in text


def test_firewalls_and_panoramas_are_not_mixed_in_one_batch(path):
    with pytest.raises(InventoryError):
        edit_inventory(
            path, "add_device", batch="east", batch_type="panoramas", host="pan1.local"
        )
    edit_inventory(path, "add_device", batch="pn", create=True, batch_type="panoramas", host="p.local")  # fmt: skip
    with pytest.raises(InventoryError):
        edit_inventory(path, "add_device", batch="pn", host="10.7.7.7")
    with pytest.raises(InventoryError):  # a missing batch is only created when asked
        edit_inventory(path, "add_device", batch="nope", host="10.7.7.7")


def test_the_web_page_lists_panorama_batches_and_reads_firewalls_from_them(path):
    service = Service(inventory_path=path)
    service.edit({"op": "add_device", "batch": "panos", "create": True, "batch_type": "panoramas",
                  "host": "pan1.local", "user": "pa", "password": PW_A})  # fmt: skip
    view = service.inventory_view()
    assert {b["name"]: b["type"] for b in view["batches"]} == {
        "east": "firewalls", "west": "firewalls", "panos": "panoramas",
    }  # fmt: skip
    assert [p["host"] for p in view["panorama_sources"]] == ["pan1.local"]
    assert service.state()["inventory"]["panoramas"] == 1
    seen = []
    service.fetch = lambda host, user, password: seen.append((host, user)) or []
    service.discover_fetch({"panoramas": ["pan1.local"]})
    assert seen == [("pan1.local", "pa")]  # the Panorama's own login is used


def test_an_empty_inventory_is_created_next_to_where_the_tool_runs(
    tmp_path, monkeypatch
):
    from upgrade_assurance_cli.cli.inventory import default_inventory_path

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("UA_INVENTORY", raising=False)
    assert default_inventory_path() is None  # nothing is created unless asked
    created = default_inventory_path(create=True)
    assert created == (tmp_path / "inventory.yaml").resolve()
    assert created.stat().st_mode & 0o777 == 0o600
    inventory = load_inventory(created)  # comments only: valid, and empty
    assert inventory.batches == [] and inventory.panorama_entries() == []
    again = default_inventory_path(create=True)
    assert (
        again == created and "Upgrade Assurance" in created.read_text()
    )  # never overwritten
    # it can be added to straight away
    edit_inventory(created, "add_device", batch="b", create=True, host="10.0.0.1")
    assert [b.name for b in load_inventory(created).batches] == ["b"]
    # the environment can name another file, which is created too
    other = tmp_path / "mine.yaml"
    monkeypatch.setenv("UA_INVENTORY", str(other))
    monkeypatch.setattr(
        "upgrade_assurance_cli.cli.inventory.DEFAULT_INVENTORY", "nothing-here.yaml"
    )
    (tmp_path / "inventory.yaml").unlink()
    assert default_inventory_path(create=True) == other.resolve() and other.exists()
